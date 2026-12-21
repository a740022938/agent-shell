"""本地 OCR：用 Windows 自带的文字识别引擎（Windows.Media.Ocr）。

为什么用它：系统自带、完全离线、零模型下载、一页 0.2 秒左右，中文印刷体可用。
比装 PaddleOCR / 调云端接口都划算——不用 GPU、不联网、不花钱。

**能力边界要说实话**：
  能读   —— 印刷体。扫描书页、截图、发票、合同、白底文档拍照（端正、光线匀）。
  读不好 —— 手写、艺术字、字号过小、严重倾斜或透视的拍照件、深底浅字的装饰字。
  读不了 —— 竖排古籍（引擎按横排切行）、复杂表格（行列关系会丢）。

所以 OCR 结果一律标成「识别」，别当原文照抄去做结论。

对外：
  available()                 能不能用；能用返回 ""，不能用返回原因
  ocr_image(path)             图片文件 → 文字
  ocr_pdf_pages(path, pages)  扫描版 PDF 的指定页 → {页号(0 基): 文字}
"""
from __future__ import annotations

import asyncio
import os
import re
import tempfile
import threading
from pathlib import Path

# 语言优先级：中文优先（我们主要读中文资料），再退英文
LANG_ORDER = ("zh-Hans-CN", "zh-Hans", "en-US")

DARK_MEAN = 110           # 整图平均亮度低于它 → 认为深底浅字，反色
UPSCALE_BELOW = 1200      # 长边小于它 → 放大（小字识别率靠这个）
TARGET_LONG = 1800        # 放大后长边目标
DOWNSCALE_ABOVE = 5000    # 长边大于它 → 缩小（引擎有上限，也省时间）

_engine = None
_engine_lang = ""
_unavailable = ""         # 非空 = 这台机器用不了，值就是原因

# 汉字（含扩展 A / 兼容区）之间被塞的空格，一律去掉：
# Windows OCR 把中文按「词」切开，拼回来就成了「啤 酒 酿 造」。
_CJK = "\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff"
_CJK_GAP = re.compile(rf"(?<=[{_CJK}])[ \t]+(?=[{_CJK}])")
# 标点两侧的空格也顺手去掉
_PUNCT_GAP = re.compile(rf"(?<=[{_CJK}])\s+(?=[，。、；：？！）》」』】])|"
                        rf"(?<=[（《「『【])\s+(?=[{_CJK}])")


# ---------------------------------------------------------------- 引擎

def _pick_engine():
    global _engine, _engine_lang
    if _engine is not None:
        return _engine
    from winrt.windows.globalization import Language
    from winrt.windows.media.ocr import OcrEngine
    for tag in LANG_ORDER:
        try:
            eng = OcrEngine.try_create_from_language(Language(tag))
        except Exception:                       # noqa: BLE001
            eng = None
        if eng is not None:
            _engine, _engine_lang = eng, tag
            return eng
    try:
        eng = OcrEngine.try_create_from_user_profile_languages()
    except Exception:                           # noqa: BLE001
        eng = None
    if eng is not None:
        _engine, _engine_lang = eng, "用户语言"
    return eng


def available() -> str:
    """能用返回 ""。不能用返回一句人话，调用方直接转给模型。"""
    global _unavailable
    if _engine is not None:
        return ""
    if _unavailable:
        return _unavailable
    try:
        import winrt.windows.media.ocr  # noqa: F401  仅探导入
    except Exception as e:                       # noqa: BLE001
        _unavailable = (f"这台机器没装 Windows OCR 的 Python 绑定（{type(e).__name__}）。"
                        "补装：pip install winrt-Windows.Media.Ocr "
                        "winrt-Windows.Graphics.Imaging winrt-Windows.Storage.Streams "
                        "winrt-Windows.Globalization")
        return _unavailable
    if _pick_engine() is None:
        _unavailable = ("系统里没有可用的 OCR 语言包。装法：Windows 设置 → 时间和语言 → "
                        "语言 → 中文（简体）→ 语言选项 → 光学字符识别。")
        return _unavailable
    return ""


def engine_info() -> str:
    """给状态栏/自检用的一句话（会真初始化引擎）。"""
    if available():
        return available()
    return f"OCR 就绪（{_engine_lang}）"


