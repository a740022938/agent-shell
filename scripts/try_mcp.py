"""真机验证：本地模型通过 MCP 外部工具干活。

工具来自 mcp/demo_server.py（sys_info / disk_free / now），走 stdio 拉起来。
"""
import sys
import time

sys.path.insert(0, ".")

from core import config                                    # noqa: E402
import core.mcp as mcp                                     # noqa: E402
import core.tools as tools                                 # noqa: E402
from core.agent import Agent                               # noqa: E402
from core.session import Session                           # noqa: E402

cfg = config.load()
cfg["provider"] = "local"
cfg["max_steps"] = 4
cfg["access"] = "standard"
cfg["ui"]["thinking"] = False

p = config.active(cfg)
config.apply_model_ctx(cfg, p["name"], p["model"])
tools.load_all()
tools.configure(cfg)

mgr = mcp.Manager()
errs = mgr.load(cfg, config.DATA_DIR / "logs")
print("模型:", config.short_model(p["model"]))
print("MCP:", "全部连上" if not errs else errs)
print("外部工具:", [n for n, t in tools.REGISTRY.items() if t.group.startswith("mcp:")])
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
        print(f"[结果] {'ok' if ev.get('ok') else 'FAIL'} ({len(body)} 字) {body[:200]!r}"
              + ("…" if len(body) > 200 else ""), flush=True)
    elif t == "status":
        print(f"\n· {ev.get('text')}", flush=True)


a = Agent(cfg, emit, sess)
t0 = time.time()
a.add_user("用你能用的工具查一下：这台电脑的硬盘还剩多少空间？系统是什么版本？"
           "两句话说完，别解释你怎么查的。")
a.run()
print(f"\n\n耗时 {time.time() - t0:.1f}s · 工具 {used}")
mgr.close()
