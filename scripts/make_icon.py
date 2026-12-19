"""生成应用图标：assets/app.ico + 预览 PNG。

做法是按尺寸重新绘制（矢量语义），不是把大图缩小，所以 16px 也清晰。
"""
import sys
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT / "assets"
SIZES = [16, 24, 32, 48, 64, 128, 256]

TOP = (76, 141, 255)      # #4C8DFF
BOTTOM = (29, 78, 216)    # #1D4ED8
WHITE = (255, 255, 255, 255)


def _lerp(a, b, t):
    return tuple(round(x + (y - x) * t) for x, y in zip(a, b))


def draw(size: int) -> Image.Image:
    ss = 4 if size <= 64 else 2          # 小尺寸多倍超采样
    s = size * ss
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))

    # 渐变底：竖向插值
    grad = Image.new("RGBA", (s, s))
    gd = ImageDraw.Draw(grad)
    for y in range(s):
        gd.line([(0, y), (s, y)], fill=_lerp(TOP, BOTTOM, y / max(1, s - 1)) + (255,))

    mask = Image.new("L", (s, s), 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        [0, 0, s - 1, s - 1], radius=int(s * 0.225), fill=255
    )
    img.paste(grad, (0, 0), mask)

    d = ImageDraw.Draw(img)
    w = max(1, int(s * 0.10))
    arrow = [(0.30 * s, 0.285 * s), (0.565 * s, 0.50 * s), (0.30 * s, 0.715 * s)]
    d.line(arrow, fill=WHITE, width=w, joint="curve")

    bar_w = max(1, int(s * 0.075))
    bar = [(0.625 * s, 0.705 * s), (0.795 * s, 0.705 * s)]
    d.line(bar, fill=WHITE, width=bar_w)

    # 「>」给圆角端点；光标保持方头，才是终端的味道
    for px, py in arrow:
        r = w / 2
        d.ellipse([px - r, py - r, px + r, py + r], fill=WHITE)

    return img.resize((size, size), Image.LANCZOS)


def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    imgs = [draw(s) for s in SIZES]
    for s, im in zip(SIZES, imgs):
        im.save(OUT_DIR / f"app-{s}.png")

    imgs[-1].save(
        OUT_DIR / "app.ico",
        format="ICO",
        sizes=[(s, s) for s in SIZES],
    )
    print("生成:", OUT_DIR / "app.ico")
    for s in SIZES:
        print(f"  {s}x{s}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
