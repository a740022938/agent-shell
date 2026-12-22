"""文档生成：把一段「轻标记」文本写成 .docx / .xlsx / .pdf。

为什么要有这一条：`write_file` 只能落纯文本，可用户要交的常常是 Word / Excel / PDF。
没有这个工具时只能让模型自己拼 `run_python`——小模型拼脚本的成功率远低于给一段结构化
文本，而且拼脚本这条路把产物卡、收尾自检全绕过去了（自检只认它登记过的工具）。

**收的是文本，不是脚本**。轻标记就四条：`# 标题`、`## 小标题`、`- 列表`、`1. 编号`、
`| a | b |` 表格（第二行 `|---|---|` 是分隔行，也可以不写）。其余每一行就是一段。
模型只要会写字就会用，出错也只错在文字上，不会错在缩进和转义上。

字体全部走系统自带的：Word 用微软雅黑，PDF 用 msyh.ttc（reportlab 需要显式注册
CJK 字体，不然中文全变方框）。
"""
import re
import time
from pathlib import Path

from ...readers import size_text
from ..registry import resolve, tool
from . import fs as _fs

DOCX = ".docx"
XLSX = ".xlsx"
PDF = ".pdf"

# PDF 的中文字体：按顺序找第一个能注册上的。msyh.ttc 是 Win8 以后都有的
_PDF_FONTS = (
    ("MSYH", "C:/Windows/Fonts/msyh.ttc", 0),
    ("SIMHEI", "C:/Windows/Fonts/simhei.ttf", 0),
    ("SIMSUN", "C:/Windows/Fonts/simsun.ttc", 0),
)
_PDF_FONT = None          # 注册一次就够了，进程里缓存


