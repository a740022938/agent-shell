"""探针：deepseek-flash 到底收不收 OpenAI 那种 image_url + base64 的图片。"""
import base64
import copy
import io
import sys

sys.path.insert(0, ".")

from PIL import Image, ImageDraw                             # noqa: E402

from core import config                                      # noqa: E402
from core.client import LLMClient, ModelError                 # noqa: E402

# 画一张只有数字的图，答对才算真看见（猜不出来）
img = Image.new("RGB", (240, 120), "white")
d = ImageDraw.Draw(img)
d.text((40, 40), "7391", fill="black")
buf = io.BytesIO()
img.save(buf, format="PNG")
b64 = base64.b64encode(buf.getvalue()).decode()

cfg = config.load()
cfg["provider"] = "deepseek"
cfg["providers"]["deepseek"]["model"] = "deepseek-flash"

msgs = [{
    "role": "user",
    "content": [
        {"type": "text", "text": "图里是什么数字？只回答那四位数字，不要解释。"},
        {"type": "image_url",
         "image_url": {"url": f"data:image/png;base64,{b64}"}},
    ],
}]

try:
    text, calls = LLMClient(cfg).stream(msgs, None, thinking=False)
    print("回复:", repr(text[:200]))
    print("命中 7391:", "7391" in (text or ""))
except ModelError as e:
    print("被拒:", e)
except Exception as e:                                        # noqa: BLE001
    print("炸了:", type(e).__name__, e)
