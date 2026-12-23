"""图片基础活：裁切、文字水印、拼图、马赛克 / 模糊打码。

现有链路分工：`convert_media` 管格式转换 / 缩放，`image_generate` / `image_edit` 走
本地模型重画；这一条补的是**不重画、只对像素动手**的家常活——裁一块、压个字、
把几张拼一张、给一块区域打码。全部 PIL 本地完成，不调外部命令行、不碰模型。

动作分五种：
  - crop    裁切：给矩形框 [左,上,右,下]（像素，越界夹到图内）
  - watermark 文字水印：位置 / 字号 / 颜色 / 透明度
  - stitch  拼图：横向 / 纵向 / 网格，可留间距和底色
  - mosaic  马赛克：按块打码
  - blur    高斯模糊：给区域糊掉（整图就 box 留空）

默认在原文件上改（改前自动备份），给了 `out` 就另存。
"""
from __future__ import annotations

import os
import tempfile
from pathlib import Path

from ...readers import size_text
from ..registry import resolve, tool
from . import fs as _fs

# 系统中文字体：PIL 自带点阵画中文是方块，按顺序挂第一个能加载上的
_CN_FONTS = ("msyh.ttc", "msyhl.ttc", "simhei.ttf", "simsun.ttc")
_FONT_CACHE = {"f": None}


def _cn_font(size: int):
    """挂一个系统中文字体；都找不到就回 None（PIL 用默认点阵，中文可能变方块）。"""
    if _FONT_CACHE["f"] is not None and _FONT_CACHE["f"][0] == size:
        return _FONT_CACHE["f"][1]
    from PIL import ImageFont

    for name in _CN_FONTS:
        try:
            f = ImageFont.truetype(f"C:/Windows/Fonts/{name}", size)
            _FONT_CACHE["f"] = (size, f)
            return f
        except Exception:                    # noqa: BLE001
            continue
    _FONT_CACHE["f"] = (size, None)
    return None


def _open(path: Path):
    from PIL import Image

    im = Image.open(str(path))
    im.load()
    return im


def _clip_box(box, w: int, h: int) -> tuple[int, int, int, int]:
    """把裁切框夹到图内；非法框退化成整图。"""
    try:
        l, t, r, b = (int(x) for x in box)
    except (TypeError, ValueError):
        return 0, 0, w, h
    l, t = max(0, min(l, w)), max(0, min(t, h))
    r, b = max(0, min(r, w)), max(0, min(b, h))
    if r <= l or b <= t:
        return 0, 0, w, h
    return l, t, r, b


def _parse_color(color: str, default=(128, 128, 128)) -> tuple[int, int, int]:
    """颜色认 #RRGGBB；认不出回灰。"""
    c = (color or "").strip()
    if c.startswith("#") and len(c) == 7:
        try:
            return tuple(int(c[i:i + 2], 16) for i in (1, 3, 5))
        except ValueError:
            return default
    return default


# ---------------------------------------------------------------- 各动作

def _crop(im, box) -> tuple:
    w, h = im.size
    l, t, r, b = _clip_box(box, w, h)
    out = im.crop((l, t, r, b))
    return out, f"裁出 {out.width}×{out.height}（框 {l},{t},{r},{b}）"