def status() -> str:
    """给界面用：只报「装没装」，绝不初始化引擎。

    为什么分开：真建引擎会初始化 WinRT 的 COM，在 Qt 主线程里做这件事会和
    退出时的清理打架——实测 MainWindow 里调 engine_info() 后，进程退出稳定
    0xC0000005（测试全过，但退出码是崩溃）。所以界面层只做静态判断，
    真初始化留给真正认字的工具线程，那之后 _engine 有值，这里自然会显示「就绪」。
    """
    if _engine is not None:
        return f"就绪（{_engine_lang}）"
    if _unavailable:
        return _unavailable
    try:
        import importlib.util
        if importlib.util.find_spec("winrt") is None:
            return "未装（pip install winrt-Windows.Media.Ocr 等 6 个包）"
    except Exception:                            # noqa: BLE001
        return "未装"
    return "已装 · 用时初始化"


# ---------------------------------------------------------------- 异步桥

# 认字串行用的锁：并发读文件时一张图一把，别让两个 WinRT 引擎抢同一个 COM 单元
_RUN_LOCK = threading.Lock()

def _in_new_loop(coro):
    """WinRT 是异步 API，而 Qt 主线程里可能已有事件循环。

    所以固定「丢进一个临时线程、开一个自己的 loop」跑完再回收——
    既不会撞上已有的 loop，也不会把界面线程堵在别处。

    **认字一次只许跑一个**：并发读文件时（一条消息里同时读几张图）这里会被
    几个线程同时喊到，两个 WinRT 引擎抢同一个 COM 单元，轻则报错重则卡死。
    认字本来就是几百毫秒的本地 CPU 活，串起来不吃亏。
    """
    box: dict = {}

    def worker():
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            box["value"] = loop.run_until_complete(coro)
        except BaseException as e:               # noqa: BLE001
            box["error"] = e
        finally:
            try:
                loop.close()
            except Exception:                    # noqa: BLE001
                pass

    with _RUN_LOCK:
        t = threading.Thread(target=worker, name="ocr-loop", daemon=True)
        t.start()
        t.join()
    if "error" in box:
        raise box["error"]
    return box.get("value")


async def _recognize(png: Path) -> list[str]:
    from winrt.windows.graphics.imaging import BitmapDecoder
    from winrt.windows.storage import FileAccessMode, StorageFile
    f = await StorageFile.get_file_from_path_async(str(png))
    stream = await f.open_async(FileAccessMode.READ)
    decoder = await BitmapDecoder.create_async(stream)
    bitmap = await decoder.get_software_bitmap_async()
    eng = _pick_engine()
    result = await eng.recognize_async(bitmap)
    return [line.text for line in result.lines]


async def _recognize_boxes(png: Path):
    """文字 + 每行在图里的框。框由这一行所有词并起来，单位是传进来那张图的像素。"""
    from winrt.windows.graphics.imaging import BitmapDecoder
    from winrt.windows.storage import FileAccessMode, StorageFile
    f = await StorageFile.get_file_from_path_async(str(png))
    stream = await f.open_async(FileAccessMode.READ)
    decoder = await BitmapDecoder.create_async(stream)
    bitmap = await decoder.get_software_bitmap_async()
    eng = _pick_engine()
    result = await eng.recognize_async(bitmap)
    out = []
    for line in result.lines:
        xs, ys, x2, y2 = [], [], [], []
        for w in line.words:
            r = w.bounding_rect
            xs.append(r.x)
            ys.append(r.y)
            x2.append(r.x + r.width)
            y2.append(r.y + r.height)
        if not xs:
            continue
        out.append((line.text,
                    (min(xs), min(ys), max(x2) - min(xs), max(y2) - min(ys))))
    return out


# ---------------------------------------------------------------- 预处理

def _to_gray_on_white(im):
    """透明底先垫白纸，否则透明处会变黑，整页认不出来。"""
    from PIL import Image
    if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
        rgba = im.convert("RGBA")
        bg = Image.new("RGB", rgba.size, (255, 255, 255))
        bg.paste(rgba, mask=rgba.split()[-1])
        im = bg
    return im.convert("L")


def _prepare(src: Path, dst: Path) -> Path:
    """把任意图整理成引擎爱看的样子：灰度、深字白底、尺寸合适。"""
    return _prepare_ex(src, dst)[0]


