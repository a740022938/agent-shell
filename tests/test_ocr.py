"""OCR 与扫描件读取的回归测试。

自造样本，不依赖桌面文件：用系统字体画一张「扫描页」，再把它塞进空白 PDF，
就得到一个和真扫描件结构一样的样本（整页图、没有文字层）。

跑法：venv\\Scripts\\python.exe tests\\test_ocr.py
"""
from __future__ import annotations

import re
import sys
from pathlib import Path
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core import attach                                 # noqa: E402
from core import ocr                                     # noqa: E402
from core.readers import dispatch                        # noqa: E402

# 截图 / 存图的测试要改道：不改的话每跑一次就往 data\attachments 落几张哈希命名的孤儿。
attach.DIR = tempfile.mkdtemp(prefix="attach-test-")   # 别往用户附件库里存图

FONT = r"C:\Windows\Fonts\msyh.ttc"
SAMPLE_TEXT = ["啤酒花采收记录", "采收日期：九月十二日", "产量：四十五公斤"]


def _clean(t: str) -> str:
    """OCR 出来的文字常夹空格/错字，比对时只看关键汉字是否都在。"""
    return re.sub(r"\s+", "", t)


def make_text_image(path: Path, lines=None, size=(900, 320), dark=False, bg_box=True):
    """造一张「像扫描页」的图。"""
    from PIL import Image, ImageDraw, ImageFont

    lines = lines or SAMPLE_TEXT
    bg = (28, 30, 34) if dark else (255, 255, 255)
    fg = (235, 235, 235) if dark else (20, 20, 20)
    im = Image.new("RGB", size, bg)
    d = ImageDraw.Draw(im)
    if bg_box:
        d.rectangle([8, 8, size[0] - 8, size[1] - 8], outline=fg, width=2)
    font = ImageFont.truetype(FONT, 34)
    y = 40
    for ln in lines:
        d.text((44, y), ln, font=font, fill=fg)
        y += 76
    im.save(path)
    return path


def make_scanned_pdf(path: Path, png: Path):
    """整页图 + 没有文字层 = 扫描件的结构。"""
    import pymupdf

    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)          # A4
    page.insert_image(pymupdf.Rect(40, 40, 555, 400), filename=str(png))
    doc.save(str(path))
    doc.close()
    return path


def make_text_pdf(path: Path):
    """有文字层的 PDF，用来确认「不是扫描件就别乱 OCR」。"""
    import pymupdf

    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 100), "This page has a real text layer.", fontsize=14)
    doc.save(str(path))
    doc.close()
    return path


