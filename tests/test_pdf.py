"""pdf_patch：合并 / 抽页 / 旋转 / 水印 / 加密，含页码解析与错误分支。

真造假 PDF 来跑：多份合并、按范围抽页、定向旋转、定向压水印、加打开密码，
一条不落；最后过一遍产物台账自检。
"""
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import config, tools, verify  # noqa: E402
from core.tools import registry  # noqa: E402
from core.tools.builtin import fs, pdf  # noqa: E402

checks = []


def check(name, ok, detail=""):
    checks.append(ok)
    print(("  OK  " if ok else "  FAIL") + f" {name}" + (f" — {detail}" if detail else ""))


def call(name, args):
    try:
        return registry.call(name, args)
    except Exception as e:                    # noqa: BLE001
        return f"{type(e).__name__}: {e}"


def make_pdf(path: Path, pages: int, label: str = "X") -> None:
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas

    c = canvas.Canvas(str(path), pagesize=A4)
    for i in range(pages):
        c.setFont("Helvetica", 16)
        c.drawString(60, 760, f"{label} p{i + 1}")
        c.showPage()
    c.save()


def main():
    work = ROOT / "data" / "pdf-test"
    bak = ROOT / "data" / "pdf-test-bak"
    shutil.rmtree(work, ignore_errors=True)
    shutil.rmtree(bak, ignore_errors=True)
    work.mkdir(parents=True)
    fs.BACKUP_ROOT = bak

    cfg = config.load()
    cfg["work_dir"] = str(work)
    cfg["access"] = "full"
    tools.configure(cfg)
    tools.load_all()

    make_pdf(work / "a.pdf", 2, "A")
    make_pdf(work / "b.pdf", 3, "B")

    # ---- 1. 合并 ----
    print("1. 合并")
    r = call("pdf_patch", {"action": "merge", "sources": ["a.pdf", "b.pdf"], "out": "m.pdf"})
    print("  ", r)
    m = work / "m.pdf"
    check("合并产物在", m.is_file(), r)
    from pypdf import PdfReader
    check("合并后 5 页", len(PdfReader(str(m)).pages) == 5, r)
    check("回执列了两份", "a.pdf" in r and "b.pdf" in r, r)

    # ---- 2. 抽页 ----
    print("2. 抽页")
    r2 = call("pdf_patch", {"action": "extract", "path": "b.pdf", "pages": "1,3", "out": "e.pdf"})
    print("  ", r2)
    e = work / "e.pdf"
    check("抽页产物在", e.is_file(), r2)
    check("抽出 2 页", len(PdfReader(str(e)).pages) == 2, r2)
    check("原文件没动", len(PdfReader(str(work / "b.pdf")).pages) == 3, r2)

    # ---- 3. 旋转 ----
    print("3. 旋转")
    r3 = call("pdf_patch", {"action": "rotate", "path": "a.pdf", "pages": "1", "angle": 90})
    print("  ", r3)
    ra = PdfReader(str(work / "a.pdf"))
    check("第 1 页转 90°", ra.pages[0].rotation == 90, r3)
    check("第 2 页没动", ra.pages[1].rotation == 0, r3)
    check("备份了", "备份" in r3, r3)

    # ---- 4. 水印 ----
    print("4. 水印")
    r4 = call("pdf_patch", {"action": "watermark", "path": "b.pdf", "text": "内部资料", "pages": "1,3"})
    print("  ", r4)
    rb = PdfReader(str(work / "b.pdf"))
    wm = ["内部资料" in (p.extract_text() or "") for p in rb.pages]
    check("1、3 页有水印", wm[0] and wm[2], wm)
    check("2 页没水印", not wm[1], wm)
    check("页数没变", len(rb.pages) == 3, r4)

    # ---- 5. 加密 ----
    print("5. 加密")
    make_pdf(work / "c.pdf", 2, "C")
    r5 = call("pdf_patch", {"action": "encrypt", "path": "c.pdf", "user_password": "1234"})
    print("  ", r5)
    rc = PdfReader(str(work / "c.pdf"))
    check("文件已加密", rc.is_encrypted, r5)

    # ---- 6. 页码解析暗门 ----
    print("6. 页码解析")
    check("空=全部", pdf._parse_pages("", 3) == {0, 1, 2})
    check("范围 1-3", pdf._parse_pages("1-3", 3) == {0, 1, 2})
    check("单页混排", pdf._parse_pages("2,4", 5) == {1, 3})
    check("越界被夹掉", pdf._parse_pages("1,9", 3) == {0})
    check("倒序范围转正", pdf._parse_pages("3-1", 3) == {0, 1, 2})

    # ---- 7. 错误分支 ----
    print("7. 错误分支")
    check("merge 缺 out", "必须给 out" in call("pdf_patch", {"action": "merge", "sources": ["a.pdf"]}))
    check("watermark 缺文字", "水印文字" in call("pdf_patch", {"action": "watermark", "path": "b.pdf"}))
    check("encrypt 缺密码", "密码" in call("pdf_patch", {"action": "encrypt", "path": "b.pdf"}))
    check("源文件不存在", "不存在" in call("pdf_patch", {"action": "rotate", "path": "没这个.pdf"}))
    check("坏 action", "取值须是" in call("pdf_patch", {"action": "劈开"}))

    # ---- 8. 产物台账 ----
    print("8. 台账")
    ledger = []
    verify.note(ledger, "pdf_patch", {"action": "merge", "sources": ["a.pdf", "b.pdf"], "out": "m.pdf"})
    v = verify.check(ledger, str(work), answer="合并好了")
    check("合并产物记进账", any("m.pdf" in x for x in v["lines"]), v["lines"])

    ok = all(checks)
    print(f"\npdf 测试 {sum(checks)}/{len(checks)}:", "通过" if ok else "失败")
    shutil.rmtree(work, ignore_errors=True)
    shutil.rmtree(bak, ignore_errors=True)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
