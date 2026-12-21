"""doc_write：轻标记文本 → .docx / .xlsx / .pdf，按后缀自动分流。

真的把文件打开来核（docx / openpyxl / pypdf 各读一遍），不看回执说什么。
"""
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import config, tools, verify  # noqa: E402
from core.tools import registry  # noqa: E402
from core.tools.builtin import fs  # noqa: E402

checks = []

MD = ("# 周报\n\n本周做了三件事：\n- 修了并发\n- 补了文档\n- 打包\n\n"
      "## 数据\n\n| 项目 | 数 |\n|---|---|\n| 脚本 | 94 |\n| 工具 | 56 |\n\n"
      "1. 第一步\n2. 第二步\n")


def check(name, ok, detail=""):
    checks.append(ok)
    print(("  OK  " if ok else "  FAIL") + f" {name}" + (f" — {detail}" if detail else ""))


def call(name, args):
    try:
        return registry.call(name, args)
    except Exception as e:                    # noqa: BLE001
        return f"{type(e).__name__}: {e}"


def main():
    work = ROOT / "data" / "office-test"
    bak = ROOT / "data" / "office-test-bak"
    shutil.rmtree(work, ignore_errors=True)
    shutil.rmtree(bak, ignore_errors=True)
    work.mkdir(parents=True)
    fs.BACKUP_ROOT = bak

    cfg = config.load()
    cfg["work_dir"] = str(work)
    cfg["access"] = "full"
    tools.configure(cfg)
    tools.load_all()

    # ---- 1. Word ----
    print("1. .docx")
    r = call("doc_write", {"path": "周报.docx", "content": MD, "title": "周报 12-21"})
    print("  ", r)
    p = work / "周报.docx"
    check("文件真的落盘且有内容", p.is_file() and p.stat().st_size > 5000, r)
    check("回执报段数", "段" in r, r)
    from docx import Document
    d = Document(str(p))
    texts = [x.text for x in d.paragraphs]
    check("标题进了文档属性", d.core_properties.title == "周报 12-21", d.core_properties.title)
    check("一级标题是标题不是正文", "周报" in texts
          and any(x.style.name.startswith("Heading") and x.text == "周报" for x in d.paragraphs))
    check("正文段落都在", "本周做了三件事：" in texts and "修了并发" in texts, texts[:6])
    check("列表成了列表样式",
          any(x.text == "修了并发" and x.style.name == "List Bullet" for x in d.paragraphs))
    check("编号成了编号样式",
          any(x.text == "第一步" and x.style.name == "List Number" for x in d.paragraphs))
    check("表格是表格：表头 + 两行", len(d.tables) == 1 and len(d.tables[0].rows) == 3,
          f"{len(d.tables)} 张表")
    check("表格内容对得上",
          [c.text for c in d.tables[0].rows[1].cells] == ["脚本", "94"])

    # 模型常把「标题叫 X」同时写进 title 和正文第一行，文档顶上会出两个 X
    r1b = call("doc_write", {"path": "重名.docx", "content": "# 周报\n\n正文一句\n",
                             "title": "周报"})
    rb = Document(str(work / "重名.docx"))
    check("标题和正文一级标题重名时只留一个",
          [p.text for p in rb.paragraphs if p.text].count("周报") == 1,
          [p.text for p in rb.paragraphs if p.text])

    # ---- 2. Excel：rows 直给 ----
    print("2. .xlsx（rows）")
    r2 = call("doc_write", {
        "path": "成绩.xlsx", "content": "", "sheet": "成绩",
        "rows": [["姓名", "分数"], ["张三", 90], ["李四", 85.5], ["007", 7]],
    })
    print("  ", r2)
    from openpyxl import load_workbook
    wb = load_workbook(str(work / "成绩.xlsx"))
    ws = wb["成绩"]
    check("工作表名生效", ws.title == "成绩", ws.title)
    check("表头加粗且冻结首行", ws["A1"].font.bold is True and ws.freeze_panes == "A2")
    check("数字是真数字（能求和）", ws["B2"].value == 90 and isinstance(ws["B2"].value, int),
          repr(ws["B2"].value))
    check("小数保留成浮点", ws["B3"].value == 85.5, repr(ws["B3"].value))
    check("007 这种编号不被转成 7", ws["A4"].value == "007", repr(ws["A4"].value))
    check("回执报行列", "4 行" in r2, r2)

    # ---- 3. Excel：从文章里的表格长出来 ----
    print("3. .xlsx（表格块）")
    r3 = call("doc_write", {"path": "数据.xlsx", "content": MD})
    wb3 = load_workbook(str(work / "数据.xlsx"))
    ws3 = wb3.active
    check("表格块被认出来", ws3["A1"].value == "项目" and ws3["B2"].value == 94,
          [ws3["A1"].value, ws3["B2"].value])
    check("默认表名 Sheet1", ws3.title == "Sheet1", ws3.title)
    check("回执没报错", "已生成" in r3, r3)

    # ---- 4. Excel：什么都没有就不硬造 ----
    print("4. 空内容")
    r4 = call("doc_write", {"path": "空.xlsx", "content": ""})
    check("空内容老实拒绝", "没有内容" in r4 or "内容是空的" in r4, r4)
    check("拒绝时不落空文件", not (work / "空.xlsx").exists())

    # ---- 5. PDF ----
    print("5. .pdf")
    r5 = call("doc_write", {"path": "周报.pdf", "content": MD, "title": "周报 12-21"})
    print("  ", r5)
    from pypdf import PdfReader
    rd = PdfReader(str(work / "周报.pdf"))
    body = rd.pages[0].extract_text() or ""
    check("PDF 生成了", len(rd.pages) >= 1, r5)
    check("中文真的写进去了（不是方框）", "周报" in body and "脚本" in body, body[:60])
    check("回执报页数", "页" in r5, r5)

    # ---- 6. 别的后缀：退成纯文本，别假装生成 ----
    print("6. 别的后缀")
    r6 = call("doc_write", {"path": "说明.md", "content": MD})
    check("落到文本并说明", "纯文本" in r6 and (work / "说明.md").is_file(), r6)

    # ---- 7. 覆盖前备份 ----
    print("7. 备份")
    r7 = call("doc_write", {"path": "周报.docx", "content": "# 第二版\n\n改过一遍\n"})
    check("覆盖时备份了原件", "已备份" in r7, r7)
    check("新版本内容生效",
          "改过一遍" in "".join(x.text for x in Document(str(p)).paragraphs))

    # ---- 8. 自检接上了 ----
    print("8. 自检")
    ledger = []
    verify.note(ledger, "doc_write", {"path": "周报.docx"})
    v = verify.check(ledger, str(work), answer="生成好了")
    check("自检认这个产物", v["ok"] and any("在" in x for x in v["lines"]), v["lines"])
    from core.agent import Agent
    check("产物卡映射登记了 doc_write / edit_file / zip_pack",
          all(k in Agent.ARTIFACT_ARGS for k in ("doc_write", "edit_file", "zip_pack")),
          list(Agent.ARTIFACT_ARGS))

    ok = all(checks)
    print(f"\ndoc_write 测试 {sum(checks)}/{len(checks)}:", "通过" if ok else "失败")
    shutil.rmtree(work, ignore_errors=True)
    shutil.rmtree(bak, ignore_errors=True)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
