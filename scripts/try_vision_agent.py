"""端到端：走完整 Agent 链路（wire → expand → 真的发出去）发一张图。

只测 client 层说明不了问题——中间还有存档、多模态拼接、能力判断三道。
这里直接开一个 Agent 跑一轮，让它自己报图里有什么。
"""
import io
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PIL import Image, ImageDraw                           # noqa: E402

from core import attach, config                             # noqa: E402
from core.agent import Agent                                # noqa: E402
from core.session import Session                            # noqa: E402

# 画的不是普通数字，是"两个圆圈 + 一个三角"，逼它真看图
img = Image.new("RGB", (320, 160), "white")
d = ImageDraw.Draw(img)
d.ellipse((20, 40, 120, 140), outline="black", width=6)
d.ellipse((190, 40, 290, 140), outline="black", width=6)
d.polygon([(160, 20), (140, 60), (180, 60)], fill="black")
buf = io.BytesIO()
img.save(buf, format="PNG")
att_id = attach.save_bytes(buf.getvalue(), ".png")
print("附件 id:", att_id, "→", attach.local_path(att_id))

cfg = config.load()
cfg["provider"] = "deepseek"
cfg["providers"]["deepseek"]["model"] = "deepseek-flash"
cfg["providers"]["deepseek"].setdefault("model_caps", {})["deepseek-flash"] = {
    "tools": True, "json": True, "vision": True}
cfg["ui"]["thinking"] = False
cfg["max_steps"] = 1
cfg["tools"] = {"disabled": []}
cfg["work_dir"] = "D:\\agent-work"

events_seen = []
sess = Session()


def emit(ev):
    t = ev.get("type")
    events_seen.append(t)
    if t == "delta":
        print(ev.get("text", ""), end="", flush=True)


a = Agent(cfg, emit, sess)
a.add_user("这张图里画了什么形状？只描述形状，不要解释。", [att_id])
a.run()
print("\n---")
print("事件:", sorted(set(events_seen)))
print("估算 token:", a._est)
print("存档 messages:", [(m.get("role"), (m.get("content") or "")[:40],
                       m.get("images")) for m in sess.messages])
