"""端到端：把 SearXNG 停掉 → 让 Agent 自己去拉起 → 让它真搜一次。

跑之前 llama.cpp 要开着（本机 8686）。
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
cfg["max_steps"] = 3
cfg["access"] = "standard"
cfg["ui"]["thinking"] = False

p = config.active(cfg)
config.apply_model_ctx(cfg, p["name"], p["model"])
tools.load_all()
tools.configure(cfg)

print("模型:", config.short_model(p["model"]))

print("\n[1] 先停掉 SearXNG")
print("    ping:", searxng.ping(cfg), "| stop:", searxng.stop(cfg))
time.sleep(1.5)
print("    停完再 ping:", searxng.ping(cfg))

print("\n[2] 交给 Agent 前，先让看护自己拉起来")
searxng.STATE.update(tried=None, ok=None, why="")
t0 = time.time()
r = searxng.ensure(cfg)
print(f"    ok={r['ok']} started={r['started']} why={r['why']} ({time.time() - t0:.1f}s)")

print("\n[3] 真搜一次（本地模型 + web_search）")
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
        body = (ev.get("output") or "")
        print(f"[结果] {'ok' if ev.get('ok') else 'FAIL'} {body[:300]!r}" + ("…" if len(body) > 300 else ""),
              flush=True)
    elif t == "status":
        print(f"\n· {ev.get('text')}", flush=True)


a = Agent(cfg, emit, sess)
t0 = time.time()
a.add_user("用联网搜索查一下「国产大模型 最新进展」，把搜到的前两条标题和链接告诉我。")
a.run()
print(f"\n\n耗时 {time.time() - t0:.1f}s · 工具 {used}")
