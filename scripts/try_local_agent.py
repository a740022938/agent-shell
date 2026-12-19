"""本地端到端：一张图 + 一次工具调用，走的是界面上完全同一条路。"""
import io
import sys
import time

sys.path.insert(0, ".")

from PIL import Image, ImageDraw                             # noqa: E402

from core import attach, config, context                   # noqa: E402
import core.tools as tools                                  # noqa: E402
from core.agent import Agent                                 # noqa: E402
from core.session import Session                             # noqa: E402

img = Image.new("RGB", (320, 140), "white")
d = ImageDraw.Draw(img)
d.text((30, 50), "4827", fill="black")
buf = io.BytesIO()
img.save(buf, format="PNG")
att_id = attach.save_bytes(buf.getvalue(), ".png")

cfg = config.load()
cfg["provider"] = "local"
cfg["ui"]["thinking"] = False
cfg["max_steps"] = 4
cfg["access"] = "standard"
cfg["tools"] = {"disabled": []}

p = config.active(cfg)
config.apply_model_ctx(cfg, p["name"], p["model"])   # 和界面切档走同一步
tools.load_all()                                      # 界面由 main_window 启动时调
tools.configure(cfg)
print("模型:", config.short_model(p["model"]))
print("窗口:", (cfg.get("context") or {}).get("max_tokens"),
      "能力:", config.model_caps(cfg))
print("工具:", [t["function"]["name"] for t in tools.schemas()])
print()

sess = Session()
tools_used = []


def emit(ev):
    t = ev.get("type")
    if t == "delta":
        print(ev.get("text", ""), end="", flush=True)
    elif t == "tool_call":
        tools_used.append(ev.get("name"))
        print(f"\n[调工具] {ev.get('name')} {ev.get('args')}", flush=True)
    elif t == "tool_result":
        print(f"[结果] {'ok' if ev.get('ok') else 'FAIL'} "
              f"{(ev.get('output') or '')[:120]!r}", flush=True)
    elif t == "status":
        print(f"\n· {ev.get('text')}", flush=True)


a = Agent(cfg, emit, sess)
t0 = time.time()
a.add_user("图里是什么数字？另外告诉我 D:\\agent-work 目录下有几个文件。两件都要答。",
           [att_id])
a.run()
print(f"\n\n耗时 {time.time() - t0:.1f}s · 工具 {tools_used}")
print("估算 token:", a._est, "· 预算:", (cfg.get("context") or {}).get("max_tokens"))
