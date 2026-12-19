"""真机验证：本地模型用浏览器 MCP 工具查东西（open → read）。"""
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
cfg["max_steps"] = 8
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
mcp_tools = [n for n, t in tools.REGISTRY.items() if t.group == "mcp:browser"]
print("浏览器工具:", len(mcp_tools))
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
        print(f"[结果] {'ok' if ev.get('ok') else 'FAIL'} ({len(body)} 字) "
              f"{body[:240]!r}" + ("…" if len(body) > 240 else ""), flush=True)
    elif t == "status":
        print(f"\n· {ev.get('text')}", flush=True)


a = Agent(cfg, emit, sess)
t0 = time.time()
a.add_user("用浏览器打开这个地址，读一下页面正文：\n"
           "https://www.baidu.com/s?wd=PySide6%20%E6%9C%80%E6%96%B0%E7%89%88%E6%9C%AC\n"
           "然后两句话告诉我：第一条搜索结果的标题是什么，它提到的版本号是多少。")
a.run()
print(f"\n\n耗时 {time.time() - t0:.1f}s · 工具 {used}")
mgr.close()
