"""记忆整理：合并换个说法记重的、报出改了的事实、超量淘汰、写前备份。

这里最要紧的一条不是「能合并」，而是「不该合并的绝不合并」——
端口 8686 和 8188 字面上九成一样，合并掉就等于把错的事实写实了。
"""
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import memory as mem  # noqa: E402

PASS = 0
FAIL = 0


def chk(name: str, cond: bool, extra: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ok  {name}")
    else:
        FAIL += 1
        print(f"  !!  {name}   {extra}")


def seed(td: str, body: str) -> None:
    mem.PATH = Path(td) / "memory.md"
    mem.BACKUP_DIR = Path(td) / "bak"
    mem.PATH.write_text("# 记忆\n\n" + body, encoding="utf-8")


def main() -> int:
    today = time.strftime("%Y-%m-%d")
    long_ago = "2024-01-01"

    with tempfile.TemporaryDirectory() as td:
        print("— 相似度 —")
        chk("只差几个字算很像",
            mem.similarity("技术选型只走免费或开源，付费订阅不碰",
                           "技术选型只走免费或开源链路，付费订阅一律不碰") > 0.8)
        chk("不相干的几乎不沾",
            mem.similarity("本地引擎端口 8686", "文档版式：架构条数递增往下写") < 0.2)
        chk("短句被长句包住时相似度虚高", mem.similarity("端口 8686", "本地引擎端口 8686") == 1.0)

    with tempfile.TemporaryDirectory() as td:
        print("— 空记忆 —")
        mem.PATH = Path(td) / "memory.md"
        chk("空的时候不炸", "没什么好整" in mem.tidy())

    with tempfile.TemporaryDirectory() as td:
        print("— 合并重复 —")
        seed(td, f"""## agent-shell

- {today} · 回归脚本是 tests\\regress.ps1，59 个脚本
- {today} · 回归用 tests\\regress.ps1 跑，59 个脚本、约 139 秒
- {today} · 文档版式：架构.md 条数递增
""")
        out = mem.tidy()
        chk("认出这一组重复", "1 组" in out and "可合并掉 1 条" in out, out)
        chk("预览不动文件", mem.count() == 3, str(mem.count()))
        chk("不说「已写入」", "已写入" not in out)
        chk("留信息全的那条", "留：回归用" in out, out)

        out = mem.tidy(apply=True)
        chk("真动之后少一条", mem.count() == 2, str(mem.count()))
        text = mem.PATH.read_text(encoding="utf-8")
        chk("留的是详细版", "约 139 秒" in text and "回归脚本是 tests" not in text, text)
        chk("短的那条没了", "回归脚本是 tests" not in text)
        chk("其它条目没被连坐", "文档版式" in text)
        chk("留了备份", any(mem.BACKUP_DIR.glob("memory-*.md")))

    with tempfile.TemporaryDirectory() as td:
        print("— 数字打架的不许合并 —")
        seed(td, f"""## agent-shell

- {today} · 本地引擎 llama-server 端口 8686
- {today} · 本地引擎 llama-server 端口 8188
""")
        out = mem.tidy(apply=True)
        chk("两条都还在", mem.count() == 2, str(mem.count()))
        chk("报成「改了的事实」", "像是改了的事实" in out, out)
        chk("两条都列出来了", "8686" in out and "8188" in out)
        chk("没写盘", "已写入" not in out)

    with tempfile.TemporaryDirectory() as td:
        print("— 换了数字的同一件事也算「改了的事实」 —")
        seed(td, f"""## agent-shell

- {today} · 回归脚本是 tests\\regress.ps1，54 个脚本
- {today} · 回归用 tests\\regress.ps1 跑，59 个脚本、约 139 秒
""")
        out = mem.tidy(apply=True)
        chk("两条都还在", mem.count() == 2, str(mem.count()))
        chk("报出来了", "像是改了的事实" in out, out)
        chk("说明得人来拍板", "拍板" in out, out)
        chk("没写盘", "已写入" not in out)

    with tempfile.TemporaryDirectory() as td:
        print("— 扩写关系才合并 —")
        seed(td, f"""## 用户偏好

- {today} · 付费订阅不碰
- {today} · 技术选型只走免费或开源，付费订阅一律不碰
""")
        out = mem.tidy(apply=True)
        # 第一条太短（6 字），不参与比对；两条都不该被并掉
        chk("太短的不当重复", mem.count() == 2, out)

    with tempfile.TemporaryDirectory() as td:
        print("— 过时只报不删 —")
        seed(td, f"""## agent-shell

- {long_ago} · 主力模型是 Qwen3-8B
- {today} · 回归脚本是 tests\\regress.ps1 跑，59 个脚本
""")
        out = mem.tidy(apply=True)
        chk("老条目留着", "Qwen3-8B" in mem.PATH.read_text(encoding="utf-8"))
        chk("报出来给人看", "没动过" in out and "只列不删" in out, out)

    with tempfile.TemporaryDirectory() as td:
        print("— 超量淘汰最旧的 —")
        rows = []
        for i in range(85):
            day = f"2026-01-{i % 28 + 1:02d}"
            rows.append(f"- {day} · 第 {i} 号条目，讲一件各不相干的事，编号 {i} 号")
        seed(td, "## 杂项\n\n" + "\n".join(rows) + "\n")
        chk("先确认确实超了", mem.count() == 85, str(mem.count()))
        out = mem.tidy(apply=True)
        chk("压到上限", mem.count() == mem.MAX_ITEMS, str(mem.count()))
        chk("报了淘汰多少", "淘汰最旧的" in out, out)
        left = mem.PATH.read_text(encoding="utf-8")
        chk("01-01 那批被砍掉了", "01-01 · 第 0 号" not in left)

    with tempfile.TemporaryDirectory() as td:
        print("— 只整一节 —")
        seed(td, f"""## agent-shell

- {today} · 回归脚本是 tests\\regress.ps1，59 个脚本
- {today} · 回归用 tests\\regress.ps1 跑，59 个脚本、约 139 秒

## 用户偏好

- {today} · 付费订阅不碰，技术选型只走免费或开源
- {today} · 付费订阅一律不碰，技术选型只走免费或开源链路
""")
        out = mem.tidy(section="用户偏好", apply=True)
        text = mem.PATH.read_text(encoding="utf-8")
        chk("指定的那节被整了", mem.count() == 3, str(mem.count()))
        chk("别的节原样没动", "回归脚本是 tests" in text, text)
        chk("报告里没提 agent-shell 的重复", "agent-shell" not in out, out)

    with tempfile.TemporaryDirectory() as td:
        print("— remember 撞上同一件事算改写（数字变了也要改） —")
        seed(td, "## agent-shell\n\n")
        mem.remember("agent-shell", "回归脚本是 tests\\regress.ps1，54 个脚本，约两分钟")
        out = mem.remember("agent-shell", "回归脚本是 tests\\regress.ps1，59 个脚本，约两分钟")
        chk("没新增第二条", mem.count() == 1, str(mem.count()))
        chk("说了是改写", "本来就有" in out or "已经在" in out, out)
        chk("正文换成新的", "59 个" in mem.PATH.read_text(encoding="utf-8"))

    with tempfile.TemporaryDirectory() as td:
        print("— 补了个括号也算改写 —")
        seed(td, "## agent-shell\n\n")
        mem.remember("agent-shell", "回归是 tests\\regress.ps1：54 个脚本、约 2 分钟，跑前把界面最小化")
        out = mem.remember("agent-shell",
                           "回归是 tests\\regress.ps1：60 个脚本、约 2 分钟（134 秒），跑前把界面最小化")
        chk("没堆成两条", mem.count() == 1, str(mem.count()))
        chk("说了是改写", "本来就有" in out or "已经在" in out, out)

    with tempfile.TemporaryDirectory() as td:
        print("— 不相干的绝不合并 —")
        seed(td, "## agent-shell\n\n")
        mem.remember("agent-shell", "D:\\agent-shell：入口 app.py，venv 在 venv\\Scripts\\python.exe")
        out = mem.remember("agent-shell", "本地引擎 llama-server 在端口 8686，启动器 launcher.ps1")
        chk("两条各是各的", mem.count() == 2, str(mem.count()))
        chk("说的是记入不是改写", "已记入" in out, out)

    with tempfile.TemporaryDirectory() as td:
        print("— 备份只留最近几份 —")
        seed(td, f"## 杂项\n\n- {today} · 一条\n")
        for _ in range(mem.KEEP_BACKUPS + 3):
            mem.tidy(apply=True)
            time.sleep(0.005)
        n = len(list(mem.BACKUP_DIR.glob("memory-*.md")))
        chk(f"最多留 {mem.KEEP_BACKUPS} 份", n <= mem.KEEP_BACKUPS, str(n))

    print(f"\n记忆整理测试：{PASS} 通过 / {FAIL} 失败")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
