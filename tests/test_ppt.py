"""ppt_write / ppt_patch：新建演示文稿、换文字、末尾补页，含错误分支与台账。

每步真落盘再用 python-pptx 重开核文字与页数；改工具走备份、重开核对。
"""
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from pptx import Presentation  # noqa: E402

from core import config, tools, verify  # noqa: E402
from core.tools import registry  # noqa: E402
from core.tools.builtin import fs  # noqa: E402

checks = []


def check(name, ok, detail=""):
    checks.append(ok)
    print(("  OK  " if ok else "  FAIL") + f" {name}" + (f" — {detail}" if detail else ""))


def call(name, args):
    try:
        return registry.call(name, args)
    except Exception as e:                    # noqa: BLE001
        return f"{type(e).__name__}: {e}"


def dump(path: Path) -> str:
    prs = Presentation(str(path))
    return "\n".join(sh.text_frame.text for s in prs.slides for sh in s.shapes
                     if sh.has_text_frame and sh.text_frame.text.strip()), len(prs.slides._sldIdLst)


def main():
    work = ROOT / "data" / "ppt-test"
    bak = ROOT / "data" / "ppt-test-bak"
    shutil.rmtree(work, ignore_errors=True)
    shutil.rmtree(bak, ignore_errors=True)
    work.mkdir(parents=True)
    fs.BACKUP_ROOT = bak

    cfg = config.load()
    cfg["work_dir"] = str(work)
    cfg["access"] = "full"
    tools.configure(cfg)
    tools.load_all()

    # ---- 1. 新建：封面 + 两页内容 ----
    print("1. 新建（封面 + 内容页）")
    r = call("ppt_write", {"path": "demo.pptx", "cover": "年度汇报", "title": "2026",
                            "slides": [{"title": "上半年", "bullets": ["营收 20%", "成本 8%"]},
                                       {"title": "下半年", "bullets": ["拓新客"]}]})
    txt, n = dump(work / "demo.pptx")
    check("三页（封面+2）", n == 3, n)
    check("封面标题在", "年度汇报" in txt, txt)
    check("内容要点在", "营收 20%" in txt, txt)
    check("回执报页数", "3 页" in r, r)

    # ---- 2. 新建：无封面 ----
    print("2. 无封面")
    call("ppt_write", {"path": "plain.pptx", "slides": [{"title": "单页", "bullets": ["甲"]}]})
    _, n2 = dump(work / "plain.pptx")
    check("一页内容", n2 == 1, n2)

    # ---- 3. 改：换文字 ----
    print("3. 换文字")
    r3 = call("ppt_patch", {"path": "demo.pptx",
                             "edits": [{"find": "营收 20%", "repl": "营收 25%"}]})
    txt3, _ = dump(work / "demo.pptx")
    check("新字在", "营收 25%" in txt3, txt3)
    check("旧字没了", "营收 20%" not in txt3, txt3)
    check("回执落地", "1/1 条落地" in r3, r3)

    # ---- 4. 改：末尾补一页 ----
    print("4. 补一页")
    r4 = call("ppt_patch", {"path": "demo.pptx",
                             "edits": [{"add": {"title": "收尾", "bullets": ["谢谢"]}}]})
    txt4, n4 = dump(work / "demo.pptx")
    check("补成四页", n4 == 4, n4)
    check("新页标题在", "收尾" in txt4, txt4)

    # ---- 5. 错误分支 ----
    print("5. 错误分支")
    (work / "demo.docx").write_text("占位", encoding="utf-8")
    check("文件不存在", "不存在" in call("ppt_patch", {"path": "没这个.pptx", "edits": []}))
    check("空 edits", "edits 是空" in call("ppt_patch", {"path": "demo.pptx", "edits": []}))
    check("非 pptx", "不能这样改" in call("ppt_patch", {"path": "demo.docx", "edits": []}))
    check("非 pptx 写", "不是 PPT" in call("ppt_write", {"path": "x.docx", "slides": []}))
    check("找不到原文", "没找到" in call("ppt_patch", {"path": "demo.pptx",
          "edits": [{"find": "根本没有的字", "repl": "x"}]}))
    check("新旧相同", "一模一样" in call("ppt_patch", {"path": "demo.pptx",
          "edits": [{"find": "收尾", "repl": "收尾"}]}))

    # ---- 6. 台账 ----
    print("6. 台账")
    ledger = []
    verify.note(ledger, "ppt_write", {"path": "demo.pptx"})
    verify.note(ledger, "ppt_patch", {"path": "demo.pptx"})
    v = verify.check(ledger, str(work), answer="做好了")
    check("产物记进账", any("demo.pptx" in x for x in v["lines"]), v["lines"])

    ok = all(checks)
    print(f"\nppt 测试 {sum(checks)}/{len(checks)}:", "通过" if ok else "失败")
    shutil.rmtree(work, ignore_errors=True)
    shutil.rmtree(bak, ignore_errors=True)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
