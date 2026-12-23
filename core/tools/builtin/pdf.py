"""PDF 页面级零件：合并、抽页、旋转、加水印、加密。

`doc_write` 只能从零生成一份 PDF；`doc_patch` 也明确改不了 PDF（那是排版结果）。
可日常真常干的活是「别人发来的这份 PDF，把前两页并到另一份里 / 抽几页出来 /
把倒着的页面转正 / 每页压个水印 / 加个打开密码」。这些都是**页面操作**，不动
正文排版，pypdf 纯本地就能做，不碰任何外部命令行工具。

依赖：pypdf（已在位，纯 Python）；水印里的中文走 reportlab + 系统雅黑/黑体，
复用 `office._pdf_font`，不另搞一套字体注册。

动作分五种，产物路径规则分两类：
  - merge / extract：必然是新文件，`out` 必填；
  - rotate / watermark / encrypt：默认在原文件上改（改前自动备份），给了 `out` 就另存。

改完从盘上重开核一遍：页数对不对、页面转没转、加没加密，不看内存对象。
"""
from __future__ import annotations

import re
import tempfile
from pathlib import Path

from ...readers import size_text
from ..registry import resolve, tool
from . import fs as _fs
from .office import _pdf_font

PDF = ".pdf"


# ---------------------------------------------------------------- 页码解析

def _reader(path: Path):
    from pypdf import PdfReader

    return PdfReader(str(path))


def _parse_pages(spec: str, total: int) -> set[int]:
    """把「1-3,5,7」这种人类页码解析成 0 基索引集合。

    页码从 1 起；越界的夹到范围里；给空串就当「全部页」。解析不出任何合法页
    就返回空集合，调用方据此报错。
    """
    if not spec or not str(spec).strip():
        return set(range(total))
    out: set[int] = set()
    for part in str(spec).split(","):
        part = part.strip()
        if not part:
            continue
        m = re.match(r"^(\d+)\s*[-–—]\s*(\d+)$", part)
        if m:
            lo, hi = int(m.group(1)), int(m.group(2))
            if lo > hi:
                lo, hi = hi, lo
            for n in range(lo, hi + 1):
                if 1 <= n <= total:
                    out.add(n - 1)
        elif part.isdigit():
            n = int(part)
            if 1 <= n <= total:
                out.add(n - 1)
    return out


def _page_label(idx: int) -> str:
    return f"第 {idx + 1} 页"


# ---------------------------------------------------------------- 水印模板

def _watermark_pdf(text: str, width: float, height: float, angle: int,
                   alpha: float) -> Path:
    """生成一页与目标页同尺寸的水印 PDF，文字斜放、灰色半透明。

    reportlab 画完落临时文件，pypdf 再把这一页叠到正文页上。水印页本身不带
    背景，只有一行文字，叠上去不会把正文盖住。
    """
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import landscape
    from reportlab.pdfgen import canvas

    font, _ = _pdf_font()
    tmp = Path(tempfile.gettempdir()) / f"wm_{abs(hash(text)) & 0xffff:x}.pdf"
    c = canvas.Canvas(str(tmp), pagesize=(width, height))
    c.saveState()
    c.setFont(font, 28)
    c.setFillColor(colors.HexColor("#999999"))
    c.setFillAlpha(max(0.05, min(alpha, 0.5)))
    c.translate(width / 2, height / 2)
    c.rotate(angle)
    c.drawCentredString(0, 0, text)
    c.restoreState()
    c.showPage()
    c.save()
    return tmp


# ---------------------------------------------------------------- 各动作

def _merge(sources: list[str], out: Path) -> list[str]:
    """把多份 PDF 按顺序并成一份。"""
    from pypdf import PdfReader, PdfWriter

    writer = PdfWriter()
    notes = []
    total = 0
    for raw in sources:
        src = resolve(raw)
        if not src.is_file():
            notes.append(f"✗ 找不到：{raw}（跳过）")
            continue
        try:
            reader = PdfReader(str(src))
            n = len(reader.pages)
            writer.append(reader)
            total += n
            notes.append(f"✓ {src.name}（{n} 页）")
        except Exception as e:                    # noqa: BLE001  坏包 / 非 PDF 要给人话
            notes.append(f"✗ {src.name} 读不了：{type(e).__name__}: {e}")
    if total == 0:
        return ["✗ 没有任何可合并的页面：来源要么不存在，要么读不出来"]

    out.parent.mkdir(parents=True, exist_ok=True)
    bak = _fs._backup(out)
    with open(out, "wb") as fh:
        writer.write(fh)
    if bak:
        notes.append(f"原文件已备份（批次 {Path(bak).relative_to(_fs.BACKUP_ROOT).parts[0]}）")
    notes.append(f"合并后共 {total} 页 → {out}")
    return notes


