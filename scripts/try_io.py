"""真机验证：文件进出闭环（下载下来能读、本地文件能传上去）。

页面给一个 download 链接和一个 file input。任务要求：下载报告并读出第二行，
再把本地一个 txt 传上去、报页面认到的文件名。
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
dl = d / "io"                                              # 待下载的东西放子目录，免得和页面混一起
dl.mkdir(exist_ok=True)
(dl / "report.csv").write_text(
    "月份,金额\n2026-11,13842\n2026-12,20117\n", encoding="utf-8")

up = d / "io-upload.txt"
up.write_text("这是要上传的测试文件：型号 X200\n", encoding="utf-8")

(d / "io-page.html").write_text("""<!doctype html><meta charset=utf-8><title>文件收发台</title>
<body style="font-family:sans-serif;padding:60px;background:#f7f7fa">
<h2>文件收发台</h2>
<p><a href="io/report.csv" download style="font-size:18px">下载报告</a></p>
<hr>
<p>上传框：<input type="file" id="pick" onchange="
   document.getElementById('shown').textContent =
     [...this.files].map(f=>f.name+' ('+f.size+' 字节)').join(', ') || '（没选东西）';
"></p>
<p>页面认到的文件：<b id="shown">（还没选）</b></p>
<hr>
<button onclick="document.getElementById('shown').textContent += ' → 已提交'">提交</button>
</body>""", encoding="utf-8")

URL = "http://127.0.0.1:18903/io-page.html"


def serve():
    import functools
    import http.server
    import threading
    h = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(d))
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 18903), h)
    srv.log_message = lambda *a: None
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


srv = serve()

cfg = config.load()
cfg["provider"] = os.environ.get("PROVIDER", "local")
cfg["max_steps"] = 12
cfg["access"] = "standard"
cfg["ui"]["thinking"] = False
p = config.active(cfg)
config.apply_model_ctx(cfg, p["name"], p["model"])
tools.load_all()
tools.configure(cfg)

mgr = mcp.Manager()
errs = mgr.load(cfg, config.DATA_DIR / "logs")
print("模型:", config.short_model(p["model"]), "· MCP:", "全部连上" if not errs else errs)
print("页面:", URL, "\n待上传:", up, "\n")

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
        print(f"[回] → {body[:200]!r}" + ("…" if len(body) > 200 else ""), flush=True)


a = Agent(cfg, emit, sess)
t0 = time.time()
a.add_user(f"打开 {URL} 。"
           "① 点「下载报告」把文件下下来，然后读出这个 csv 里 2026-12 那一行的金额。"
           f"② 把本地文件 {up} 传进页面的上传框，然后点「提交」，告诉我页面最后显示的是什么。")
a.run()
dt = time.time() - t0

final = "\n".join(m["content"] for m in sess.messages
                  if m.get("role") == "assistant" and isinstance(m.get("content"), str))
print("\n" + "=" * 60)
print(f"{dt:.1f}s · {len(used)} 次工具调用")
print("·", " → ".join(x.replace("mcp__browser__", "") for x in used))
print(f"金额 20117 答对：{'是' if '20117' in final else '**没有**'}")
print(f"认出上传文件名：{'是' if 'io-upload.txt' in final else '**没有**'}")
print("=" * 60)

mgr.close()
srv.shutdown()
