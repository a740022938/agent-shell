r"""真机验收：拿"别人发来的"办公文件改一遍，看改完像不像人改的。

单测里的样本都是我们自己用 python-docx / openpyxl 造的，造得干净；
真实模板常带页眉、合并表头、中文字体（w:eastAsia）、列宽、数字格式，
这些东西单测一个都没覆盖。这一段就照着"同事发来一份周报、一张月表"的样子造样本，
让真模型上手改，改完**重开文件**逐条核。

跑法：venv\Scripts\python.exe scripts\try_office_live.py
注意：会真调接口（花配置里那把 key 的额度），会真写 D:\agent-work\office-live。
"""
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import config, events, tools   # noqa: E402
from core.agent import Agent             # noqa: E402

BOX = Path("D:/agent-work/office-live")
WEEK = "周报.docx"
BOOK = "月度费用表.xlsx"
checks = []


def chk(name, ok, detail=""):
    checks.append(bool(ok))
    print(("  ok  " if ok else "  NG  ") + name + (f"   [{detail}]" if detail else ""))


def _cjk(run, name="宋体"):
    """python-docx 的 font.name 只管西文，中文字体得往 rFonts 的 eastAsia 上钉。"""
    from docx.oxml.ns import qn
    run.font.name = name
    run._element.rPr.rFonts.set(qn("w:eastAsia"), name)


def make_week():
    """一份"同事发来"的中文周报：页眉 + 居中标题 + 宋体小四正文 + 一张表。"""
    from docx.enum.table import WD_TABLE_ALIGNMENT
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Pt
    from docx import Document

    d = Document()
    d.sections[0].header.paragraphs[0].text = "某某公司 · 内部文件"

    title = d.add_paragraph()
    title.alignment = WD_ALIGN_PARAGRAPH.CENTER
    tr = title.add_run("十一月第二周工作周报")
    _cjk(tr)
    tr.font.size = Pt(16)
    tr.bold = True

    for line in ["本周完成情况：", "一、完成月度对账，差异两处已闭环。",
                 "二、梳理办公用品库存，补货一批。", "下周计划见附件。"]:
        p = d.add_paragraph()
        p.paragraph_format.first_line_indent = Pt(24)
        p.paragraph_format.line_spacing = 1.5
        r = p.add_run(line)
        _cjk(r)
        r.font.size = Pt(12)

    t = d.add_table(rows=4, cols=2)
    t.style = "Table Grid"
    t.alignment = WD_TABLE_ALIGNMENT.CENTER
    head = ["事项", "负责人"]
    for i, txt in enumerate(head):
        cell = t.rows[0].cells[i]
        cell.text = ""
        r = cell.paragraphs[0].add_run(txt)
        _cjk(r)
        r.bold = True
        cell.paragraphs[0].alignment = WD_ALIGN_PARAGRAPH.CENTER
    for i, (a, b) in enumerate([("对账", "王工"), ("补货", "李工"), ("周会", "张工")], start=1):
        t.rows[i].cells[0].text = a
        t.rows[i].cells[1].text = b
    d.save(str(BOX / WEEK))


def make_book():
    """一张"别人做的"月表：合并大标题 + 表头 + 数据 + 合并合计行 + 列宽 + 千分位。"""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font

    wb = Workbook()
    ws = wb.active
    ws.title = "费用"
    ws["A1"] = "2026 年 11 月费用明细"
    ws.merge_cells("A1:F1")
    ws["A1"].font = Font(bold=True, size=14)
    ws["A1"].alignment = Alignment(horizontal="center")
    for i, h in enumerate(["项目", "预算", "实际", "差额", "负责人", "备注"], start=1):
        c = ws.cell(row=2, column=i, value=h)
        c.font = Font(bold=True)
        c.alignment = Alignment(horizontal="center")
    rows = [("房租", 4000, 4000, -200, "王工", ""),
            ("水电", 700, 620, 80, "李工", ""),
            ("办公用品", 300, 350, -50, "李工", ""),
            ("差旅", 1000, 1200, -200, "张工", ""),
            ("临时工工资", 800, 800, 0, "赵工", "待核")]
    for i, row in enumerate(rows, start=3):
        for j, v in enumerate(row, start=1):
            ws.cell(row=i, column=j, value=v)
    ws["A8"] = "合计"
    ws.merge_cells("A8:B8")
    ws["C8"] = "=SUM(C3:C7)"
    for col, w in zip("ABCDEF", (12, 10, 10, 8, 8, 14)):
        ws.column_dimensions[col].width = w
    for r in ws.iter_rows(min_row=3, max_row=8, min_col=2, max_col=4):
        for c in r:
            c.number_format = "#,##0"
    wb.save(str(BOX / BOOK))


def watch(agent):
    seen = []
    real = agent.client.stream

    def spy(messages, tool_schemas, *a, **kw):
        seen.append({"n_tools": len(tool_schemas or [])})
        return real(messages, tool_schemas, *a, **kw)

    agent.client.stream = spy
    return seen


