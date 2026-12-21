"""非纯文本文件的读法：PDF / Word / Excel / 图片 / 压缩包 / 快捷方式。

`read_file` 只做路由，真正的解析在这儿。依赖都是纯 Python 小包，装在项目 venv：
`pypdf` / `python-docx` / `openpyxl`（Pillow 本来就有）。

两条原则：
1. **读不了就不硬读**。把二进制当文本塞给模型，它会当成文件内容去理解，
   比直接报错糟得多。每种读不了的格式都要说清「为什么」和「可以怎么办」。
2. **切片在解析之后做**。PDF 得先抽出全文才谈得上 offset；
   但抽全文要有上限，不能因为一个 500 页的手册把上下文撑爆。
"""
from pathlib import Path

import time

from . import attach, ocr, shortcut

MAX_FILE_MB = 80                       # 超过这个大小直接拒绝，读进来也是灾难
MAX_TEXT = 200_000                     # 解析出的全文上限（字符）
OCR_PAGES = 20                         # 一次最多 OCR 多少页（约 0.45 秒/页）

TEXT_EXT = {
    ".txt", ".md", ".markdown", ".rst", ".log", ".csv", ".tsv", ".json", ".jsonl",
    ".yaml", ".yml", ".toml", ".ini", ".cfg", ".conf", ".env", ".properties",
    ".py", ".pyi", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".vue", ".svelte",
    ".html", ".htm", ".xhtml", ".css", ".scss", ".less", ".xml", ".svg",
    ".c", ".h", ".cpp", ".hpp", ".cc", ".cs", ".java", ".kt", ".go", ".rs",
    ".rb", ".php", ".pl", ".lua", ".swift", ".m", ".mm", ".sql", ".sh", ".bash",
    ".zsh", ".ps1", ".psm1", ".bat", ".cmd", ".gitignore", ".editorconfig",
    ".srt", ".ass", ".vtt", ".tex", ".bib", ".diff", ".patch",
}
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}
ARCHIVE_EXT = {".zip", ".jar", ".whl", ".gz", ".tgz", ".bz2", ".xz", ".tar", ".7z", ".rar"}


def size_text(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f}{unit}" if unit == "B" else f"{n:.1f}{unit}"
        n /= 1024.0
    return f"{n:.1f}GB"


def _slice(text: str, max_chars: int, offset: int) -> str:
    chunk = text[offset: offset + max_chars]
    rest = len(text) - offset - max_chars
    if rest > 0:
        chunk += f"\n...（还剩 {rest} 字符，用 offset={offset + max_chars} 续读）"
    return chunk


def looks_binary(f: Path) -> bool:
    """看前 8KB 里有没有 NUL——有就是二进制，按文本读必然是乱码。"""
    try:
        head = f.open("rb").read(8192)
    except OSError:
        return False
    return b"\x00" in head


# ---------------------------------------------------------------- 各种格式

