"""闭环验证：搜一次 → 挑一条 → 读正文 → 用正文回答。

本地模型（llama.cpp 8686），一路只用本机搜索。
"""
import sys
import time

sys.path.insert(0, ".")

from core import config, searxng                             # noqa: E402
import core.tools as tools                                   # noqa: E402
from core.agent import Agent                                 # noqa: E402
from core.session import Session                             # noqa: E402

cfg = config.load()
cfg["provider"] = "local"
cfg["max_steps"] = 4
cfg["access"] = "standard"
cfg["ui"]["thinking"] = False

p = config.active(cfg)
config.apply_model_ctx(cfg, p["name"], p["model"])
tools.load_all()
tools.configure(cfg)

print("模型:", config.short_model(p["model"]))
print("搜索:", searxng.ensure(cfg)["why"])
print()

sess = Session()
used = []


def emit(ev):
    t = ev.get("type")
    if t == "delta":
        print(ev.get("text", ""), end="", flush=True)
    elif t == "tool_call":
        used.append(ev.get("name"))
        print(f"\n[调工具] {ev.get('name')} {ev.get('args')}", flush=True)
    elif t == "tool_result":
        body = ev.get("output") or ""
        print(f"[结果] {'ok' if ev.get('ok') else 'FAIL'} ({len(body)} 字) {body[:220]!r}"
              + ("…" if len(body) > 220 else ""), flush=True)
    elif t == "status":
        print(f"\n· {ev.get('text')}", flush=True)


a = Agent(cfg, emit, sess)
t0 = time.time()
a.add_user("先联网搜「MiniMax M4 发布」，然后挑一条最像新闻的链接，把正文打开读一下，"
           "最后用 150 字以内告诉我：这条新闻讲了什么、什么时间、来源是哪家。")
a.run()
print(f"\n\n耗时 {time.time() - t0:.1f}s · 工具 {used}")