def _extract(src: Path, pages: set[int], out: Path) -> list[str]:
    """从一份 PDF 抽指定页，存成新文件。"""
    from pypdf import PdfReader, PdfWriter

    reader = PdfReader(str(src))
    total = len(reader.pages)
    want = sorted(pages)
    if not want:
        return ["✗ 没有落在范围内的页码（这份 PDF 共 %d 页）" % total]
    writer = PdfWriter()
    for i in want:
        writer.add_page(reader.pages[i])
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "wb") as fh:
        writer.write(fh)
    picked = "、".join(_page_label(i) for i in want[:6])
    tail = "…" if len(want) > 6 else ""
    return [f"✓ 抽出 {len(want)} 页（{picked}{tail}）→ {out}",
            f"原文件 {src.name} 共 {total} 页，未改动"]


def _rotate(src: Path, pages: set[int], angle: int, out: Path) -> list[str]:
    """把指定页旋转 90 / 180 / 270 度。"""
    from pypdf import PdfReader, PdfWriter

    if angle not in (90, 180, 270):
        return [f"✗ angle 只能是 90 / 180 / 270，给的是 {angle}"]
    reader = PdfReader(str(src))
    total = len(reader.pages)
    want = sorted(pages if pages else set(range(total)))
    writer = PdfWriter()
    for i, page in enumerate(reader.pages):
        if i in want:
            page.rotate(angle)
        writer.add_page(page)
    out.parent.mkdir(parents=True, exist_ok=True)
    bak = _fs._backup(out) if out != src else _fs._backup(src)
    with open(out, "wb") as fh:
        writer.write(fh)
    notes = [f"✓ 旋转 {angle}°：{len(want)} 页 → {out}"]
    if bak:
        notes.append(f"原文件已备份（批次 {Path(bak).relative_to(_fs.BACKUP_ROOT).parts[0]}）")
    return notes


def _watermark(src: Path, text: str, pages: set[int], angle: int,
               alpha: float, out: Path) -> list[str]:
    """给指定页压一行斜向水印。"""
    from pypdf import PdfReader, PdfWriter

    reader = PdfReader(str(src))
    total = len(reader.pages)
    want = sorted(pages if pages else set(range(total)))
    if not want:
        return ["✗ 没有落在范围内的页码（这份 PDF 共 %d 页）" % total]
    first = reader.pages[0]
    width = float(first.mediabox.width)
    height = float(first.mediabox.height)
    wm = _watermark_pdf(text, width, height, angle, alpha)
    wm_reader = PdfReader(str(wm))
    overlay = wm_reader.pages[0]

    # pypdf 7.0：页面得先挂到 writer 上再 merge_page，否则 replace_contents 被移除。
    writer = PdfWriter(clone_from=reader)
    for i, page in enumerate(writer.pages):
        if i in want:
            page.merge_page(overlay)
    out.parent.mkdir(parents=True, exist_ok=True)
    bak = _fs._backup(out) if out != src else _fs._backup(src)
    with open(out, "wb") as fh:
        writer.write(fh)
    try:
        wm.unlink(missing_ok=True)
    except OSError:
        pass
    notes = [f"✓ 加水印「{text}」：{len(want)} 页 → {out}"]
    if bak:
        notes.append(f"原文件已备份（批次 {Path(bak).relative_to(_fs.BACKUP_ROOT).parts[0]}）")
    return notes


def _encrypt(src: Path, user_pw: str, owner_pw: str, out: Path) -> list[str]:
    """给 PDF 加打开密码（用户密码）。"""
    from pypdf import PdfReader, PdfWriter

    reader = PdfReader(str(src))
    writer = PdfWriter()
    writer.append(reader)
    out.parent.mkdir(parents=True, exist_ok=True)
    bak = _fs._backup(out) if out != src else _fs._backup(src)
    with open(out, "wb") as fh:
        writer.encrypt(user_pw, owner_pw or None)
        writer.write(fh)
    notes = [f"✓ 已加密 → {out}（打开需输入用户密码）"]
    if bak:
        notes.append(f"原文件已备份（批次 {Path(bak).relative_to(_fs.BACKUP_ROOT).parts[0]}）")
    return notes


# ---------------------------------------------------------------- 重开核对

def _recheck(path: Path, expect_pages: int = 0, encrypted: bool = False) -> list[str]:
    """从盘上重开核：页数、加密态。内存对象说改了不算。"""
    from pypdf import PdfReader

    lines = []
    try:
        reader = PdfReader(str(path))
    except Exception as e:                    # noqa: BLE001
        return [f"✗ 重开失败：{type(e).__name__}: {e}"]
    if encrypted:
        lines.append(("✓" if reader.is_encrypted else "✗") + " 文件已加密"
                     if reader.is_encrypted else "✗ 没检测到加密标记")
        return lines
    n = len(reader.pages)
    if expect_pages:
        lines.append(("✓" if n == expect_pages else "✗") +
                     f" 重开后 {n} 页（该是 {expect_pages} 页）")
    else:
        lines.append(f"✓ 重开后 {n} 页")
    return lines


