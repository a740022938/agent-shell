"""真机验证：模型会不会「在原文件上改」，还是照样整篇重出。

单测（tests\\test_patch.py）验的是工具本身；这里验另一半——**模型侧**：给一句
「把报价单里 120 改成 150、账目表 B2 改成 1500」，它走 doc_patch，还是偷懒用
doc_write 把两份文件重写一遍（那样人家原来的样式就没了）。

判据五条，全是硬的（只认盘上的实物）：
  1. 真调了 `doc_patch`，而且没对这两份文件用 `doc_write`；
  2. 报价单里 150 在、120 没了；
  3. 报价单的「形」还在：标题仍是标题样式、表还是 3 行；
  4. 账目表 B2 盘上是 1500；
  5. 收尾自检通过（它自己核过，不是嘴上说成了）。
"""
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import config, events, tools  # noqa: E402
from core.agent import Agent  # noqa: E402
from core.session import Session  # noqa: E402
from core.tools import registry  # noqa: E402

checks = []


def chk(name, ok, detail=""):
    checks.append(bool(ok))
    print(("  ok  " if ok else "  NG  ") + name + (f"   [{detail}]" if detail else ""))


def main():
    cfg = config.load()
    tools.configure(cfg)
    tools.load_builtin()
    wd = Path(cfg.get("work_dir"))

    d = wd / "_改文档样本"
    d.mkdir(parents=True, exist_ok=True)
    doc = d / "报价单.docx"
    xls = d / "账目.xlsx"
    doc.unlink(missing_ok=True)
    xls.unlink(missing_ok=True)
    registry.call("doc_write", {
        "path": str(doc), "title": "报价单", "content":
        "# 报价单\n\n型号与单价如下：\n\n| 型号 | 单价 |\n|---|---|\n| A1 | 120 |\n| A2 | 200 |\n",
    })
    registry.call("doc_write", {
        "path": str(xls), "content": "", "rows":
        [["项目", "金额"], ["房租", 1200], ["水电", 300]],
    })
    print(f"样本：{d}")

    calls, answer, notes = [], [], []

    def emit(ev):
        t = ev.get("type")
        if t == events.TOOL_CALL:
            calls.append(ev.get("name"))
        elif t == events.DELTA:
            answer.append(ev.get("text") or "")
        elif t == events.NOTE:
            notes.append(ev.get("text") or "")
        elif t == events.ERROR:
            print("  模型报错:", ev.get("message"))

    task = (f"两份文件在 {d} 里，都在**原文件上改**，别重出一份：\n"
            "1) 报价单.docx：A1 那个型号的单价 120 改成 150，别的都别动。\n"
            "2) 账目.xlsx：B2 格（房租那个数）从 1200 改成 1500。\n")
    sess = Session()
    sess.messages.append({"role": "user", "content": task})

    print("\n— 交给真实模型 —")
    t0 = time.time()
    Agent(cfg, emit, sess).run()
    cost = time.time() - t0
    text = "".join(answer)
    print(f"  用时 {cost:.1f}s，调了 {len(calls)} 次：{calls}")
    print("— 它说 —")
    for ln in text.strip().splitlines()[:8]:
        print("  " + ln)

    chk("走了 doc_patch（没整篇重出）",
        "doc_patch" in calls and "doc_write" not in calls, calls)

    if doc.is_file():
        from docx import Document
        dd = Document(str(doc))
        cells = [c.text for t in dd.tables for r in t.rows for c in r.cells]
        paras = [p for p in dd.paragraphs if p.text]
        chk("报价单里 150 在、120 没了", "150" in cells and "120" not in cells, cells)
        chk("标题还是标题样式",
            bool(paras) and paras[0].style.name.lower().startswith(("heading", "title")),
            paras[0].style.name if paras else "")
        chk("表还是 3 行", bool(dd.tables) and len(dd.tables[0].rows) == 3,
            [len(t.rows) for t in dd.tables])
    else:
        chk("报价单还在", False, "文件不见了")

    if xls.is_file():
        import openpyxl
        wb = openpyxl.load_workbook(str(xls), data_only=True)
        try:
            v = wb.active["B2"].value
        finally:
            wb.close()
        chk("账目 B2 盘上是 1500", v == 1500, repr(v))
    else:
        chk("账目表还在", False, "文件不见了")

    chk("收尾自检过了", any("自检通过" in n for n in notes), notes[:2])

    print(f"\n真机改文档 {sum(checks)}/{len(checks)}:",
          "通过" if all(checks) else "失败", f"· {cost:.1f}s")

    try:
        for p in d.iterdir():
            p.unlink()
        d.rmdir()
    except OSError:
        pass
    return 0 if all(checks) else 1


if __name__ == "__main__":
    sys.exit(main())