def _prepare_ex(src: Path, dst: Path) -> tuple[Path, float]:
    """同上，但把「放大/缩小了多少倍」也交出来。

    要坐标就必须知道这个数：引擎给的是准备图的坐标，用户要的是原图坐标，
    不除回去，点出来的位置会整体偏到画面外。
    """
    from PIL import Image, ImageOps

    with Image.open(src) as raw:
        im = _to_gray_on_white(raw)
        w, h = im.size
        if w < 8 or h < 8:
            raise ValueError(f"图太小（{w}×{h}），没什么可认的")
        # 深底浅字 → 反色。按缩略图的直方图估平均亮度，够快也够准
        thumb = im.copy()
        thumb.thumbnail((256, 256))
        hist = thumb.histogram()
        total = sum(hist) or 1
        mean = sum(i * c for i, c in enumerate(hist)) / total
        if mean < DARK_MEAN:
            im = ImageOps.invert(im)

        long_side = max(w, h)
        scale = 1.0
        if long_side < UPSCALE_BELOW:
            k = TARGET_LONG / long_side
            im = im.resize((max(1, int(w * k)), max(1, int(h * k))), Image.LANCZOS)
            scale = k
        elif long_side > DOWNSCALE_ABOVE:
            k = DOWNSCALE_ABOVE / long_side
            im = im.resize((max(1, int(w * k)), max(1, int(h * k))), Image.LANCZOS)
            scale = k
        im.save(dst, "PNG")
    return dst, scale


def tidy(lines) -> str:
    """把 OCR 的行拼成干净文本：去掉汉字之间被切出来的空格。"""
    out = []
    for ln in lines:
        s = _PUNCT_GAP.sub("", ln)
        s = _CJK_GAP.sub("", s).strip()
        if s:
            out.append(s)
    return "\n".join(out)


# ---------------------------------------------------------------- 对外

def _tmp_png() -> Path:
    fd, name = tempfile.mkstemp(suffix=".png", prefix="ocr-")
    os.close(fd)
    return Path(name)


def ocr_image(path) -> str:
    """图片 → 文字。没认出来就返回 ""。"""
    err = available()
    if err:
        return ""
    src = Path(path)
    tmp = _tmp_png()
    try:
        _prepare(src, tmp)
        return tidy(_in_new_loop(_recognize(tmp)))
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass


def ocr_page_image(png_or_img_path) -> str:
    """已经把某一页渲染成图了，直接认（PDF 页走这里省一次落盘）。"""
    return ocr_image(png_or_img_path)


def ocr_boxes(path) -> list[dict]:
    """图片 → 每行文字和它在**原图**里的位置：[{text, x, y, w, h}, ...]。

    自愈靠它：流程里那一步点空了，就按当初记下的文字在这张图里重新找到位置。
    坐标一律换算回原图像素（引擎内部会放大/缩小，不除回去会整体偏掉）。
    """
    if available():
        return []
    src = Path(path)
    tmp = _tmp_png()
    try:
        _, scale = _prepare_ex(src, tmp)
        raw = _in_new_loop(_recognize_boxes(tmp))
    except Exception:                            # noqa: BLE001  认不出就当没看见
        return []
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass
    k = scale or 1.0
    out = []
    for text, (x, y, w, h) in raw:
        out.append({"text": text, "x": int(x / k), "y": int(y / k),
                    "w": max(1, int(w / k)), "h": max(1, int(h / k))})
    return out


def ocr_pdf_pages(path, pages, dpi: int = 200) -> dict[int, str]:
    """扫描版 PDF 指定页 → {0 基页号: 文字}。

    一次 open 处理多页，避开反复解析文档的开销。
    """
    err = available()
    if err:
        return {}
    import pymupdf

    result: dict[int, str] = {}
    doc = pymupdf.open(str(path))
    try:
        for idx in pages:
            if idx < 0 or idx >= doc.page_count:
                continue
            tmp = _tmp_png()
            try:
                try:
                    pix = doc[idx].get_pixmap(dpi=dpi)
                    pix.save(str(tmp))
                except Exception:                # noqa: BLE001
                    continue
                result[idx] = ocr_image(tmp)
            finally:
                try:
                    tmp.unlink()
                except OSError:
                    pass
    finally:
        doc.close()
    return result


def parse_pages(spec: str, total: int) -> list[int]:
    """'1-5,8,20-' → [0,1,2,3,4,7,19,...]。人按 1 数，内部按 0 数。"""
    got: list[int] = []
    for piece in (spec or "").replace("，", ",").split(","):
        piece = piece.strip()
        if not piece:
            continue
        if "-" in piece:
            a, _, b = piece.partition("-")
            try:
                start = int(a) if a.strip() else 1
                end = int(b) if b.strip() else total
            except ValueError:
                continue
            got.extend(range(start - 1, min(end, total)))
        else:
            try:
                n = int(piece)
            except ValueError:
                continue
            if 1 <= n <= total:
                got.append(n - 1)
    seen, out = set(), []
    for i in got:
        if i not in seen and 0 <= i < total:
            seen.add(i)
            out.append(i)
    return sorted(out)