def read_pdf(f: Path, max_chars: int, offset: int, pages: str = "") -> str:
    """PDF 按页读。有文字层直接抽；没文字层的页当扫描页交给 OCR。

    OCR 是慢活（约 0.45 秒/页），所以有预算上限：整本扫描件一次认前 20 页，
    混排文档只补认那几张扫描页（最多 6 页）。要后面的页用 pages 参数接着读。
    """
    from pypdf import PdfReader

    from . import ocr

    r = PdfReader(str(f))
    total = len(r.pages)
    want = ocr.parse_pages(pages, total) if (pages or "").strip() else list(range(total))
    if not want:
        return f"这份 PDF 有 {total} 页，但页范围「{pages}」一页都没落到。"

    texts: dict[int, str] = {}
    for i in want:
        try:
            texts[i] = (r.pages[i].extract_text() or "").strip()
        except Exception:                       # noqa: BLE001
            texts[i] = ""

    # 哪些页要 OCR？
    # 光看「这一页文字少」会误伤——有些正常 PDF 一页只有一行字（封面、收据）。
    # 所以先看整本：平均每页不到 30 字，才认定是扫描件，这时连"只有一行水印"的页也认；
    # 否则只补认真正空白的页（文字层一个字都没有的那种）。
    lens = [len(texts[i]) for i in want]
    avg = (sum(lens) / len(lens)) if lens else 0
    scanned = avg < 30
    if scanned:
        blank = [i for i in want if len(texts[i]) < 40]
    else:
        blank = [i for i in want if not texts[i].strip()]
    ocr_done: set[int] = set()
    note = ""

    ocr_err = ocr.available()                  # 能用返回 ""，不能用返回原因
    if blank and not ocr_err:
        budget = OCR_PAGES if scanned else min(6, OCR_PAGES)
        todo = blank[:budget]
        t0 = time.time()
        got = ocr.ocr_pdf_pages(f, todo)
        ocr_done.update(got)
        texts.update(got)
        left = len(blank) - len(todo)
        note = (f"{'扫描件' if scanned else '有扫描页'} · OCR 认了 {len(got)} 页"
                f"（{time.time() - t0:.0f} 秒）")
        if left > 0:
            last = todo[-1] + 2 if todo else 1
            note += f" · 还剩 {left} 页没认，要读就 pages=\"{last}-{min(last + OCR_PAGES - 1, total)}\""
    elif blank:
        note = f"有 {len(blank)} 页没有文字层，本机 OCR 不可用：{ocr_err}"

    parts, used = [], 0
    for i in want:
        t = texts.get(i, "")
        if not t.strip():
            continue
        mark = "（OCR 识别，可能有个别错字）" if i in ocr_done else ""
        parts.append(f"--- 第 {i + 1} 页{mark} ---\n{t}")
        used += len(t)
        if used > MAX_TEXT:
            parts.append(f"...（读到第 {i + 1} 页就到上限了，共 {total} 页）")
            break
    body = "\n\n".join(parts)
    head = f"[PDF {total} 页 · {size_text(f.stat().st_size)}" + (f" · {note}" if note else "") + "]\n"
    if not body.strip():
        if blank:
            return head + ("这些页既没有文字层，OCR 也没认出东西——多半是纯图片页"
                           "（照片、插图），可以换 pages 指定别的页，或用 read_file 看别的格式。")
        return head + "这些页里没有文字。"
    return head + _slice(body, max_chars, offset)


def read_docx(f: Path, max_chars: int, offset: int) -> str:
    import docx
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    d = docx.Document(str(f))
    lines, ti = [], 0
    # 按正文里的真实顺序走。老写法「段落全读完再补表格」会把夹在中间的表格挪到文末，
    # 读的人（模型）就分不清这张表说的是哪一段——而「改文档」恰恰最需要知道这个。
    for child in d.element.body.iterchildren():
        tag = child.tag.rsplit("}", 1)[-1]
        if tag == "p":
            p = Paragraph(child, d)
            t = p.text.strip()
            if not t:
                continue
            style = (p.style.name or "").lower()
            if style.startswith("heading"):
                lvl = "".join(ch for ch in style if ch.isdigit()) or "1"
                lines.append("#" * min(int(lvl), 4) + " " + t)
            elif "list bullet" in style:
                lines.append("- " + t)      # 记上记号，doc_write 那头认得回来
            elif "list number" in style:
                lines.append("1. " + t)
            else:
                lines.append(t)
        elif tag == "tbl":
            ti += 1
            table = Table(child, d)
            lines.append(f"[表 {ti}]")
            for row in table.rows:
                cells = [c.text.strip().replace("\n", " ") for c in row.cells]
                if any(cells):
                    lines.append(" | ".join(cells))
    body = "\n".join(lines)
    if not body.strip():
        return "这个 Word 里没有文字（可能只有图片）。"
    head = f"[Word · {size_text(f.stat().st_size)}]\n"
    return head + _slice(body, max_chars, offset)


def read_xlsx(f: Path, max_chars: int, offset: int, max_rows: int = 200) -> str:
    import openpyxl
    wb = openpyxl.load_workbook(str(f), read_only=True, data_only=True)
    try:
        parts = []
        for ws in wb.worksheets:
            rows, truncated = [], False
            for i, row in enumerate(ws.iter_rows(values_only=True), 1):
                if i > max_rows:
                    truncated = True
                    break
                cells = ["" if v is None else str(v).replace("\n", " ") for v in row]
                if any(c.strip() for c in cells):
                    rows.append(" | ".join(cells))
            parts.append(f"[表 {ws.title}] {ws.max_row or '?'} 行 × {ws.max_column or '?'} 列")
            parts.extend(rows or ["(空表)"])
            if truncated:
                parts.append(f"...（只列了前 {max_rows} 行）")
            parts.append("")
        body = "\n".join(parts).strip()
        return f"[Excel {len(wb.worksheets)} 个工作表]\n" + _slice(body, max_chars, offset)
    finally:
        wb.close()


