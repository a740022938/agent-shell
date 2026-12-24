"""跨会话记忆：记一条、查出来、注入 system prompt。

重点验四件事：写进去能读回来、同一条不重复堆、超长和空内容挡住、
注入时超预算要保最近的（旧的先丢）。
"""
import sys
import tempfile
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


def main() -> int:
    with tempfile.TemporaryDirectory() as td:
        mem.PATH = Path(td) / "memory.md"

        print("— 空记忆 —")
        chk("没文件时 digest 为空", mem.digest() == "", repr(mem.digest()))
        chk("没文件时 count 是 0", mem.count() == 0)
        chk("recall 说话不冷场", "还是空的" in mem.recall())

        print("— 收短句 tighten_summary —")
        t = mem.tighten_summary
        chk("空串返回空", t("   ", 20) == "")
        chk("中文句号切首句", t("第一句结论。第二句尾巴", 80) == "第一句结论", t("第一句结论。第二句尾巴", 80))
        chk("分号也断句", t("甲；乙", 80) == "甲", t("甲；乙", 80))
        chk("换行也断句", t("甲\n乙", 80) == "甲", t("甲\n乙", 80))
        chk("表格片段截到竖线前", t("结论 | 表格列A | 列B", 80) == "结论", t("结论 | 表格列A | 列B", 80))
        chk("剥列表/引用前缀", t("- 结论句", 80) == "结论句" and t("> 结论句", 80) == "结论句")
        chk("折叠空白", t("多   空格\t再空格", 80) == "多 空格 再空格", t("多   空格\t再空格", 80))
        chk("版本号不在句中断句", t("版本 v1.2.3 已发布。尾巴", 80) == "版本 v1.2.3 已发布", t("版本 v1.2.3 已发布。尾巴", 80))
        long = "字" * 60
        out = t(long, 20)
        chk("超长截断带省略号", out.endswith("…") and len(out) <= 21, out)
        chk("限长内不补省略号", t("短", 20) == "短")

        print("— 记一条 —")
        out = mem.remember("agent-shell", "回归脚本 tests\\regress.ps1，54 个，跑前把界面最小化")
        chk("写入成功", "已记入" in out, out)
        chk("文件真的落盘了", mem.PATH.exists())
        chk("count 是 1", mem.count() == 1, mem.count())
        body = mem.PATH.read_text(encoding="utf-8")
        chk("有节标题", "## agent-shell" in body, body)
        chk("条目带日期", "- 20" in body, body)

        print("— 查出来 —")
        out = mem.recall("regress")
        chk("按关键词命中", "regress.ps1" in out, out)
        out = mem.recall("不存在的词")
        chk("查不到有提示", "没有匹配" in out, out)

        print("— 重复与分节 —")
        before = mem.count()
        mem.remember("agent-shell", "回归脚本 tests\\regress.ps1，54 个，跑前把界面最小化")
        chk("同一条不重复堆", mem.count() == before, mem.count())
        mem.remember("工具箱Pro", "独立磁盘 + 独立 venv，不并依赖")
        chk("分节生效", mem.count() == before + 1, mem.count())
        out = mem.recall(section="工具箱")
        chk("按节过滤", "独立 venv" in out and "regress" not in out, out)

        print("— 挡脏数据 —")
        chk("空内容被挡", "没写内容" in mem.remember("x", "   "))
        chk("超长被挡", "太长" in mem.remember("x", "啊" * 300))

        print("— 删一条（forget）—")
        mem.BACKUP_DIR = Path(td) / "bak"
        mem.remember("端口", "本地引擎端口 8686")
        mem.remember("端口", "备用引擎端口 8188")

        chk("太短不猜", "要说清删哪条" in mem.forget("端口"))
        chk("查无此条照实说", "没有包含" in mem.forget("绝对没有这段原文"))
        out = mem.forget("引擎端口")
        chk("命中多条不替人猜", "命中 2 条" in out, out)
        chk("多条时把候选列出来", "8686" in out and "8188" in out, out)

        before = mem.count()
        out = mem.forget("8686")
        chk("唯一命中先出预览", "要删的是这一条" in out, out)
        chk("预览不动文件", mem.count() == before, mem.count())
        out = mem.forget("8686", confirm=True)
        chk("确认后真删", "已删掉一条" in out, out)
        chk("条数减一", mem.count() == before - 1, mem.count())
        chk("删的是那条、另一条还在", "8188" in mem.recall("8188"), mem.recall("8188"))
        chk("删前留了备份",
            mem.BACKUP_DIR.exists() and any(mem.BACKUP_DIR.iterdir()))

        mem.remember("独苗节", "这个节只有这一条孤零零的记录")
        mem.forget("孤零零的记录", confirm=True)
        chk("空节跟着一起撤",
            "## 独苗节" not in mem.PATH.read_text(encoding="utf-8"))

        print("— 注入 —")
        d = mem.digest()
        chk("digest 带节名", "### agent-shell" in d, d[:200])
        chk("digest 带正文", "regress.ps1" in d, d[:200])
        chk("digest 提醒可能过时", "过时" in d, d[:200])

        print("— 预算 —")
        # 直接写文件，不走 remember：这一节要测的是「预算满了先丢旧的」，
        # 而 remember 会把只差一个数字的句子当成「同一件事的改写」——
        # 那是它该做的事，不该在这里被当成 bug。
        rows = "\n".join(
            f"- 2026-01-01 · 第 {i} 条很长的记忆，用来把预算撑爆，内容随便写点什么占地方"
            for i in range(40))
        mem.PATH.write_text(mem.PATH.read_text(encoding="utf-8")
                            + "\n## 老黄历\n\n" + rows + "\n", encoding="utf-8")
        d = mem.digest(budget=800)
        chk("超预算说明还有多少没带上", "没带上" in d, d[-200:])
        chk("最近的在", "第 39 条" in d, d[-400:])
        chk("最旧的被挤掉", "第 0 条" not in d, d[:400])

        print("— 脏数据兜底 —")
        # 坏格式 / 坏日期行混进文件，_read / recall / digest 都不炸，坏行被忽略。
        raw = mem.PATH.read_text(encoding="utf-8")
        raw += ("\n## 脏节\n\n"
                "- 这一行日期是坏的 · 2026-13-99 后面跟着乱码\n"
                "- 2026-02-30 · 月份不存在的条目\n"
                "-   \n"
                "不是列表项的一行乱码\n"
                "- 2026-03-01 · 正常条目留着\n")
        mem.PATH.write_text(raw, encoding="utf-8")
        bad = False
        try:
            _ = mem._read()
            _ = mem.recall("脏节")
            _ = mem.digest()
        except Exception:  # noqa: BLE001
            bad = True
        chk("脏行不炸 _read/recall/digest", not bad)
        chk("正常条目仍在", "正常条目留着" in mem.recall("脏节"), mem.recall("脏节"))

        print("— 换说法改写覆盖 —")
        mem.remember("改写节", "回归脚本用 tests\\regress.ps1 跑全部用例")
        before = mem.count()
        # 骨架被包住、只是补了细节，应覆盖旧条而不是新增。
        mem.remember("改写节", "回归脚本用 tests\\regress.ps1 跑全部用例，跑前把界面最小化")
        chk("改写不堆第二条", mem.count() == before, mem.count())
        out = mem.recall("regress.ps1")
        chk("覆盖成新说法", "界面最小化" in out, out)

        print("— 数字打架单列（tidy 预览不动文件） —")
        mem.remember("冲突节", "本地引擎端口 8686")
        mem.remember("冲突节", "本地引擎端口 8188")
        before = mem.count()
        rep = mem.tidy()
        chk("数字打架进 clashes 报告", "像是改了的事实" in rep, rep)
        chk("冲突两条没被自动并掉", mem.count() == before, mem.count())

        print("— 老账无日期兜底 —")
        raw = mem.PATH.read_text(encoding="utf-8")
        raw += "\n## 无日期节\n\n- 这条老账没带日期，digest/recall 要正常出\n"
        mem.PATH.write_text(raw, encoding="utf-8")
        out = mem.recall("无日期节")
        chk("无日期条目 recall 正常出", "老账没带日期" in out, out)
        d = mem.digest()
        chk("无日期条目 digest 正常出", "老账没带日期" in d, d[:200])

        print("— 节过滤 recall（只回该节） —")
        out = mem.recall(section="改写节")
        chk("只回目标节", "改写节" in out and "冲突节" not in out, out)
        chk("别节内容不串进来", "8188" not in out, out)

        print(f"\n跨会话记忆：{PASS} 通过 / {FAIL} 失败")
        return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