def _blocks(text: str) -> list:
    """把轻标记文本拆成块：("h1|h2|h3|li|ol|p|table", 内容)。"""
    out = []
    lines = (text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    i = 0
    while i < len(lines):
        s = lines[i].strip()
        if not s:
            i += 1
            continue
        if s.startswith("|"):                       # 表格：连着几行 | 都算一张
            rows = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                cells = [c.strip() for c in lines[i].strip().strip("|").split("|")]
                if not all(set(c) <= set("-: ") for c in cells):   # 跳过 |---|---|
                    rows.append(cells)
                i += 1
            if rows:
                out.append(("table", rows))
            continue
        if s.startswith("### "):
            out.append(("h3", s[4:].strip()))
        elif s.startswith("## "):
            out.append(("h2", s[3:].strip()))
        elif s.startswith("# "):
            out.append(("h1", s[2:].strip()))
        elif s.startswith(("- ", "* ", "• ")):
            out.append(("li", s[2:].strip()))
        elif re.match(r"^\d{1,3}[.、)]\s*", s):
            out.append(("ol", re.sub(r"^\d{1,3}[.、)]\s*", "", s)))
        else:
            out.append(("p", s))
        i += 1
    return out


# ---------- .docx ----------

def _docx(path: Path, blocks: list, title: str) -> str:
    from docx import Document
    from docx.oxml.ns import qn
    from docx.shared import Pt

    doc = Document()
    for name in ("Normal", "Heading 1", "Heading 2", "Heading 3", "Title"):
        try:
            st = doc.styles[name]
        except KeyError:
            continue
        st.font.name = "微软雅黑"
        rpr = st.element.get_or_add_rPr()
        rpr.rFonts.set(qn("w:eastAsia"), "微软雅黑")
    doc.styles["Normal"].font.size = Pt(10.5)

    if title:
        doc.core_properties.title = title
        doc.add_heading(title, level=0)

    for kind, val in blocks:
        if kind == "h1":
            doc.add_heading(val, level=1)
        elif kind == "h2":
            doc.add_heading(val, level=2)
        elif kind == "h3":
            doc.add_heading(val, level=3)
        elif kind == "li":
            doc.add_paragraph(val, style="List Bullet")
        elif kind == "ol":
            doc.add_paragraph(val, style="List Number")
        elif kind == "table":
            cols = max(len(r) for r in val)
            t = doc.add_table(rows=0, cols=cols)
            t.style = "Table Grid"
            for r in val:
                cells = t.add_row().cells
                for j in range(cols):
                    cells[j].text = r[j] if j < len(r) else ""
        else:
            doc.add_paragraph(val)
    doc.save(str(path))
    return f"{len(blocks)} 段"


# ---------- .xlsx ----------

_NUM = re.compile(r"^-?\d+(\.\d+)?$")


def _num(v):
    """数字串转成真数字：Excel 里右对齐、能求和才算表格。"""
    if not isinstance(v, str):
        return v
    s = v.strip()
    if not s:
        return ""
    t = s.replace(",", "")
    if not _NUM.match(t):
        return s
    if t.startswith("0") and len(t.lstrip("-")) > 1 and "." not in t:
        return s                        # 007、0912 这种是编号，不是数
    try:
        return int(t) if "." not in t else float(t)
    except ValueError:
        return s


def _rows_from(blocks: list) -> list:
    """rows 没给时，从内容里凑一张表：先找表格块，再按 Tab / 逗号拆行。"""
    for kind, val in blocks:
        if kind == "table":
            return val
    rows = []
    for kind, val in blocks:
        if kind != "p":
            continue
        parts = val.split("\t") if "\t" in val else (
            [x.strip() for x in val.split(",")] if "," in val else [val])
        rows.append(parts)
    return rows


def _xlsx(path: Path, blocks: list, title: str, rows, sheet: str) -> str:
    from openpyxl import Workbook
    from openpyxl.styles import Font
    from openpyxl.utils import get_column_letter

    data = rows or _rows_from(blocks)
    if not data:
        raise ValueError("xlsx 没有内容：给 rows（二维数组），或给一段用 | 表格 | / Tab / 逗号 写的数据")
    if not isinstance(data, (list, tuple)) or not all(isinstance(r, (list, tuple)) for r in data):
        raise ValueError("rows 要是二维数组，形如 [[\"姓名\",\"分数\"],[\"张三\",90]]")

    wb = Workbook()
    ws = wb.active
    ws.title = (str(sheet or "Sheet1")[:31]) or "Sheet1"
    for r in data:
        ws.append([_num(c) for c in r])
    ws.freeze_panes = "A2"
    for c in ws[1]:
        c.font = Font(bold=True)
    for col in ws.columns:
        letter = get_column_letter(col[0].column)
        wide = 0
        for c in col:
            if c.value is None:
                continue
            txt = str(c.value)
            wide = max(wide, sum(1.7 if ord(ch) > 127 else 1 for ch in txt))
        ws.column_dimensions[letter].width = min(60, max(8, wide + 4))
    if title:
        wb.properties.title = title
    wb.save(str(path))
    return f"{len(data)} 行 × {max(len(r) for r in data)} 列"


# ---------- .pdf ----------

def _pdf_font() -> tuple:
    """找一个能用的中文字体注册给 reportlab，返回 (字体名, 路径)。"""
    global _PDF_FONT
    if _PDF_FONT:
        return _PDF_FONT
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    for name, path, idx in _PDF_FONTS:
        if not Path(path).is_file():
            continue
        try:
            pdfmetrics.registerFont(TTFont(name, path, subfontIndex=idx))
            _PDF_FONT = (name, path)
            return _PDF_FONT
        except Exception:                   # noqa: BLE001  字体坏或格式不认，换下一个
            continue
    raise RuntimeError("找不到可用的中文字体（msyh.ttc / simhei.ttf / simsun.ttc 都没有）")


def _pdf(path: Path, blocks: list, title: str) -> str:
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_LEFT
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import (Paragraph, SimpleDocTemplate, Spacer, Table,
                                   TableStyle)
    from xml.sax.saxutils import escape

    font, _ = _pdf_font()
    base = dict(fontName=font, wordWrap="CJK", alignment=TA_LEFT)
    body = ParagraphStyle("body", fontSize=10.5, leading=17, **base)
    h1 = ParagraphStyle("h1", fontSize=15, leading=22, spaceBefore=10,
                        spaceAfter=6, **base)
    h2 = ParagraphStyle("h2", fontSize=12.5, leading=19, spaceBefore=8,
                        spaceAfter=4, **base)
    h3 = ParagraphStyle("h3", fontSize=11, leading=17, spaceBefore=6,
                        spaceAfter=3, **base)
    ttl = ParagraphStyle("ttl", fontSize=19, leading=26, spaceAfter=10, **base)

    doc = SimpleDocTemplate(str(path), pagesize=A4,
                            leftMargin=20 * mm, rightMargin=20 * mm,
                            topMargin=18 * mm, bottomMargin=18 * mm,
                            title=title or path.stem)
    flow = []
    if title:
        flow.append(Paragraph(escape(title), ttl))
    for kind, val in blocks:
        if kind == "h1":
            flow.append(Paragraph(escape(val), h1))
        elif kind == "h2":
            flow.append(Paragraph(escape(val), h2))
        elif kind == "h3":
            flow.append(Paragraph(escape(val), h3))
        elif kind == "li":
            flow.append(Paragraph("• " + escape(val), body))
        elif kind == "ol":
            flow.append(Paragraph(escape(val), body))
        elif kind == "table":
            cols = max(len(r) for r in val)
            data = [[Paragraph(escape(r[j]) if j < len(r) else "", body)
                     for j in range(cols)] for r in val]
            width = (A4[0] - 40 * mm) / cols
            t = Table(data, colWidths=[width] * cols, repeatRows=1)
            t.setStyle(TableStyle([
                ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#bbb")),
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#f0f0f0")),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ]))
            flow.append(t)
            flow.append(Spacer(1, 6))
        else:
            flow.append(Paragraph(escape(val), body))
    if not flow:
        flow.append(Paragraph("（空文档）", body))
    doc.build(flow, onFirstPage=_pdf_head(title, font), onLaterPages=_pdf_head(title, font))
    return f"{doc.page} 页"


def _pdf_head(title: str, font: str):
    """页眉页脚：标题 + 页码。小东西，但交出去的 PDF 有没有页码差别很大。"""
    from reportlab.lib import colors
    from reportlab.lib.units import mm

    def draw(canvas, doc):
        canvas.saveState()
        canvas.setFont(font, 8)
        canvas.setFillColor(colors.HexColor("#888"))
        if title:
            canvas.drawString(20 * mm, 285 * mm, title[:40])
        canvas.drawRightString(190 * mm, 12 * mm, f"第 {doc.page} 页")
        canvas.restoreState()

    return draw


@tool(
    "doc_write",
    "把内容写成正经文件：按后缀自动选格式——`.docx`（Word）/ `.xlsx`（Excel）/ `.pdf`。"
    "content 用轻标记写：`# 一级标题`、`## 小标题`、`- 列表`、`1. 编号`、"
    "`| 甲 | 乙 |` 表格（第二行可写 `|---|---|`），空行或每行一段。"
    "xlsx 可以直接给 rows 二维数组，比用文字排版更准。"
    "中文、字体、页眉页码都处理好了；覆盖前自动备份，写完能在界面上点开。",
    {
        "type": "object",
        "properties": {
            "path": {"type": "string",
                     "description": "文件路径，后缀决定格式：.docx / .xlsx / .pdf"},
            "content": {"type": "string", "description": "正文（轻标记文本）"},
            "title": {"type": "string", "description": "文档标题（可选）：Word 的文档属性、PDF 的首行大标题"},
            "rows": {"type": "array", "items": {"type": "array", "items": {}},
                     "description": "只对 xlsx 有效：二维数组，第一行当表头"},
            "sheet": {"type": "string", "description": "只对 xlsx 有效：工作表名，默认 Sheet1"},
        },
        "required": ["path", "content"],
    },
    group="doc",
    mode="write",
)
def doc_write(path: str, content: str, title: str = "", rows=None,
              sheet: str = "") -> str:
    f = resolve(path)
    ext = f.suffix.lower()
    if ext not in (DOCX, XLSX, PDF):
        # 别的后缀就当普通文本落盘，别让模型以为自己白跑一趟
        f.parent.mkdir(parents=True, exist_ok=True)
        bak = _fs._backup(f)
        f.write_text(content or "", encoding="utf-8")
        tail = f"，原文已备份（批次 {Path(bak).relative_to(_fs.BACKUP_ROOT).parts[0]}）" if bak else ""
        return (f"{ext or '无后缀'} 不是文档格式，已按纯文本写到 {f}"
                f"（{len(content or '')} 字）{tail}。要 Word/Excel/PDF 请用 .docx/.xlsx/.pdf")

    blocks = _blocks(content)
    if not blocks and not rows and not title:
        return "内容是空的：至少给一段正文或一个标题，不然生成出来是个空文件"
    # 标题给了、正文第一行又写了一遍同名的一级标题：只留一个。
    # 真机上模型很爱这么写（它把「标题叫 X」同时写进了 title 和 content），
    # 于是文档顶上出现两遍「本轮新增」，看着像生成坏了。
    if title and blocks and blocks[0][0] == "h1" and blocks[0][1].strip() == title.strip():
        blocks = blocks[1:]

    f.parent.mkdir(parents=True, exist_ok=True)
    bak = _fs._backup(f)
    t0 = time.time()
    try:
        if ext == DOCX:
            detail = _docx(f, blocks, title)
        elif ext == XLSX:
            detail = _xlsx(f, blocks, title, rows, sheet)
        else:
            detail = _pdf(f, blocks, title)
    except ImportError as e:
        return f"本机缺依赖（{e.name}），{ext} 生成不了；可以先用 run_python 装：pip install {e.name}"
    except Exception as e:                  # noqa: BLE001  生成库的报错要原样让人看见
        return f"生成 {ext} 失败：{type(e).__name__}: {e}"

    if not f.is_file() or f.stat().st_size == 0:
        return f"生成后文件不在或为空：{f}（这是工具自己的问题，别对用户说成功）"
    took = time.time() - t0
    msg = (f"已生成 {f}（{size_text(f.stat().st_size)}，{detail}，{took:.1f}s）")
    if bak:
        msg += f"，原文件已备份（批次 {Path(bak).relative_to(_fs.BACKUP_ROOT).parts[0]}）"
    return msg