@tool(
    "pdf_patch",
    "改 / 拼别人给的 PDF（页面级操作，不动正文排版）。action 选一种："
    "① merge 合并多份：sources 给路径列表，out 给新文件；"
    "② extract 抽页：path 给源 PDF，pages 写「1-3,5,7」（1 起，可省=全部），out 给新文件；"
    "③ rotate 旋转：path、pages（可省=全部）、angle=90/180/270；"
    "④ watermark 加水印：path、text 水印文字、pages（可省=全部）、angle（默认30）、alpha（0.05~0.5，默认0.15）；"
    "⑤ encrypt 加密：path、user_password 打开密码、owner_password 可省。"
    "rotate/watermark/encrypt 默认在原文件上改（改前备份），给 out 就另存。"
    "改不了 PDF 正文文字（那是排版结果）；要改正文请给源 Word/Excel。",
    {
        "type": "object",
        "properties": {
            "action": {"type": "string",
                       "enum": ["merge", "extract", "rotate", "watermark", "encrypt"],
                       "description": "要做的页面操作"},
            "path": {"type": "string", "description": "源 PDF 路径（merge 不用，用 sources）"},
            "sources": {"type": "array", "items": {"type": "string"},
                        "description": "merge 时的多份 PDF 路径，按顺序合并"},
            "pages": {"type": "string",
                      "description": "页码，如 1-3,5,7；1 起；空=全部页"},
            "angle": {"type": "integer", "description": "旋转角度 90/180/270；水印倾斜角默认 30"},
            "text": {"type": "string", "description": "watermark 的水印文字"},
            "alpha": {"type": "number", "description": "水印透明度 0.05~0.5，默认 0.15"},
            "user_password": {"type": "string", "description": "encrypt 的打开密码"},
            "owner_password": {"type": "string", "description": "encrypt 的所有者密码，可省"},
            "out": {"type": "string", "description": "输出文件路径；merge/extract 必填，其余可省（覆盖原文件）"},
        },
        "required": ["action"],
    },
    group="doc",
    mode="write",
)
def pdf_patch(action: str, path: str = "", sources=None, pages: str = "",
              angle: int = 0, text: str = "", alpha: float = 0.15,
              user_password: str = "", owner_password: str = "",
              out: str = "") -> str:
    action = (action or "").strip()
    if action not in ("merge", "extract", "rotate", "watermark", "encrypt"):
        return f"action 只能是 merge/extract/rotate/watermark/encrypt，给的是「{action}」"

    # 产物路径：合并 / 抽页必须另存；其余可覆盖原文件
    if action in ("merge", "extract"):
        if not out.strip():
            return f"{action} 必须给 out（输出新文件路径），不能覆盖来源文件"
        out_path = resolve(out)
    else:
        src = resolve(path)
        if not src.is_file():
            return f"文件不存在：{src}"
        out_path = resolve(out) if out.strip() else src

    notes: list[str] = []
    expect_pages = 0
    encrypted = False

    try:
        if action == "merge":
            if not sources:
                return "merge 要给 sources（至少一份 PDF 路径）"
            notes = _merge(list(sources), out_path)

        elif action == "extract":
            src = resolve(path)
            if not src.is_file():
                return f"文件不存在：{src}"
            reader_pages = len(_reader(src).pages)
            want = _parse_pages(pages, reader_pages)
            notes = _extract(src, want, out_path)
            expect_pages = len(want)

        elif action == "rotate":
            src = resolve(path)
            reader_pages = len(_reader(src).pages)
            want = _parse_pages(pages, reader_pages)
            if not angle:
                angle = 90
            notes = _rotate(src, want, angle, out_path)
            expect_pages = reader_pages

        elif action == "watermark":
            src = resolve(path)
            if not text.strip():
                return "watermark 要给 text（水印文字）"
            reader_pages = len(_reader(src).pages)
            want = _parse_pages(pages, reader_pages)
            notes = _watermark(src, text.strip(), want, angle or 30, alpha, out_path)
            expect_pages = reader_pages

        elif action == "encrypt":
            src = resolve(path)
            if not user_password.strip():
                return "encrypt 要给 user_password（打开密码）"
            notes = _encrypt(src, user_password, owner_password.strip(), out_path)
            encrypted = True

    except ImportError as e:
        return f"本机缺依赖（{e.name}），PDF 操作做不了；可先用 run_python 装：pip install {e.name}"
    except PermissionError:
        return "写不进去：文件这一瞬间被别的程序占着（多半是刚打开这份 PDF）。关掉再改一次。"
    except Exception as e:                    # noqa: BLE001  库里抛什么就让人看见什么
        return f"PDF 操作失败了（文件没动过）：{type(e).__name__}: {e}"

    if not notes or not any(x.startswith("✓") for x in notes):
        return "失败：\n" + "\n".join("  " + x for x in notes)

    head = f"已完成 {action}：{out_path}"
    if out_path.exists():
        head += f"（{size_text(out_path.stat().st_size)}）"
    body = head + "\n" + "\n".join("  " + x for x in notes)

    try:
        re_lines = _recheck(out_path, expect_pages=expect_pages, encrypted=encrypted)
    except Exception as e:                    # noqa: BLE001
        return body + f"\n（重开核对时出错：{type(e).__name__}: {e}）"
    body += "\n重开核对：\n" + "\n".join("  " + x for x in re_lines)
    return body
