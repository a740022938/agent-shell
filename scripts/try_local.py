"""本地 llama.cpp：验工具调用（--jinja）+ 看图（mmproj 有没有真加载）。

顺带确认一件事：服务端认的模型名是完整 gguf 路径，不是我们配置里写的 "qwen4"。
"""
import base64
import copy
import io
import json
import sys
import time

sys.path.insert(0, ".")

import urllib.request                                        # noqa: E402

from PIL import Image, ImageDraw                             # noqa: E402

from core import config                                      # noqa: E402
from core.client import LLMClient                            # noqa: E402

# 服务端真实 id
with urllib.request.urlopen("http://127.0.0.1:8686/v1/models", timeout=5) as r:
    real_id = json.loads(r.read())["data"][0]["id"]
print("服务端模型 id:", real_id)
print()

cfg = config.load()
cfg["provider"] = "local"
cfg["providers"]["local"]["model"] = real_id
cfg["providers"]["local"]["request_timeout"] = 300
cfg["ui"]["thinking"] = False

TOOLS = [{"type": "function", "function": {
    "name": "get_time", "description": "查当前时间",
    "parameters": {"type": "object", "properties": {}}}}]

print("— 工具调用 —")
t0 = time.time()
try:
    text, calls = LLMClient(cfg).stream(
        [{"role": "user", "content": "现在几点了？必须调用 get_time 工具查，不要直接猜。"}],
        TOOLS, thinking=False)
    names = [(c.get("function") or {}).get("name") for c in (calls or [])]
    print(f"  {time.time() - t0:.1f}s → 工具 {names or '没调'} · 文本 {len(text or '')} 字")
    if not names:
        print("  文本内容:", (text or "")[:160])
except Exception as e:                                        # noqa: BLE001
    print("  失败:", e)

print()
print("— 看图 —")
img = Image.new("RGB", (240, 120), "white")
ImageDraw.Draw(img).text((40, 40), "7391", fill="black")
buf = io.BytesIO()
img.save(buf, format="PNG")
b64 = base64.b64encode(buf.getvalue()).decode()

msgs = [{"role": "user", "content": [
    {"type": "text", "text": "图里是什么数字？只回答那四位数字。"},
    {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}},
]}]
t0 = time.time()
try:
    text, _ = LLMClient(cfg).stream(msgs, None, thinking=False)
    print(f"  {time.time() - t0:.1f}s → {text!r}")
    print("  答对 7391:", "7391" in (text or ""))
except Exception as e:                                        # noqa: BLE001
    print("  失败:", e)
