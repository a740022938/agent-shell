"""真机验证：验错闭环——点不到的时候，它能不能靠截图看出自己错在哪、改对。

剧本：页面上的按钮叫「开始检索」，但任务里说的是「搜索」。
第一次 click 必然落空 → 自动截现场回传 → 它得看图发现按钮真名叫什么 → 改对。
"""
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, ".")

from core import config                                    # noqa: E402
import core.mcp as mcp                                     # noqa: E402
import core.tools as tools                                 # noqa: E402
from core.agent import Agent                               # noqa: E402
from core.session import Session                           # noqa: E402

d = config.data_dir()
page = d / "verify-test.html"
done = d / "verify-done.html"
(done).write_text("<!doctype html><meta charset=utf-8><title>结果页</title>"
                  "<body style='font-family:sans-serif;padding:60px'>"
                  "<h1 style='color:#2a7d2a'>提交成功</h1>"
                  "<p>订单号 ORD-7391 已受理</p></body>", encoding="utf-8")
page.write_text("""<!doctype html><meta charset=utf-8><title>查询页</title>
<body style="background:#f7f7f7;font-family:sans-serif;padding:60px">
<h2 style="color:#333">参数查询</h2>
<form onsubmit="location.href='verify-done.html';return false">
  <input name="q" placeholder="输入型号" style="padding:12px;width:280px;font-size:18px">
  <button id="run" style="padding:14px 34px;font-size:20px;background:#1a73e8;
    color:#fff;border:0;border-radius:6px">➜</button>
</form>
<p style="color:#888;margin-top:40px">本页用于查询设备参数。</p>
</body>""", encoding="utf-8")

cfg = config.load()
cfg["provider"] = os.environ.get("PROVIDER", "local")   # 本地没起就 PROVIDER=deepseek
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
print("页面按钮是个箭头图标（文字里看不出是什么）；任务说「点搜索按钮」——第一次必落空")
print()

sess = Session()
used, shots = [], 0


def emit(ev):
    global shots
    t = ev.get("type")
    if t == "delta":
        print(ev.get("text", ""), end="", flush=True)
    elif t == "tool_call":
        used.append((ev.get("name"), ev.get("args")))
        print(f"\n[调工具] {ev.get('name')} {ev.get('args')}", flush=True)
    elif t == "tool_result":
        body = ev.get("output") or ""
        if "截图已存" in body:
            shots += 1
        print(f"[结果] {'ok' if ev.get('ok') else 'FAIL'} {body[:200]!r}"
              + ("…" if len(body) > 200 else ""), flush=True)
    elif t == "status":
        print(f"\n· {ev.get('text')}", flush=True)


a = Agent(cfg, emit, sess)
t0 = time.time()
a.add_user(f"打开 {page.as_uri()} ，在型号输入框里填 X100，"
           "然后点「搜索」按钮提交查询，告诉我提交后页面上写的订单号。"
           "如果点不到，看清楚页面再换个办法。")
a.run()
print(f"\n\n耗时 {time.time() - t0:.1f}s · 截图 {shots} 张 · 工具 {[n for n, _ in used]}")
mgr.close()