def read_image(f: Path) -> str:
    """图片不是「读文字」，是「让它看」。走附件仓库，模型真能看到这张图。

    顺手再做一遍 OCR：多模态模型能直接看图，纯文本模型（DeepSeek Chat 之类）
    只能靠这段文字。两条路都留着，谁有本事谁用。
    """
    try:
        size = f.stat().st_size
        if size > 12 * 1024 * 1024:
            return f"这张图 {size_text(size)} 太大了，先缩一下再看（可以用 run_python 缩）。"
        att = attach.save_file(str(f))
    except Exception as e:                      # noqa: BLE001
        return f"这张图读进来失败了：{type(e).__name__}: {e}"
    wh = ""
    try:
        from PIL import Image
        with Image.open(f) as im:
            wh = f" {im.width}×{im.height}"
    except Exception:                           # noqa: BLE001
        pass

    seen = ""
    try:
        text = ocr.ocr_image(f)
    except Exception as e:                      # noqa: BLE001
        text = ""
        seen = f"（OCR 没跑成：{type(e).__name__}）\n"
    if text.strip():
        body = text.strip()
        if len(body) > 2000:
            body = body[:2000] + f"\n...（图里一共认出 {len(text)} 字，只贴了前 2000）"
        seen = f"图里认出的文字（OCR，可能有个别错字）：\n{body}\n"
    elif not seen:
        seen = "（图里没认出文字，纯画面）\n"

    return (f"[图片{wh} · {size_text(size)}] 已经附在你这边了，能看图就直接看图回答。\n"
            f"{seen}[[attach:att://{att}]]")


def read_archive(f: Path) -> str:
    ext = f.suffix.lower()
    if ext in (".7z", ".rar"):
        return (f"这是 {ext} 压缩包，标准库解不了。要看内容可以用 run_python 装 py7zr / rarfile，"
                "或者先在资源管理器里解开再读。")
    import tarfile
    import zipfile
    names: list = []
    try:
        if ext in (".tar", ".tgz", ".gz", ".bz2", ".xz"):
            with tarfile.open(str(f)) as t:
                names = [m.name for m in t.getmembers()][:200]
        else:
            with zipfile.ZipFile(str(f)) as z:
                names = [i.filename for i in z.infolist()][:200]
    except Exception as e:                      # noqa: BLE001
        return f"打不开这个压缩包：{type(e).__name__}: {e}"
    body = "\n".join(names) or "(空)"
    more = f"\n...（只列了前 200 项）" if len(names) >= 200 else ""
    return f"[压缩包 {size_text(f.stat().st_size)}，共 {len(names)} 项]\n{body}{more}"


def read_shortcut(f: Path) -> str:
    return shortcut.describe(f)


# ---------------------------------------------------------------- 路由

def dispatch(f: Path, max_chars: int, offset: int, pages: str = "") -> str | None:
    """能解析就返回结果，纯文本/不认识的返回 None 让调用方按文本读。

    pages 只对 PDF 有意义（"1-5,8"），别的格式忽略。
    """
    try:
        size = f.stat().st_size
    except OSError as e:
        return f"读不了这个文件：{e}"
    if size > MAX_FILE_MB * 1024 * 1024:
        return (f"这个文件 {size_text(size)}，超过 {MAX_FILE_MB}MB 的读入上限。"
                "要处理它，用 run_python 分块读，别整份塞进上下文。")

    ext = f.suffix.lower()
    if ext in (".lnk", ".url"):
        return read_shortcut(f)
    if ext in IMAGE_EXT:
        return read_image(f)
    if ext == ".pdf":
        return read_pdf(f, max_chars, offset, pages)
    if ext == ".docx":
        return read_docx(f, max_chars, offset)
    if ext == ".doc":
        return ("这是老版 Word（.doc，97-2003 二进制），python-docx 读不了。"
                "两条路：在 Word 里另存为 .docx，或用 run_python 装 olefile 折腾。")
    if ext in (".xlsx", ".xlsm"):
        return read_xlsx(f, max_chars, offset)
    if ext == ".xls":
        return ("这是老版 Excel（.xls），openpyxl 读不了。"
                "在 Excel 里另存为 .xlsx 最省事，或用 run_python 装 xlrd。")
    if ext in ARCHIVE_EXT:
        return read_archive(f)
    if ext in TEXT_EXT:
        return None

    # 后缀不认识：看内容。有 NUL 就别硬读
    if looks_binary(f):
        return (f"这是二进制文件（{ext or '无后缀'} · {size_text(size)}），按文本读只有乱码。\n"
                "想处理它：图片走 read_file 直接看；文档/表格换成 read_file 认的后缀；"
                "其它格式可以用 run_python 装对应库来解析。")
    return None