def _watermark(im, text: str, pos: str, size: int, color, opacity: float) -> tuple:
    from PIL import Image, ImageDraw

    base = im.convert("RGBA")
    layer = Image.new("RGBA", base.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    font = _cn_font(size)
    tw = d.textlength(text, font=font) if font else len(text) * size * 0.6
    th = size
    w, h = base.size
    pad = max(8, size // 2)
    if pos == "tl":
        xy = (pad, pad)
    elif pos == "tr":
        xy = (w - tw - pad, pad)
    elif pos == "bl":
        xy = (pad, h - th - pad)
    elif pos == "center":
        xy = ((w - tw) / 2, (h - th) / 2)
    else:  # br 默认右下
        xy = (w - tw - pad, h - th - pad)
    rgba = (*color, int(max(0.0, min(opacity, 1.0)) * 255))
    d.text(xy, text, fill=rgba, font=font)
    return Image.alpha_composite(base, layer), f"压水印「{text}」（{pos}，{size}px）"


def _stitch(images: list, direction: str, cols: int, gap: int, bg) -> tuple:
    from PIL import Image

    loaded = []
    for raw in images:
        p = resolve(raw)
        if not p.is_file():
            raise FileNotFoundError(f"找不到图片：{raw}")
        loaded.append(_open(p).convert("RGB"))
    if len(loaded) < 2:
        raise ValueError("拼图至少要两张图")

    gap = max(0, int(gap))
    bgc = _parse_color(bg, (255, 255, 255))
    if direction == "h":
        W = sum(i.width for i in loaded) + gap * (len(loaded) - 1)
        H = max(i.height for i in loaded)
        canvas = Image.new("RGB", (W, H), bgc)
        x = 0
        for i in loaded:
            canvas.paste(i, (x, 0))
            x += i.width + gap
    elif direction == "grid":
        cols = max(1, int(cols))
        rows = (len(loaded) + cols - 1) // cols
        cw = max(i.width for i in loaded)
        ch = max(i.height for i in loaded)
        W = cw * cols + gap * (cols - 1)
        H = ch * rows + gap * (rows - 1)
        canvas = Image.new("RGB", (W, H), bgc)
        for k, i in enumerate(loaded):
            r, c = divmod(k, cols)
            canvas.paste(i, (c * (cw + gap), r * (ch + gap)))
    else:  # v 纵向
        W = max(i.width for i in loaded)
        H = sum(i.height for i in loaded) + gap * (len(loaded) - 1)
        canvas = Image.new("RGB", (W, H), bgc)
        y = 0
        for i in loaded:
            canvas.paste(i, (0, y))
            y += i.height + gap
    return canvas, f"拼 {len(loaded)} 张（{direction}，{canvas.width}×{canvas.height}）"


def _mosaic(im, box, block: int) -> tuple:
    from PIL import Image

    w, h = im.size
    if box:
        l, t, r, b = _clip_box(box, w, h)
    else:
        l, t, r, b = 0, 0, w, h
    block = max(4, int(block))
    region = im.crop((l, t, r, b))
    small = region.resize((max(1, region.width // block), max(1, region.height // block)),
                          Image.BILINEAR)
    small = small.resize(region.size, Image.NEAREST)
    out = im.convert("RGB")
    out.paste(small, (l, t))
    return out, f"马赛克 {region.width}×{region.height}（块 {block}）"


def _blur(im, box, radius: int) -> tuple:
    from PIL import ImageFilter

    w, h = im.size
    if box:
        l, t, r, b = _clip_box(box, w, h)
    else:
        l, t, r, b = 0, 0, w, h
    radius = max(1, int(radius))
    region = im.crop((l, t, r, b))
    region = region.filter(ImageFilter.GaussianBlur(radius))
    out = im.convert("RGB")
    out.paste(region, (l, t))
    return out, f"高斯模糊 {region.width}×{region.height}（半径 {radius}）"


# ---------------------------------------------------------------- 落盘

def _save(im, backup_src: Path | None, out: Path) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    bak = None
    if backup_src is not None:
        bak = _fs._backup(out) if out != backup_src else _fs._backup(backup_src)
    save_kwargs = {}
    if out.suffix.lower() in (".jpg", ".jpeg"):
        save_kwargs = {"quality": 92}
    im.save(str(out), **save_kwargs)
    return bak


@tool(
    "image_ops",
    "对已有图片做不重画的基础处理（PIL 本地，不调模型）。action 选一种："
    "① crop 裁切：box=[左,上,右,下] 像素；"
    "② watermark 文字水印：text、pos=tl/tr/bl/br/center、size 字号、color=#RRGGBB、opacity 0~1；"
    "③ stitch 拼图：images 列表、direction=h/v/grid、cols（grid 列数）、gap 间距像素、bg 底色；"
    "④ mosaic 马赛克：box 可省=整图、block 块边长；"
    "⑤ blur 高斯模糊：box 可省=整图、radius 半径。"
    "默认在原文件上改（改前备份），给 out 另存。要改画风 / 重画用 image_edit。",
    {
        "type": "object",
        "properties": {
            "action": {"type": "string",
                       "enum": ["crop", "watermark", "stitch", "mosaic", "blur"],
                       "description": "要做的图片处理"},
            "path": {"type": "string", "description": "源图片路径（stitch 用 images）"},
            "images": {"type": "array", "items": {"type": "string"},
                       "description": "stitch 时的多张图片路径"},
            "box": {"type": "array", "items": {"type": "integer"},
                    "description": "矩形框 [左,上,右,下]，像素；可省=整图"},
            "text": {"type": "string", "description": "watermark 的水印文字"},
            "pos": {"type": "string", "enum": ["tl", "tr", "bl", "br", "center"],
                    "description": "水印位置，默认 br 右下"},
            "size": {"type": "integer", "description": "水印字号，默认 28"},
            "color": {"type": "string", "description": "水印颜色 #RRGGBB，默认灰"},
            "opacity": {"type": "number", "description": "水印透明度 0~1，默认 0.3"},
            "direction": {"type": "string", "enum": ["h", "v", "grid"],
                          "description": "拼图方向，默认 v 纵向"},
            "cols": {"type": "integer", "description": "grid 拼图列数，默认 2"},
            "gap": {"type": "integer", "description": "拼图间距像素，默认 8"},
            "bg": {"type": "string", "description": "拼图底色 #RRGGBB，默认白"},
            "block": {"type": "integer", "description": "马赛克块边长，默认 12"},
            "radius": {"type": "integer", "description": "模糊半径，默认 12"},
            "out": {"type": "string", "description": "输出路径；可省（覆盖原文件）"},
        },
        "required": ["action"],
    },
    group="image",
    mode="write",
)
def image_ops(action: str, path: str = "", images=None, box=None, text: str = "",
              pos: str = "br", size: int = 28, color: str = "",
              opacity: float = 0.3, direction: str = "v", cols: int = 2,
              gap: int = 8, bg: str = "", block: int = 12, radius: int = 12,
              out: str = "") -> str:
    action = (action or "").strip()

    if action == "stitch":
        if not images:
            return "stitch 要给 images（至少两张图片路径）"
        try:
            im, note = _stitch(list(images), direction, cols, gap, bg)
        except FileNotFoundError as e:
            return f"找不到图片：{e}"
        except ValueError as e:
            return f"{e}"
        out_path = resolve(out) if out.strip() else resolve(str(images[0]))
    else:
        src = resolve(path)
        if not src.is_file():
            return f"文件不存在：{src}"
        out_path = resolve(out) if out.strip() else src
        try:
            im = _open(src)
            if action == "crop":
                im, note = _crop(im, box)
            elif action == "watermark":
                if not text.strip():
                    return "watermark 要给 text（水印文字）"
                im, note = _watermark(im, text.strip(), pos, size,
                                      _parse_color(color), opacity)
            elif action == "mosaic":
                im, note = _mosaic(im, box, block)
            elif action == "blur":
                im, note = _blur(im, box, radius)
            else:
                return f"action 只能是 crop/watermark/stitch/mosaic/blur，给的是「{action}」"
        except ImportError as e:
            return f"本机缺依赖（{e.name}），图片处理做不了；可先用 run_python 装：pip install {e.name}"
        except PermissionError:
            return "写不进去：文件这一瞬间被别的程序占着。关掉再改一次。"
        except Exception as e:                    # noqa: BLE001
            return f"图片处理失败了（文件没动过）：{type(e).__name__}: {e}"

    try:
        bak = _save(im, None if action == "stitch" else src, out_path)
    except PermissionError:
        return "写不进去：文件这一瞬间被别的程序占着。关掉再改一次。"
    except Exception as e:                    # noqa: BLE001
        return f"保存失败（文件没动过）：{type(e).__name__}: {e}"

    head = f"已完成 {action}：{out_path}"
    if out_path.exists():
        head += f"（{size_text(out_path.stat().st_size)}，{im.width}×{im.height}）"
    body = head + "\n  " + note
    if bak:
        body += f"\n  原文件已备份（批次 {Path(bak).relative_to(_fs.BACKUP_ROOT).parts[0]}）"
    body += "\n  （原文件已改好并回读：到此为止，不用另写修改记录）"
    return body