def drive(cfg, text, tag, steps=20):
    cfg = dict(cfg)
    cfg["max_steps"] = steps
    cfg["ask_timeout"] = 15
    tools.configure(cfg)
    tools.load_all()
    evs = []
    ag = Agent(cfg, evs.append)
    ag.add_user(text)
    seen = watch(ag)
    t0 = time.time()
    ag.run()
    said = "".join(e.get("text", "") for e in evs if e["type"] == events.DELTA)
    done = next((e for e in evs if e["type"] == events.DONE), {})
    used = [e.get("name") for e in evs if e["type"] == events.TOOL_CALL]
    print(f"  [{tag}] {time.time() - t0:.1f}s · 请求 {len(seen)} 次 · 工具 {len(used)} 刀 · "
          f"收尾「{done.get('reason')}」")
    print(f"  [{tag}] 用了：{used}")
    return ag, evs, seen, said, done, used


def main():
    cfg = config.load()
    print(f"服务商 {cfg.get('provider')} / 模型 {config.active(cfg).get('model')}")
    BOX.mkdir(parents=True, exist_ok=True)
    make_week()
    make_book()
    before = {f.name for f in BOX.iterdir()}      # 废话文件就靠这一份快照抓
    print(f"样本：{BOX}\n  周报.docx（页眉 / 居中标题 / 宋体小四正文 / 表格）\n"
          f"  月度费用表.xlsx（合并大标题 / 表头 / 合并合计行 / 列宽 / 千分位）")

    print("\n— 第一轮：改表（删一行 + 填合并表旁边的格子）—")
    task1 = (f"改一下 {BOX / BOOK}：把「临时工工资」整行删掉；"
             f"把「房租」这一行的实际金额改成 3800，备注写「已核对」。改完说清改了哪几格。")
    ag1, evs1, seen1, said1, done1, used1 = drive(cfg, task1, "改表")
    chk("真用了 doc_patch", "doc_patch" in used1, used1[:8])
    from openpyxl import load_workbook
    wb = load_workbook(str(BOX / BOOK))
    ws = wb["费用"]
    col = {str(ws.cell(row=2, column=i).value or "").strip(): i for i in range(1, 7)}
    names = [str(ws.cell(row=r, column=1).value or "").strip() for r in range(3, 12)]
    chk("「临时工工资」那行没了", "临时工工资" not in names, names)
    rent = next((r for r in range(3, 12) if str(ws.cell(row=r, column=1).value or "").strip() == "房租"), None)
    chk("房租还在，实际金额是 3800",
        rent is not None and str(ws.cell(row=rent, column=col.get("实际", 3)).value).strip() == "3800",
        rent and (rent, ws.cell(row=rent, column=col.get("实际", 3)).value))
    chk("备注写上了「已核对」",
        rent is not None and "已核对" in str(ws.cell(row=rent, column=col.get("备注", 6)).value or ""),
        rent and ws.cell(row=rent, column=col.get("备注", 6)).value)
    merged = {str(x) for x in ws.merged_cells.ranges}
    chk("合并大标题没被拆", "A1:F1" in merged, merged)
    chk("合计行的合并区跟着上移一格（A8:B8 → A7:B7）", "A7:B7" in merged, merged)
    total = next((r for r in range(3, 12)
                  if str(ws.cell(row=r, column=1).value or "").strip() == "合计"), None)
    chk("合计行的字还在原位", total is not None, total)
    wb.close()

    print("\n— 第二轮：改文档（段尾补一句 + 改页眉）—")
    task2 = (f"改一下 {BOX / WEEK}：在最后补一段「本周无重大风险事项。」，格式跟上面的正文一样；"
             f"页眉里的「内部文件」改成「内部资料」。")
    ag2, evs2, seen2, said2, done2, used2 = drive(cfg, task2, "改文档")
    chk("真用了 doc_patch", "doc_patch" in used2, used2[:8])
    from docx import Document
    from docx.shared import Pt
    d = Document(str(BOX / WEEK))
    last = d.paragraphs[-1]
    chk("末段就是补的那句", last.text.strip() == "本周无重大风险事项。", last.text)
    run = last.runs[0] if last.runs else None
    chk("字体跟着正文（宋体）", run is not None and run.font.name == "宋体", run and run.font.name)
    chk("字号跟着正文（12pt）", run is not None and run.font.size == Pt(12), run and run.font.size)
    chk("首行缩进跟着正文（24pt）",
        last.paragraph_format.first_line_indent == Pt(24), last.paragraph_format.first_line_indent)
    chk("行距跟着正文（1.5）", last.paragraph_format.line_spacing == 1.5, last.paragraph_format.line_spacing)
    head = d.sections[0].header.paragraphs[0].text
    chk("页眉改成了「内部资料」", "内部资料" in head, head)
    tb = d.tables[0] if d.tables else None
    chk("表格还在、没被改花", tb is not None and tb.rows[0].cells[0].text.strip() == "事项",
        tb and tb.rows[0].cells[0].text)

    print("\n— 第三关：有没有多写废话文件 —")
    # 用户要的是「文件改好」，不是多一份「修改留痕.md」。真机上这件事发生过两次。
    after = {f.name for f in BOX.iterdir()}
    extra = sorted(after - before - {WEEK, BOOK})
    chk("除了这两件，没多写别的文件", not extra, extra)

    print("\n证据：")
    print("  改表回话：", (said1 or "")[:200].replace("\n", " "))
    print("  改文档回话：", (said2 or "")[:200].replace("\n", " "))

    bad = sum(1 for v in checks if not v)
    print(f"\n真机办公验收：{len(checks) - bad}/{len(checks)} "
          + ("通过" if not bad else f"失败 {bad} 项"))
    print(f"改完的文件留在 {BOX}，可以自己打开看")
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())
