"""真机验证：站点笔记值不值——同一个站点跑两遍，比第二遍省了多少步。

第一轮：新人进站，得摸清输入框和提交按钮在哪，顺手记下来。
第二轮：**新会话**（笔记是唯一的记忆），看它是不是一进站就知道该点哪。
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
page = d / "sites-demo.html"
done = d / "sites-demo-done.html"
done.write_text("<!doctype html><meta charset=utf-8><title>结果页</title>"
                "<body style='font-family:sans-serif;padding:60px'>"
                "<h1 style='color:#2a7d2a'>查询完成</h1><p>结果编号 R-5521</p></body>",
                encoding="utf-8")
page.write_text("""<!doctype html><meta charset=utf-8><title>设备参数</title>
<body style="font-family:sans-serif;padding:60px;background:#fafafa">
<h2>设备参数查询</h2>
<form onsubmit="location.href='sites-demo-done.html';return false">
  <div style="margin:20px 0"><input id="model-input" name="m" placeholder="型号"
     style="padding:12px;width:260px;font-size:17px"></div>
  <div id="go-btn" role="button" style="display:inline-block;padding:12px 30px;
     background:#0a7d4f;color:#fff;border-radius:5px;cursor:pointer"
     onclick="location.href='sites-demo-done.html'">查</div>
</form>
</body>""", encoding="utf-8")

HOST = "127.0.0.1"     # file:// 页面没有 host，站点笔记不适用 —— 改用本地 http 服务


def serve():
    """起一个最小 http 服务（file:// 没有 host，没法按站点记笔记）。"""
    import functools
    import http.server
    import threading
    h = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(d))
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 18899), h)
    srv.log_message = lambda *a: None
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


srv = serve()
url = "http://127.0.0.1:18899/sites-demo.html"

cfg = config.load()
cfg["provider"] = os.environ.get("PROVIDER", "local")
cfg["max_steps"] = 8
cfg["access"] = "standard"
cfg["ui"]["thinking"] = False
p = config.active(cfg)
config.apply_model_ctx(cfg, p["name"], p["model"])
tools.load_all()
tools.configure(cfg)

mgr = mcp.Manager()
errs = mgr.load(cfg, config.DATA_DIR / "logs")
print("模型:", config.short_model(p["model"]), "· MCP:", "全部连上" if not errs else errs)
print("页面:", url, "（输入框 #model-input，提交是个 div#go-btn 写着「查」）\n")

# 干净起步：先把这个站点的旧笔记清掉，保证第一轮真是「新人」
sys.path.insert(0, str(config.DATA_DIR.parent / "mcp"))
import sites                                               # noqa: E402
sites.forget("127.0.0.1")
print("起始笔记:", len(sites.notes_of("127.0.0.1")), "条\n")


def run_once(label, ask, note=True):
    sess = Session()
    used = []

    def emit(ev):
        t = ev.get("type")
        if t == "delta":
            print(ev.get("text", ""), end="", flush=True)
        elif t == "tool_call":
            used.append(ev.get("name"))
            print(f"\n[{label}] 调 {ev.get('name')} {ev.get('args')}", flush=True)
        elif t == "tool_result":
            body = ev.get("output") or ""
            print(f"[{label}] → {body[:150]!r}" + ("…" if len(body) > 150 else ""), flush=True)

    a = Agent(cfg, emit, sess)
    t0 = time.time()
    a.add_user(ask)
    a.run()
    dt = time.time() - t0
    print(f"\n【{label}】{dt:.1f}s · {len(used)} 次工具调用 · {used}\n")
    return dt, used


dt1, used1 = run_once(
    "第一轮·新人",
    f"打开 {url} ，在输入框里填 X200，点那个提交按钮，把结果编号告诉我。"
    "顺手把你摸清的输入框和提交按钮各记一条笔记（用 note_site），下次省事。")

print("=" * 60)
print("现在笔记：")
for n in sites.notes_of("127.0.0.1"):
    print(f"  · {n['key']} → {n['selector'] or ''} {n['tip'] or ''}")
print("=" * 60 + "\n")

dt2, used2 = run_once(
    "第二轮·老手",
    f"打开 {url} ，在输入框里填 X300，点提交，把结果编号告诉我。")

print("=" * 60)
print(f"第一轮 {dt1:.1f}s / {len(used1)} 步：{used1}")
print(f"第二轮 {dt2:.1f}s / {len(used2)} 步：{used2}")
saved = len(used1) - len(used2)
print(f"省了 {saved} 步" if saved > 0 else "这轮没省下步数（看笔记有没有被用上）")
mgr.close()
srv.shutdown()
