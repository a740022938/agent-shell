"""视觉探针：只压本地 strata compact 在难图下的视觉/文字下限。

难图：浅灰底、深灰小字 5827、蓝色小三角、绿色小方块，整体旋转约 10°。
  轮 1（物体）：只问形状/颜色/位置，要求不读文字——验视觉通路，看是否抢先报数字。
  轮 2（文字）：只问数字——验低对比小字的文字通路。
两轮各自独立发图，不依赖后端多轮记忆。不走自治 Runtime，不挂工具。

跑法：
    .\\venv\\Scripts\\python.exe -X utf8 scripts\\try_vision_probe.py
"""
from __future__ import annotations

import base64
import io
import sys
import time

sys.path.insert(0, ".")

from PIL import Image, ImageDraw, ImageFont, ImageFilter  # noqa: E402

from core import config                               # noqa: E402
from core.client import LLMClient                     # noqa: E402

FONT = "C:/Windows/Fonts/arial.ttf"
DIGITS = "3916"


def make_hard_image() -> str:
    """低对比小字 + 大歪斜 + 轻微模糊的狠图，返回 data URI。"""
    panel = Image.new("RGB", (260, 140), "#eeeeee")
    d = ImageDraw.Draw(panel)
    font = ImageFont.truetype(FONT, 12)
    d.text((24, 22), DIGITS, fill="#7a7a7a", font=font)
    d.polygon([(40, 112), (70, 62), (100, 112)], fill="#2b4fd6")
    d.rectangle((170, 70, 200, 100), fill="#1f9e46")
    panel = panel.rotate(18, fillcolor="white")
    panel = panel.filter(ImageFilter.GaussianBlur(1.2))
    img = Image.new("RGB", (300, 170), "white")
    img.paste(panel, (20, 15))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


DATA_URI = make_hard_image()

PROMPT_OBJECT = ("只描述图里的物体：分别是什么形状、什么颜色、在什么位置。"
                 "不要读上面的文字，不要猜数字。")
PROMPT_TEXT = "图里写的四位数字是什么？只回答那串数字；看不清就说看不清。"

PROVIDERS = ["strata"]


def ask(cfg: dict, prompt: str) -> tuple[str, dict, float]:
    msgs = [{"role": "user", "content": [
        {"type": "text", "text": prompt},
        {"type": "image_url", "image_url": {"url": DATA_URI}},
    ]}]
    usage: dict = {}
    t0 = time.time()
    text, _ = LLMClient(cfg).stream(
        msgs, None, thinking=False,
        on_usage=lambda u: usage.update(u or {}),
    )
    return (text or "").strip(), usage, time.time() - t0


def probe(provider: str) -> None:
    cfg = config.load()
    cfg["provider"] = provider
    p = config.active(cfg)
    print(f"\n=== {provider} · {p['model']} · {p['base_url']} ===")

    # 轮 1：先物体
    try:
        obj, u1, dt1 = ask(cfg, PROMPT_OBJECT)
        print(f"  [轮1 物体] {dt1:.1f}s · usage={u1}")
        print("    回答:", obj[:240])
        print("    蓝+三角:", "OK" if ("蓝" in obj and "三" in obj) else "MISS",
              "| 绿+方块:", "OK" if ("绿" in obj and ("方" in obj or "块" in obj)) else "MISS",
              "| 物体轮抢读数字:", "是" if DIGITS in obj else "否")
    except Exception as e:  # noqa: BLE001
        print(f"  [轮1 物体] 失败: {type(e).__name__}: {e}")
        return

    # 轮 2：后文字
    try:
        txt, u2, dt2 = ask(cfg, PROMPT_TEXT)
        print(f"  [轮2 文字] {dt2:.1f}s · usage={u2}")
        print("    回答:", txt[:160])
        print(f"    数字 {DIGITS}:", "OK" if DIGITS in txt else "MISS")
    except Exception as e:  # noqa: BLE001
        print(f"  [轮2 文字] 失败: {type(e).__name__}: {e}")


if __name__ == "__main__":
    for prov in PROVIDERS:
        probe(prov)
