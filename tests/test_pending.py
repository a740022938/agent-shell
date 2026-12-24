"""待定沉淀候选账：入账、去重、限量、开工带出、remember 后核销。

隔离口径同 test_memory / test_projects：PATH 指到临时目录，不碰真机 data。
"""
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import memory as mem, pending  # noqa: E402
from core.tools import registry  # noqa: E402
from core.tools.builtin import memory as memtool  # noqa: E402,F401  触发 remember 注册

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


def main() -> int:
    with tempfile.TemporaryDirectory() as td:
        pending.PATH = Path(td) / "pending.md"
        mem.PATH = Path(td) / "memory.md"

        print("— 空账 —")
        chk("没文件时 digest 为空", pending.digest() == "", repr(pending.digest()))
        chk("空入账返回 0", pending.add([]) == 0)
        chk("空文本被挡", pending.add(["", "   "]) == 0)

        print("— 入账与带出 —")
        n = pending.add(["回归脚本用 tests\\regress.ps1 跑全部用例",
                         "产物：D:/agent-work/auto-check.txt"], sid="sess-1")
        chk("两条都入账", n == 2, n)
        d = pending.digest()
        chk("digest 带候选正文", "regress.ps1" in d and "auto-check.txt" in d, d[:200])
        chk("digest 带口径提示", "remember" in d, d[:200])

        print("— 去重 —")
        before = len(pending._read())
        n = pending.add(["回归脚本用 tests\\regress.ps1 跑全部用例"], sid="sess-2")
        chk("完全重复不重复堆", n == 0 and len(pending._read()) == before, n)

        print("— 核销：记进长期记忆后勾掉同件事 —")
        pending.add(["回归脚本用 tests\\regress.ps1 跑全部用例，跑前把界面最小化"],
                    sid="sess-3")
        # 经工具真实入口 remember，成功后应回连候选账核销。
        out = registry.call("remember", {"section": "agent-shell",
                                         "text": "回归脚本用 tests\\regress.ps1 跑全部用例，跑前把界面最小化"})
        chk("remember 成功", "已记入" in out or "已经在" in out, out)
        left = [r["text"] for r in pending._read()]
        chk("同件事候选被勾掉", not any("regress.ps1" in t for t in left), left)
        chk("不相干候选保留", any("auto-check.txt" in t for t in left), left)

        print("— 核销防脏 —")
        # 太短的不比，不删；不相似的不删。
        pending.add(["端口 8686"], sid="sess-4")
        pending.add(["工具箱Pro 独立磁盘加独立 venv，不并依赖任何其他链路"], sid="sess-4")
        dropped = pending.consume("本地备用引擎端口 8188，跟主端口分开")
        chk("数字对不上不勾掉", dropped == 0, dropped)
        short = pending.consume("端口 8686")
        chk("太短不参与比对、不删", short == 0, short)

        print("— 失败回执不核销 —")
        pending.add(["一条值得留的长候选：回归脚本在 tests 目录，跑前先把界面最小化避免误触"],
                    sid="sess-5")
        out = registry.call("remember", {"section": "x", "text": "   "})
        chk("空内容回执不入账", "没写内容" in out, out)
        chk("失败回执没销候选", any("一条值得留的长候选" in r["text"] for r in pending._read()))

        print("— 限量砍最旧 —")
        for i in range(12):
            pending.add([f"第 {i} 条候选，占一条位置用来撑爆上限"], sid="sess-x")
        rows = pending._read()
        chk("超出上限只留 MAX_ITEMS", len(rows) == pending.MAX_ITEMS, len(rows))
        chk("最旧的被挤掉", "第 0 条" not in pending.digest(), pending.digest()[:200])
        chk("最新的在", "第 11 条" in pending.digest(), pending.digest()[-200:])

        print("— 脏行不炸 —")
        raw = pending.PATH.read_text(encoding="utf-8")
        raw += ("\n- 坏日期 · 2026-13-99 后面跟着乱码\n"
                "-   \n不是列表项的一行乱码\n"
                "- 2026-03-01 · 正常候选留着\n")
        pending.PATH.write_text(raw, encoding="utf-8")
        bad = False
        try:
            pending._read()
            pending.digest()
            pending.consume("一条值得留的长候选：回归脚本在 tests 目录，跑前先把界面最小化避免误触")
        except Exception:  # noqa: BLE001
            bad = True
        chk("脏行不炸 read/digest/consume", not bad)
        chk("正常候选仍在", any("正常候选留着" in r["text"] for r in pending._read()))

    print(f"\n待定候选账：{PASS} 通过 / {FAIL} 失败")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
