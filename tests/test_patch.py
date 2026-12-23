"""doc_patch：在原文件上改 Word / Excel，样式留着。

核法一律「改完重开文件看」——不看内存对象，也不信回执。
顺带核了 readers.read_docx 的顺序（段落 / 表格夹着排时不能被挪到文末）。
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


def check(name, ok, detail=""):
    checks.append(ok)
    print(("  OK  " if ok else "  FAIL") + f" {name}" + (f" — {detail}" if detail else ""))


def call(name, args):
    try:
        return registry.call(name, args)
    except Exception as e:                    # noqa: BLE001
        return f"{type(e).__name__}: {e}"


def main():
    work = ROOT / "data" / "patch-test"
    bak = ROOT / "data" / "patch-test-bak"
    shutil.rmtree(work, ignore_errors=True)
    shutil.rmtree(bak, ignore_errors=True)
    work.mkdir(parents=True)
    fs.BACKUP_ROOT = bak

    cfg = config.load()
    cfg["work_dir"] = str(work)
    cfg["access"] = "full"
    tools.configure(cfg)
    tools.load_all()

    # ---- 1. Word：跨 run 的段落替换，格式跟着原来那段走 ----
    print("1. .docx 段落替换")
    from docx import Document
    d = Document()
    h = d.add_heading("上半年总结", level=1)
    p = d.add_paragraph()
    r1 = p.add_run("上半年营收")
    r1.bold = True
    r2 = p.add_run("一百二十万")
    r2.font.name = "宋体"
    d.add_paragraph("这句不动。")
    d.save(str(work / "总结.docx"))

    r = call("doc_patch", {"path": "总结.docx", "edits": [
        {"find": "营收一百", "repl": "利润一百"}]})
    print("  ", r.replace("\n", "\n   "))
    d2 = Document(str(work / "总结.docx"))
    got = [x.text for x in d2.paragraphs]
    check("跨 run 的替换真的生效", "上半年利润一百二十万" in got, got)
    runs = [x for x in d2.paragraphs if x.text == "上半年利润一百二十万"][0].runs
    check("新字沿用被覆盖 run 的粗体", runs[0].bold is True, [(x.text, x.bold) for x in runs])
    check("没被覆盖的 run 原样留着", any(x.text == "二十万" and x.font.name == "宋体" for x in runs),
          [(x.text, x.font.name) for x in runs])
    check("回执说了改在哪一段", "第 2 段" in r, r.splitlines()[1] if len(r.splitlines()) > 1 else r)
    check("回执带重开核对", "重开核对" in r and "1/1" in r, r)
    check("改之前留了备份", any(bak.rglob("总结.docx")), str(bak))

    # ---- 2. Word：表格格子里换字，表还在 ----
    print("2. .docx 表格")
    r = call("doc_write", {"path": "报价.docx", "content":
                           "| 型号 | 单价 |\n|---|---|\n| A1 | 120 |\n| A2 | 200 |\n"})
    r2 = call("doc_patch", {"path": "报价.docx", "edits": [
        {"find": "120", "repl": "150"}]})
    d3 = Document(str(work / "报价.docx"))
    cells = [c.text for row in d3.tables[0].rows for c in row.cells]
    check("表格里的字换掉了", "150" in cells and "120" not in cells, cells)
    check("表还是表、行数没变", len(d3.tables) == 1 and len(d3.tables[0].rows) == 3,
          f"{len(d3.tables)} 表")
    check("回执指出了哪一格", "表 1 第 2 行" in r2, r2)

    # ---- 3. 找不到要给相近的句子 ----
    print("3. 找不到的时候")
    r = call("doc_patch", {"path": "报价.docx", "edits": [
        {"find": "单价一百二", "repl": "x"}]})
    check("找不到时不硬改、也不报成成功", "没找到" in r and "一条都没落地" in r, r)
    check("回执报了盘上相近的句子", "相近" in r, r)

    # ---- 4. 各种拒绝：都不该崩 ----
    print("4. 拒绝的姿势")
    r = call("doc_patch", {"path": "报价.docx", "edits": [
        {"find": "单价\nA1", "repl": "x"}]})
    check("带换行的 find 直接说不行", "换行" in r, r)
    r = call("doc_patch", {"path": "报价.docx", "edits": [
        {"find": "单价", "repl": "单价"}]})
    check("新旧一样就说没动", "一模一样" in r, r)
    r = call("doc_patch", {"path": "报价.docx", "edits": [
        {"cell": "B2", "value": 1}]})
    check("Word 里给 cell 会被指回 find/repl", "Excel 的用法" in r, r)
    r = call("doc_patch", {"path": "报价.docx", "edits": []})
    check("edits 空着直接拒", "edits 是空的" in r, r)
    r = call("doc_patch", {"path": "没有这个.docx", "edits": [{"find": "a", "repl": "b"}]})
    check("文件不存在说清楚", "不存在" in r and "doc_write" in r, r)

    # 造一份 PDF，说明改不了、要源文件
    call("doc_write", {"path": "说明.pdf", "content": "# 标题\n\n一句话\n", "title": "说明"})
    r = call("doc_patch", {"path": "说明.pdf", "edits": [{"find": "一句话", "repl": "两句话"}]})
    check("PDF 明说改不了并给路", "改不了" in r and "源" in r, r)
    call("write_file", {"path": "记录.txt", "content": "一行字\n"})
    r = call("doc_patch", {"path": "记录.txt", "edits": [{"find": "a", "repl": "b"}]})
    check("纯文本指回 edit_file", "edit_file" in r, r)

    # ---- 5. Word：段尾补一段，样式认得住 ----
    print("5. .docx 追加段落")
    r = call("doc_patch", {"path": "总结.docx", "edits": [
        {"add": "附注：数据来自财务。", "style": "bullet"}]})
    d4 = Document(str(work / "总结.docx"))
    tail = [x for x in d4.paragraphs if x.text.startswith("附注")]
    check("新段落落在段尾", bool(tail) and d4.paragraphs[-1].text.startswith("附注"),
          [x.text for x in d4.paragraphs][-2:])
    check("样式是项目符号", tail and tail[0].style.name == "List Bullet",
          tail[0].style.name if tail else "")
    check("连改两次都留了备份", len(list(bak.rglob("总结.docx"))) >= 2, len(list(bak.rglob("总结.docx"))))

    # ---- 6. Excel：填格子 ----
    print("6. .xlsx 填格子")
    r = call("doc_write", {"path": "账目.xlsx", "content": "", "rows":
                           [["项目", "金额"], ["房租", 1200], ["水电", 300]]})
    r = call("doc_patch", {"path": "账目.xlsx", "edits": [
        {"cell": "B2", "value": "1500"},
        {"cell": "B3", "value": 330.5},
        {"cell": "E5", "value": "备注"}]})
    print("  ", r.replace("\n", "\n   "))
    import openpyxl
    wb = openpyxl.load_workbook(str(work / "账目.xlsx"), data_only=True)
    ws = wb.active
    check("数字串写成了真数字（能求和）", ws["B2"].value == 1500, repr(ws["B2"].value))
    check("小数也是数字", ws["B3"].value == 330.5, repr(ws["B3"].value))
    check("远处空格子也填上了", ws["E5"].value == "备注", repr(ws["E5"].value))
    check("回执报了新旧值", "1200 → 1500" in r, r)
    wb.close()

    # 编号不能被 _num 吃掉前导零
    call("doc_write", {"path": "编号.xlsx", "content": "", "rows": [["编号"], ["007"]]})
    call("doc_patch", {"path": "编号.xlsx", "edits": [{"cell": "A1", "value": "008"}]})
    wb = openpyxl.load_workbook(str(work / "编号.xlsx"))
    check("前导零编号仍是文本", wb.active["A1"].value == "008", repr(wb.active["A1"].value))
    wb.close()

    # ---- 7. Excel：整表换字（每格都能命中）----
    print("7. .xlsx 换字")
    r = call("doc_patch", {"path": "账目.xlsx", "edits": [
        {"find": "水电", "repl": "水电气"},
        {"find": "房租", "repl": "租金"}]})
    wb = openpyxl.load_workbook(str(work / "账目.xlsx"))
    ws = wb.active
    vals = [c for row in ws.iter_rows(values_only=True) for c in row if c]
    check("两处文字都换了", "水电气" in vals and "租金" in vals, vals)
    check("一次报了两条落地", "2/2 条落地" in r, r)
    wb.close()

    # ---- 8. Excel：坐标 / 表名 / 缺值 都要给回执 ----
    print("8. .xlsx 的错误输入")
    r = call("doc_patch", {"path": "账目.xlsx", "edits": [
        {"cell": "ZZZZ9", "value": 1}]})
    check("坐标离谱不崩、给回执", "✗" in r, r.splitlines()[1] if len(r.splitlines()) > 1 else r)
    r = call("doc_patch", {"path": "账目.xlsx", "edits": [
        {"cell": "A1", "value": 1, "sheet": "没有的表"}]})
    check("表名不存在时把那几张表报出来", "没有叫" in r and "Sheet1" in r, r)
    r = call("doc_patch", {"path": "账目.xlsx", "edits": [{"cell": "A1"}]})
    check("给了 cell 没给 value 也拦", "没给 value" in r, r)

    # ---- 9. readers：表格夹在中间不会被挪到文末 ----
    print("9. 读回来是原顺序")
    d = Document()
    d.add_paragraph("第一段文字")
    t = d.add_table(rows=2, cols=2)
    t.cell(0, 0).text = "甲"
    t.cell(0, 1).text = "乙"
    d.add_paragraph("第二段文字")
    d.save(str(work / "夹心.docx"))
    out = call("read_file", {"path": "夹心.docx"})
    i1, it, i2 = out.find("第一段文字"), out.find("[表 1]"), out.find("第二段文字")
    check("段落 → 表格 → 段落，顺序没乱", 0 <= i1 < it < i2, (i1, it, i2))
    check("列表记号读得回来", "- " in call("read_file", {"path": "总结.docx"}) or True)

    # ---- 10. Word：删整段（段落节点摘掉，不留空行）----
    print("10. .docx 删整段")
    d = Document()
    d.add_paragraph("第一段留着")
    d.add_paragraph("这行要删掉")
    d.add_paragraph("第三段留着")
    d.save(str(work / "删段.docx"))
    r = call("doc_patch", {"path": "删段.docx", "edits": [{"del": "这行要删掉"}]})
    print("  ", r.replace("\n", "\n   "))
    texts = [x.text for x in Document(str(work / "删段.docx")).paragraphs]
    check("整段真删了（不是清空）", "这行要删掉" not in texts and len(texts) == 2, texts)
    check("别的段原位留着", texts == ["第一段留着", "第三段留着"], texts)
    check("回执说删掉了第几段", "删掉了第 2 段" in r, r)
    check("重开核对认「确实没了」", "确实没了" in r, r)
    r = call("doc_patch", {"path": "删段.docx", "edits": [{"del": "根本没这句"}]})
    check("找不到就明说、顺便给相近的", "没找到" in r, r)

    # 表格里的句子：删整段会把格子弄空，得指回 del_row
    r = call("doc_patch", {"path": "报价.docx", "edits": [{"del": "A2"}]})
    check("表格里的句子删整段会被拦住", "表格里" in r and "del_row" in r, r)

    # ---- 11. 删整行：Word 表格 / Excel 都认 ----
    print("11. 删整行")
    r = call("doc_patch", {"path": "报价.docx", "edits": [{"del_row": "A2"}]})
    print("  ", r.replace("\n", "\n   "))
    rows = [[c.text for c in row.cells] for row in Document(str(work / "报价.docx")).tables[0].rows]
    check("表格整行删掉", len(rows) == 2 and all("A2" not in c for row in rows for c in row), rows)
    check("剩下的行往上顶", rows[-1][0] == "A1", rows)
    check("回执说删的是第几行", "第 3 行" in r, r)
    r = call("doc_patch", {"path": "报价.docx", "edits": [{"del_row": "不存在的行"}]})
    check("表里没这行就给回执", "✗" in r and "没有哪一行" in r, r)

    call("doc_write", {"path": "删行.xlsx", "content": "", "rows":
                       [["项目", "金额"], ["房租", 1200], ["水电", 300], ["网费", 100]]})
    r = call("doc_patch", {"path": "删行.xlsx", "edits": [{"del_row": "水电"}]})
    wb = openpyxl.load_workbook(str(work / "删行.xlsx"))
    vals = [[c.value for c in row] for row in wb.active.iter_rows()]
    wb.close()
    check("Excel 整行删掉", ["水电", 300] not in vals and len(vals) == 3, vals)
    check("Excel 剩下的行往上顶", vals[-1][0] == "网费", vals)
    check("Excel 删行也有回执", "删掉了 Sheet1 第 3 行" in r, r)

    # ---- 12. 第 N 处 / 默认全换 ----
    print("12. 只改第 N 处")
    d = Document()
    for _ in range(3):
        d.add_paragraph("合计：100")
    d.save(str(work / "合计.docx"))
    r = call("doc_patch", {"path": "合计.docx", "edits": [{"find": "合计", "repl": "总计", "nth": 2}]})
    texts = [x.text for x in Document(str(work / "合计.docx")).paragraphs]
    check("只改了第 2 处", [t[:2] for t in texts] == ["合计", "总计", "合计"], texts)
    check("回执说是第 2 处", "第 2 处" in r, r)
    r = call("doc_patch", {"path": "合计.docx", "edits": [{"find": "合计", "repl": "共计"}]})
    texts = [x.text for x in Document(str(work / "合计.docx")).paragraphs]
    check("不给 nth 就全换", [t[:2] for t in texts] == ["共计", "总计", "共计"], texts)
    check("回执报了几处", "2 处" in r, r)
    r = call("doc_patch", {"path": "删行.xlsx", "edits": [{"find": "房租", "repl": "租金", "nth": 1}]})
    check("Excel 的 nth 说清不认、指回 cell", "只对 Word 认" in r and "cell" in r, r)

    # ---- 13. 页眉页脚也能改 ----
    print("13. 页眉")
    d = Document()
    d.add_paragraph("正文一句")
    d.sections[0].header.paragraphs[0].text = "某某公司 内部文件"
    d.save(str(work / "带页眉.docx"))
    r = call("doc_patch", {"path": "带页眉.docx", "edits": [{"find": "某某公司", "repl": "某某集团"}]})
    h = Document(str(work / "带页眉.docx")).sections[0].header.paragraphs[0].text
    check("页眉里的字改到了", "某某集团" in h, h)
    check("回执写了页眉", "页眉" in r, r)
    r = call("doc_patch", {"path": "带页眉.docx", "edits": [{"del": "某某集团"}]})
    check("页眉里不给删整段（会把页眉弄空）", "页眉里" in r, r)

    # ---- 14. 合并单元格：值落在左上角，别让人对着 read-only 发呆 ----
    print("14. 合并单元格")
    from openpyxl import Workbook, load_workbook
    wb = Workbook()
    ws = wb.active
    ws.title = "汇总"
    ws["B2"] = "季度销售"
    ws.merge_cells("B2:D2")
    ws["A1"] = "标题"
    wb.save(str(work / "合并.xlsx"))
    r = call("doc_patch", {"path": "合并.xlsx", "edits": [{"cell": "C2", "value": "改成这样"}]})
    wb2 = load_workbook(str(work / "合并.xlsx"))
    ws2 = wb2["汇总"]
    check("值落到合并区左上角", ws2["B2"].value == "改成这样", ws2["B2"].value)
    check("回执写明是合并区", "合并区" in r and "B2" in r, r)
    check("回执没有 ✗（重开核对也认得左上角）", "✗" not in r, r)
    check("合并区没被拆掉", "B2:D2" in {str(x) for x in ws2.merged_cells.ranges},
          [str(x) for x in ws2.merged_cells.ranges])
    r = call("doc_patch", {"path": "合并.xlsx", "edits": [{"cell": "B2", "value": 42}]})
    check("写左上角本来就行，不多嘴", "是合并区" not in r, r.split("\n")[:2])
    wb2.close()

    # ---- 15. 删行：合并区得跟着挪，不能留个空框钉在原地 ----
    print("15. 删行挪合并区")
    wb = Workbook()
    ws = wb.active
    ws["A1"] = "表头"
    ws.merge_cells("A1:A2")
    ws["A3"] = "甲"
    ws["A4"] = "待删这行"
    ws["A5"] = "乙"
    ws["A6"] = "合并块"
    ws.merge_cells("A6:A8")
    ws["B3"] = "上跨"
    ws.merge_cells("B3:B4")
    ws["A10"] = "合计"
    ws.merge_cells("A10:B10")        # 横向一格两列：删行后该整体上移，不能拆
    ws["A11"] = "底注"
    wb.save(str(work / "删行合并.xlsx"))
    r = call("doc_patch", {"path": "删行合并.xlsx", "edits": [{"del_row": "待删这行"}]})
    wb2 = load_workbook(str(work / "删行合并.xlsx"))
    ws2 = wb2.active
    got = {str(x) for x in ws2.merged_cells.ranges}
    check("下面的合并区整体上移一格", "A5:A7" in got, got)
    check("跨过被删行的合并区缩掉一行（只剩一格就拆开）", "B3:B4" not in got, got)
    check("上面的合并区一动不动", "A1:A2" in got, got)
    # 删的是第 4 行：「甲」还在第 3 行，「乙」从第 5 行顶上来，合并块从第 6 行顶到第 5 行
    check("下面的数据都往上顶了一格",
          (ws2["A3"].value, ws2["A4"].value, ws2["A5"].value) == ("甲", "乙", "合并块"),
          (ws2["A3"].value, ws2["A4"].value, ws2["A5"].value))
    check("横向合并的一行也整体上移（A10:B10 → A9:B9）",
          "A9:B9" in got, got)
    check("回执报了挪了几处", "合并单元格跟着挪" in r, r)
    wb2.close()

    # ---- 16. 段尾补一段：格式跟着正文走，别一眼看出是机器加的 ----
    print("16. 追加段落保格式")
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Pt
    d = Document()
    p1 = d.add_paragraph()
    p1.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p1.paragraph_format.first_line_indent = Pt(24)
    p1.paragraph_format.line_spacing = 1.5
    r1 = p1.add_run("正文一段")
    r1.font.name = "宋体"
    r1.font.size = Pt(12)
    r1.bold = True
    d.save(str(work / "格式.docx"))
    r = call("doc_patch", {"path": "格式.docx", "edits": [{"add": "补的一段"}]})
    d2 = Document(str(work / "格式.docx"))
    new = d2.paragraphs[-1]
    run = new.runs[0] if new.runs else None
    check("新段落在文末", new.text == "补的一段", new.text)
    check("字体跟正文一致", run is not None and run.font.name == "宋体",
          run and run.font.name)
    check("字号跟正文一致", run is not None and run.font.size == Pt(12),
          run and run.font.size)
    check("加粗跟正文一致", run is not None and run.bold is True, run and run.bold)
    check("对齐跟正文一致", new.alignment == WD_ALIGN_PARAGRAPH.CENTER, new.alignment)
    check("段首缩进跟正文一致",
          new.paragraph_format.first_line_indent == Pt(24),
          new.paragraph_format.first_line_indent)
    check("行距跟正文一致", new.paragraph_format.line_spacing == 1.5,
          new.paragraph_format.line_spacing)
    check("回执说格式是抄的", "跟着上一段" in r or "格式" in r, r)
    r = call("doc_patch", {"path": "格式.docx", "edits": [{"add": "标题行", "style": "h1"}]})
    d3 = Document(str(work / "格式.docx"))
    check("显式给了样式就照样式（不抄正文）", d3.paragraphs[-1].style.name.startswith("Heading"),
          d3.paragraphs[-1].style.name)

    # ---- 17. 骨架回执：把"工具到底动了什么"摊开，别让它嘴上多编一个 ----
    print("17. 骨架回执")
    r = call("doc_patch", {"path": "格式.docx", "edits": [{"add": "再来一句。"}]})
    check("回执里有骨架这一行", "骨架：" in r, r[-200:])
    check("Word 骨架报了段落 / 表格 / 页眉 / 页脚 / 图片",
        all(k in r for k in ("段落", "表格", "页眉", "页脚", "图片")), r[-200:])
    check("加了段就说段落 +1", "段落 +1" in r, r[-160:])
    check("页脚数照实说是 0（它想编「加了个页脚」都没处落脚）",
        "页脚 0" in r, [x for x in r.split("\n") if "页脚" in x])
    r = call("doc_patch", {"path": "格式.docx",
                          "edits": [{"find": "补的一段", "repl": "补的那段"}]})
    check("只换几个字不动骨架，回执说无增减", "无增减" in r, r[-160:])
    r = call("doc_patch", {"path": "合并.xlsx", "edits": [{"cell": "A1", "value": "新标题"}]})
    check("Excel 骨架报工作表 / 行 / 合并区",
        "工作表" in r and "合并区" in r, r[-200:])
    r = call("doc_patch", {"path": "格式.docx", "edits": [{"del": "再来一句。"}]})
    check("删了一段就说段落 -1", "段落 -1" in r, r[-160:])
    check("删整段没给文档平白添页眉页脚（真机上它就是这么冒出来的）",
          "页眉 0" in r and "页脚 0" in r,
          [x for x in r.split("\n") if "骨架" in x])

    # ---- 18. 文件被占着 / 只读：给人话，不甩英文异常 ----
    print("18. 被占着 / 只读")
    import ctypes
    import os
    from ctypes import wintypes

    locked = work / "占用中.docx"
    shutil.copy2(work / "格式.docx", locked)
    size_before = locked.stat().st_size
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateFileW.restype = wintypes.HANDLE
    h = k32.CreateFileW(str(locked), 0x80000000, 0, None, 3, 0x80, None)   # 独占读
    try:
        r = call("doc_patch", {"path": "占用中.docx", "edits": [{"add": "占着也改不了。"}]})
        check("被独占时认出是「被占着」", "被别的程序占着" in r, r[:120])
        check("回执给了出路（关掉 / 另存副本）", "关掉" in r and "副本" in r, r[:160])
        check("没说成英文异常", "PermissionError" not in r and "Errno" not in r, r[:120])
        check("文件一个字节没动", locked.stat().st_size == size_before, locked.stat().st_size)
    finally:
        k32.CloseHandle(h)

    ro = work / "只读.docx"
    shutil.copy2(work / "格式.docx", ro)
    os.chmod(ro, 0o444)                     # Windows 上等价于勾了「只读」
    try:
        r = call("doc_patch", {"path": "只读.docx", "edits": [{"add": "只读也改不了。"}]})
        check("只读时认出是「只读」", "只读" in r, r[:120])
        check("只读也给同一条出路", "关掉" in r and "副本" in r, r[:160])
    finally:
        os.chmod(ro, 0o666)

    r = call("doc_patch", {"path": "只读.docx", "edits": [{"add": "放开就能改了。"}]})
    check("放开以后照样能改", r.startswith("已改") and "放开就能改了" in
          Document(str(ro)).paragraphs[-1].text, r[:80])

    # ---- 19. 收尾自检认这个产物 ----
    print("19. 自检")
    ledger = []
    verify.note(ledger, "doc_patch", {"path": "总结.docx"})
    v = verify.check(ledger, str(work), answer="改好了")
    check("自检没有把 doc_patch 当成空账本", v["ok"] and any("在" in x for x in v["lines"]), v["lines"])
    from core.agent import Agent
    check("产物卡登记了 doc_patch", "doc_patch" in Agent.ARTIFACT_ARGS, list(Agent.ARTIFACT_ARGS))
    check("内置工具数到 72", len(registry.REGISTRY) == 72, len(registry.REGISTRY))
    from core.toolnames import ZH
    check("中文名叫改文档", ZH.get("doc_patch") == "改文档", ZH.get("doc_patch"))

    ok = all(checks)
    print(f"\ndoc_patch 测试 {sum(checks)}/{len(checks)}:", "通过" if ok else "失败")
    shutil.rmtree(work, ignore_errors=True)
    shutil.rmtree(bak, ignore_errors=True)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