def main() -> int:
    passed = failed = 0
    tmpdir = Path(tempfile.mkdtemp(prefix="ocr-test-"))

    def check(name, cond, detail=""):
        nonlocal passed, failed
        if cond:
            passed += 1
            print(f"  ok   {name}")
        else:
            failed += 1
            print(f"  FAIL {name}  {detail}")

    print("== 1. 文本整理（去汉字间空格）==")
    check("汉字间空格去掉", ocr.tidy(["啤 酒 酿 造"]) == "啤酒酿造", ocr.tidy(["啤 酒 酿 造"]))
    check("中英之间留空格", ocr.tidy(["Qwen 4 35B"]) == "Qwen 4 35B", ocr.tidy(["Qwen 4 35B"]))
    check("标点前空格去掉", ocr.tidy(["结束 ，"]) == "结束，", ocr.tidy(["结束 ，"]))
    check("空行丢掉", ocr.tidy(["", "  ", "字"]) == "字", ocr.tidy(["", "  ", "字"]))

    print("== 2. 页范围解析 ==")
    check("1-5,8", ocr.parse_pages("1-5,8", 284)[:6] == [0, 1, 2, 3, 4, 7])
    check("单页", ocr.parse_pages("3", 10) == [2])
    check("开区间 20-", ocr.parse_pages("20-", 25) == list(range(19, 25)))
    check("乱写返回空", ocr.parse_pages("abc", 10) == [])
    check("去重且排序", ocr.parse_pages("3,1,1", 10) == [0, 2])
    check("超出页数被裁掉", ocr.parse_pages("9-99", 10) == [8, 9])

    print("== 3. 引擎状态 ==")
    err = ocr.available()
    check("本机 OCR 可用", err == "", err)
    check("状态描述带「就绪」", "就绪" in ocr.engine_info(), ocr.engine_info())

    # 界面层用的 status() 绝不能初始化引擎：在 Qt 主线程建 WinRT 引擎会初始化 COM，
    # 和 Qt 退出时的清理打架——表现是测试全过、进程退出码 0xC0000005。
    saved_engine = ocr._engine
    ocr._engine = None
    try:
        st = ocr.status()
        check("status() 不建引擎", ocr._engine is None, st)
        check("status() 说清装没装", ("已装" in st) or ("未装" in st), st)
    finally:
        ocr._engine = saved_engine

    if err:                                   # 没引擎就别往下测真识别
        print("\n引擎不可用，跳过识别类用例")
        print(f"\n{passed} 通过 / {failed} 失败")
        return 1 if failed else 0

    print("== 4. 认字（白底 / 深底 / 透明 / 极小）==")
    white = make_text_image(tmpdir / "white.png")
    got = ocr.ocr_image(white)
    check("白底图认出标题", "啤酒花" in _clean(got), repr(got[:80]))
    check("白底图认出数字行", "四十五公斤" in _clean(got), repr(got[:160]))

    dark = make_text_image(tmpdir / "dark.png", dark=True)
    got_dark = ocr.ocr_image(dark)
    check("深底图反色后也认得出", "啤酒花" in _clean(got_dark), repr(got_dark[:80]))

    # 透明底：不垫白纸的话整张会变黑，什么都认不出
    from PIL import Image
    rgba = Image.new("RGBA", (900, 320), (255, 255, 255, 0))
    from PIL import ImageDraw, ImageFont
    d = ImageDraw.Draw(rgba)
    d.text((44, 60), "透明底测试", font=ImageFont.truetype(FONT, 40), fill=(0, 0, 0, 255))
    rgba_path = tmpdir / "alpha.png"
    rgba.save(rgba_path)
    got_alpha = ocr.ocr_image(rgba_path)
    check("透明底垫白后认得出", "透明底" in _clean(got_alpha), repr(got_alpha[:80]))

    tiny = tmpdir / "tiny.png"
    Image.new("RGB", (4, 4), (255, 255, 255)).save(tiny)
    try:
        ocr.ocr_image(tiny)
        check("极小图明确报错", False, "没有抛 ValueError")
    except ValueError as e:
        check("极小图明确报错", "太小" in str(e), str(e))
    # 上层（read_file）必须把它兜成一句人话，而不是崩掉整轮对话
    tiny_out = dispatch(tiny, 1000, 0)
    check("极小图经 read_file 不崩", "OCR 没跑成" in tiny_out, tiny_out[:120])

    print("== 5. 扫描件 PDF 自动 OCR ==")
    png = make_text_image(tmpdir / "page.png", size=(1240, 1754))
    spdf = make_scanned_pdf(tmpdir / "scanned.pdf", png)
    out = dispatch(spdf, 4000, 0)
    check("扫描件提示里标明扫描件", "扫描件" in out, out[:120])
    check("扫描件自动 OCR", "OCR 认了" in out, out[:120])
    check("扫描页内容读出来", "啤酒花" in _clean(out), out[:200])
    check("每页标注了「可能有个别错字」", "可能有个别错字" in out, out[:120])

    print("== 6. 文字版 PDF 不被误 OCR ==")
    tpdf = make_text_pdf(tmpdir / "text.pdf")
    out2 = dispatch(tpdf, 4000, 0)
    check("文字版照旧抽文字层", "real text layer" in out2, out2[:160])
    check("文字版没有 OCR 标记", "OCR 识别" not in out2, out2[:160])

    print("== 7. 图片：附件 + OCR 双通道 ==")
    img_out = dispatch(white, 4000, 0)
    check("图片仍走附件回灌", "[[attach:att://" in img_out, img_out[:100])
    check("图片同时给 OCR 文字", "图里认出的文字" in img_out, img_out[:200])

    print("== 8. pages 参数只读指定页 ==")
    out3 = dispatch(spdf, 4000, 0, pages="1")
    check("pages=1 有输出", "第 1 页" in out3, out3[:160])
    out4 = dispatch(spdf, 4000, 0, pages="99")
    check("pages 越界给提示不崩", "一页都没落到" in out4, out4[:160])

    print("== 9. 纯文本模型贴图：靠 OCR 补字 ==")
    from core import attach
    from core.agent import images_text, wire_message

    att = attach.save_file(str(white))
    seen = images_text([att])
    check("附件图能认出文字", "啤酒花" in _clean(seen), repr(seen[:60]))
    check("同一张图走缓存（第二次立刻返回）",
          images_text([att]) == seen)

    blind = wire_message({"role": "user", "content": "这张图写了什么？",
                          "images": [att]}, can_see=False)
    flat = " ".join(p.get("text", "") for p in blind["content"])
    check("不能看图的模型也拿到了字", "啤酒花" in _clean(flat), flat[:120])
    check("并且说明了这是 OCR", "OCR" in flat, flat[:120])

    sighted = wire_message({"role": "user", "content": "看图", "images": [att]}, can_see=True)
    check("能看图的模型仍然收到图片",
          any(p.get("type") == "image_url" for p in sighted["content"]))

    # 清理
    for p in sorted(tmpdir.rglob("*"), reverse=True):
        try:
            p.unlink() if p.is_file() else p.rmdir()
        except OSError:
            pass
    try:
        tmpdir.rmdir()
    except OSError:
        pass

    print(f"\n{passed} 通过 / {failed} 失败")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
