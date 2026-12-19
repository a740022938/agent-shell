"""真机验证：截图回灌——模型自己截屏，然后「看一眼」再说结论。

验的是整条链：browser MCP 的 shot → image content → core/mcp 存附件 →
agent 抽出 [[attach:att://id]] → 下一请求挂成临时多模态消息 → 模型真看见。
"""
import random
import string
import sys
import time

sys.path.insert(0, ".")

from core import config                                    # noqa: E402
import core.mcp as mcp                                     # noqa: E402
import core.tools as tools                                 # noqa: E402
from core.agent import Agent                               # noqa: E402
from core.session import Session                           # noqa: E402

# 随机页面：模型绝无可能"记得"它的样子，答对只能是真看见了图
code = "".join(random.choice(string.ascii_uppercase + string.digits) for _ in range(6))
word = "-".join(str(random.randint(1000, 9999)) for _ in range(2))
bg = "#%06x" % random.randint(0, 0xFFFFFF)
page = config.data_dir() / "shot-test.html"
page.write_text(f"""<!doctype html><meta charset="utf-8">
<body style="background:{bg};margin:0;padding:60px;font-family:sans-serif">
<h1 style="color:#ffffff;font-size:64px">{code}</h1>
<p style="color:#ffffff;font-size:28px">编号 {word}</p>
<div style="width:200px;height:200px;background:#ffe600"></div>
</body>""", encoding="utf-8")
url = page.as_uri()
print("测试页:", url, "· 标题码", code, "· 编号", word, "· 底色", bg)

cfg = config.load()
cfg["provider"] = "local"
cfg["max_steps"] = 6
cfg["access"] = "standard"
cfg["ui"]["thinking"] = False

p = config.active(cfg)
config.apply_model_ctx(cfg, p["name"], p["model"])
tools.load_all()
tools.configure(cfg)

mgr = mcp.Manager()
errs = mgr.load(cfg, config.DATA_DIR / "logs")
print("模型:", config.short_model(p["model"]),
      "· 能看图:", config.model_caps(cfg).get("vision"))
print("MCP:", "全部连上" if not errs else errs)
print()

sess = Session()
used = []
imgs = []


def emit(ev):
    t = ev.get("type")
    if t == "delta":
        print(ev.get("text", ""), end="", flush=True)
    elif t == "tool_call":
        used.append(ev.get("name"))
        print(f"\n[调工具] {ev.get('name')} {ev.get('args')}", flush=True)
    elif t == "tool_result":
        body = ev.get("output") or ""
        n = body.count("[[attach:")          # 正常应被剥干净，这里是事后对账用
        print(f"[结果] {'ok' if ev.get('ok') else 'FAIL'} ({len(body)} 字)"
              + (f" 残留标记 {n}" if n else "")
              + f" {body[:200]!r}" + ("…" if len(body) > 200 else ""), flush=True)
    elif t == "status":
        print(f"\n· {ev.get('text')}", flush=True)


a = Agent(cfg, emit, sess)
t0 = time.time()
a.add_user(f"打开 {url} ，截一张图，然后只根据你看到的画面回答三件事："
           "一、页面上那个大标题写的什么字符；"
           "二、第二行的编号是多少；"
           "三、页面背景大概是什么颜色。不要读网页源码，就看你截的图。")
a.run()
print(f"\n\n耗时 {time.time() - t0:.1f}s · 工具 {used}")
print("附件目录新增:", [f.name for f in sorted(
    (config.data_dir() / "attachments").glob("*"))][-3:])
mgr.close()
