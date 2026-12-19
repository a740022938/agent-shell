"""真机验证：多标签跟不丢。

任务必须跨两个标签来回：A 页有编号、B 页另有编号，B 只能点链接（target=_blank）
打开。模型如果跟丢，就会把 A 的编号当 B 的答出来，或者干脆说找不到。
"""
import os
import sys
import time

sys.path.insert(0, ".")

from core import config                                    # noqa: E402
import core.mcp as mcp                                     # noqa: E402
import core.tools as tools                                 # noqa: E402
from core.agent import Agent                               # noqa: E402
from core.session import Session                           # noqa: E402

d = config.data_dir()
(d / "tabs-a.html").write_text("""<!doctype html><meta charset=utf-8><title>仓库A</title>
<body style="font-family:sans-serif;padding:60px;background:#f7f7fa">
<h2>一号仓库</h2>
<p style="font-size:20px">本仓库编号：<b>A-3175</b></p>
<p><a href="tabs-b.html" target="_blank" style="font-size:18px">打开B仓库</a></p>
</body>""", encoding="utf-8")
(d / "tabs-b.html").write_text("""<!doctype html><meta charset=utf-8><title>仓库B</title>
<body style="font-family:sans-serif;padding:60px;background:#f2fbf6">
<h2>二号仓库</h2>
<p style="font-size:20px">本仓库编号：<b>B-8642</b></p>
</body>""", encoding="utf-8")

URL = "http://127.0.0.1:18902/tabs-a.html"


def serve():
    import functools
    import http.server
    import threading
    h = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(d))
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 18902), h)
    srv.log_message = lambda *a: None
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


srv = serve()

cfg = config.load()
cfg["provider"] = os.environ.get("PROVIDER", "local")
cfg["max_steps"] = 10
cfg["access"] = "standard"
cfg["ui"]["thinking"] = False
p = config.active(cfg)
config.apply_model_ctx(cfg, p["name"], p["model"])
tools.load_all()
tools.configure(cfg)

mgr = mcp.Manager()
errs = mgr.load(cfg, config.DATA_DIR / "logs")
print("模型:", config.short_model(p["model"]), "· MCP:", "全部连上" if not errs else errs)
print("页面:", URL, "（A 页编号 A-3175；B 页要靠点「打开B仓库」在新标签里开）\n")

sess = Session()
used = []


def emit(ev):
    t = ev.get("type")
    if t == "delta":
        print(ev.get("text", ""), end="", flush=True)
    elif t == "tool_call":
        used.append(ev.get("name"))
        print(f"\n[调] {ev.get('name')} {ev.get('args')}", flush=True)
    elif t == "tool_result":
        body = ev.get("output") or ""
        print(f"[回] → {body[:180]!r}" + ("…" if len(body) > 180 else ""), flush=True)


a = Agent(cfg, emit, sess)
t0 = time.time()
a.add_user(f"打开 {URL} 。读出这个页面上的仓库编号；然后点页面上的「打开B仓库」链接"
           "（它会在新标签里打开），读出那边页面上的编号。**然后切回一号仓库那一页**，"
           "再确认一遍它的编号，别凭记忆。最后把两个编号一起报给我，说清哪个是哪页的。")
a.run()
dt = time.time() - t0

print("\n" + "=" * 60)
print(f"{dt:.1f}s · {len(used)} 次工具调用")
print("·", " → ".join(x.replace("mcp__browser__", "") for x in used))
final = "\n".join(m["content"] for m in sess.messages
                  if m.get("role") == "assistant" and isinstance(m.get("content"), str))
hit_a, hit_b = "A-3175" in final, "B-8642" in final
print(f"答对 A：{'是' if hit_a else '**没有**'}　答对 B：{'是' if hit_b else '**没有**'}")
print(f"用了标签工具：{'是' if any('tab' in (u or '') for u in used) else '没用到'}")
print("=" * 60)

mgr.close()
srv.shutdown()
