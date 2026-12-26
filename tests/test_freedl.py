"""FreeDL 下载器插头：转发层与那盏灯。

不连真服务，全是纯逻辑：
  表   —— 8 个工具、名字唯一、schema 合法、危险的两个（quit/update）真不在
  话   —— 任务怎么压成一行、空字段不许留洞（"共 " 后面跟着空气是最刺眼的）
  卡   —— 完成且文件真在盘上的才报 __ART__
  灯   —— 配了 health 的插头才探，探不通说"没起"而不是报错
  权   —— 动手的三样提到标准，其余只读

跑法：venv\\Scripts\\python.exe tests\\test_freedl.py
"""
from __future__ import annotations

import http.server
import importlib.util
import json
import os
import sys
import tempfile
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core import mcpcfg                                              # noqa: E402

_spec = importlib.util.spec_from_file_location("freedl_server",
                                               ROOT / "mcp" / "freedl_server.py")
fd = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fd)

PASS = FAIL = 0


def ok(cond, what: str) -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ok   {what}")
    else:
        FAIL += 1
        print(f"  FAIL {what}")


def eq(got, want, what: str) -> None:
    ok(got == want, f"{what}（要 {want!r}，来的是 {got!r}）")


print("— 工具表 —")
names = [t["name"] for t in fd.TOOLS]
eq(len(names), 8, "8 个工具")
eq(len(set(names)), 8, "名字不重")
for banned in ("quit", "update", "shutdown", "kill"):
    ok(banned not in names, f"没有 {banned}（会打断正在跑的任务）")
for must in ("search_models", "list_model_files", "analyze_link", "add_download",
             "list_jobs", "job_action", "history", "open_folder"):
    ok(must in names, f"{must} 在")

for t in fd.TOOLS:
    p = t["parameters"]
    ok(isinstance(p, dict) and p.get("type") == "object", f"{t['name']} schema 是 object")
    ok(isinstance(p.get("properties"), dict), f"{t['name']} 有 properties")
    req = p.get("required") or []
    ok(all(r in p["properties"] for r in req), f"{t['name']} 必填都在 properties 里")
    ok(20 <= len(t["description"]) <= 220, f"{t['name']} 说明长度合适")
    desc = t["description"]
    # 模型多半不懂英文，工具说明必须说人话
    ok(any("\u4e00" <= ch <= "\u9fff" for ch in desc), f"{t['name']} 说明是中文")

print("— 状态字 —")
for st in ("queued", "running", "paused", "done", "error", "canceled"):
    ok(st in fd.ST, f"{st} 有中文说法")
eq(fd.ST["running"], "跑着", "running 说跑着")


def job(**kw):
    base = {"id": "abc123", "url": "http://x/a.json", "status": "running",
            "percent": 42.5, "speed": "1.2 MB/s", "eta": 30, "size": "40 MB",
            "title": "某视频", "file": "", "error": ""}
    base.update(kw)
    return base


print("— 任务压一行 —")
line = fd._one_line(job())
ok("[跑着]" in line, "带状态")
ok("42.5%" in line, "带百分比")
ok("1.2 MB/s" in line, "速度原样带过来（FreeDL 已经格式化过了）")
ok("共 40 MB" in line, "大小原样带过来")
ok("剩 0:30" in line, "剩余时间转成 mm:ss")
ok("某视频" in line, "带名字")
ok("abc123" in line, "带 id")

# 空字段绝不留孤零零的前后缀 —— 真机上出过 "[完成]  x  /s  共   " 这种
bare = fd._one_line({"id": "z", "status": "done", "speed": "", "size": "",
                     "title": "t"})
ok("/s" not in bare, f"没速度就整段不出 /s（{bare!r}）")
ok("共" not in bare, f"没大小就不出「共」（{bare!r}）")
ok("   " not in bare, f"没有三连空格那种洞（{bare!r}）")
ok(not bare.endswith(" "), f"尾巴不带空格（{bare!r}）")

# 数字型字段（直链分支会给数字）也要认
num = fd._one_line({"id": "n", "status": "running", "speed": 1048576,
                    "size": 10485760, "title": "t"})
ok("1.0 MB/s" in num, f"数字速度转人话（{num!r}）")
ok("共 10.0 MB" in num, f"数字大小转人话（{num!r}）")

# yt-dlp 分支给的是 "1.2MiB/s" 这种，别给它再接一个 /s
mib = fd._one_line({"id": "m", "status": "running", "speed": "3.4MiB/s"})
eq(mib.count("/s"), 1, "已经在字符串里的 /s 不重复加")

long_title = fd._one_line({"id": "L", "status": "done", "title": "长" * 80})
ok("…" in long_title and len(long_title) < 100, "长标题截断加省略号")

err = fd._one_line(job(status="error", error="HTTP Error 403"))
ok("[失败]" in err and "403" in err, "失败带原因")

print("— 大小格式化 —")
eq(fd._size(0), "", "0 当没有")
eq(fd._size(None), "", "None 当没有")
eq(fd._size(""), "", "空串当没有")
eq(fd._size(512), "512 B", "字节")
eq(fd._size(1536), "1.5 KB", "KB")
eq(fd._size(40 * 1024 ** 2), "40.0 MB", "MB")
eq(fd._size("1.2 MB/s"), "1.2 MB/s", "已经是人话就原样")

print("— 产物卡 —")
with tempfile.TemporaryDirectory() as d:
    real = Path(d) / "成片.mp4"
    real.write_bytes(b"x")
    got = fd._arts([{"status": "done", "file": str(real)},
                    {"status": "running", "file": str(real)},
                    {"status": "done", "file": str(Path(d) / "没有这个.mp4")},
                    {"status": "done", "file": ""}])
    eq(got, [str(real)], "只收「完成了 + 文件真在」的")
    dup = fd._arts([{"status": "done", "file": str(real)}] * 3)
    eq(len(dup), 1, "同一个文件不报两次")

print("— 参数守卫 —")
for bad_args, what in (
    ({"urls": ""}, "空链接"),
    ({"urls": "   \n  "}, "全是空白"),
    ({}, "什么都没给"),
):
    try:
        fd.t_add_download(bad_args)
    except ValueError:
        ok(True, f"{what}报 ValueError")
    except Exception as e:               # noqa: BLE001
        ok(False, f"{what}报的是 {type(e).__name__}，该是 ValueError")

for bad_args, what in (
    ({"id": "", "action": "pause"}, "没给 id"),
    ({"id": "x", "action": "delete"}, "action 写错"),
    ({"id": "x", "action": ""}, "action 空的"),
):
    try:
        fd.t_job_action(bad_args)
    except ValueError:
        ok(True, f"{what}报 ValueError")
    except Exception as e:               # noqa: BLE001
        ok(False, f"{what}报的是 {type(e).__name__}")

try:
    fd.t_analyze_link({})
except ValueError:
    ok(True, "没给链接报 ValueError")
try:
    fd.t_list_model_files({"repo": ""})
except ValueError:
    ok(True, "没给仓库名报 ValueError")

print("— 请求拼装 —")
seen = {}


def fake_req(path, query=None, body=None, timeout=30):
    seen.update(path=path, query=query, body=body, timeout=timeout)
    return {"ok": True}


real_req = fd._req
fd._req = fake_req
try:
    fd._guard = lambda: ""                 # 别真去拉起服务
    fd.t_list_jobs({})
    eq(seen["path"], "/api/jobs", "list_jobs 打的是 /api/jobs")
    fd.t_job_action({"id": "abc", "action": "pause"})
    eq(seen["path"], "/api/pause", "pause 打的是 /api/pause")
    eq(seen["body"], {"id": "abc"}, "pause 把 id 放 body 里")
    fd.t_search_models({"query": "qwen", "limit": 5})
    eq(seen["path"], "/api/models/search", "搜索走模型仓库端点")
    eq(seen["query"]["gguf"], "1", "默认只看 GGUF")
    fd.t_add_download({"urls": "a\nb\n\nc", "wait": 0})
    eq(seen["body"]["urls"], ["a", "b", "c"], "换行切成三条（空行丢掉）")
finally:
    fd._req = real_req
    del fd._guard

print("— 端口跟随 —")
home = tempfile.mkdtemp(prefix="freedl-port-")
os.makedirs(os.path.join(home, "app"), exist_ok=True)
with open(os.path.join(home, "app", "config.json"), "w", encoding="utf-8") as f:
    json.dump({"port": 9999}, f)
eq(fd._port_of(home), 9999, "端口读 FreeDL 自己的 app/config.json（别在这边再存一份）")
os.environ["FREEDL_PORT"] = "8123"
eq(fd._port_of(home), 8123, "FREEDL_PORT 环境变量优先")
del os.environ["FREEDL_PORT"]
eq(fd._port_of(tempfile.mkdtemp(prefix="freedl-noconf-")), 8765,
   "读不到配置才回落到 8765")
bad = tempfile.mkdtemp(prefix="freedl-badconf-")
os.makedirs(os.path.join(bad, "app"), exist_ok=True)
with open(os.path.join(bad, "app", "config.json"), "w", encoding="utf-8") as f:
    f.write("{这不是 json")
eq(fd._port_of(bad), 8765, "配置写坏了也不炸，回落 8765")

print("— 灯 —")
ok(mcpcfg.probe_health({}) == "", "没配 health 就什么都不说")
ok(mcpcfg.probe_health({"health": ""}) == "", "空串也算没配")
ok("下载器没起" in mcpcfg.probe_health(
    {"health": {"url": "http://127.0.0.1:9/never", "label": "下载器"}}, 0.4),
   "连不上说「没起」，不抛")


class _H(http.server.BaseHTTPRequestHandler):
    code = 200

    def do_GET(self):
        self.send_response(self.code)
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"{}")

    def log_message(self, *_a):
        pass


srv = http.server.HTTPServer(("127.0.0.1", 0), _H)
threading.Thread(target=srv.serve_forever, daemon=True).start()
port = srv.server_address[1]
try:
    _H.code = 200
    eq(mcpcfg.probe_health({"health": {"url": f"http://127.0.0.1:{port}/x",
                                       "label": "下载器"}}, 2), "下载器在线", "通着就说在线")
    _H.code = 503
    t = mcpcfg.probe_health({"health": {"url": f"http://127.0.0.1:{port}/x",
                                        "label": "下载器"}}, 2)
    ok("在线" in t and "503" in t, f"有应答就是活着，把码带出来（{t}）")
    _H.code = 200
    cfgdir = tempfile.mkdtemp(prefix="freedl-lamp-")
    cfgpath = os.path.join(cfgdir, "config.json")
    with open(cfgpath, "w", encoding="utf-8") as f:
        json.dump({"port": port}, f)
    eq(mcpcfg.probe_health({"health": {"url": "http://127.0.0.1:{port}/x",
                                       "port_of": cfgpath,
                                       "label": "下载器"}}, 2),
       "下载器在线", "{port} 按对方 config.json 的端口填（灯跟着下载器走）")
    eq(mcpcfg.probe_health({"health": {"url": "http://127.0.0.1:{port}/x",
                                       "port_of": os.path.join(cfgdir, "没.json"),
                                       "label": "下载器"}}, 0.4), "",
       "读不到对方配置就闭嘴，不瞎报「没起」")
finally:
    srv.shutdown()

print("— 配置 —")
spec = {"command": "py.exe", "args": ["x.py"],
        "health": {"url": "http://127.0.0.1:8765/api/ping", "label": "下载器"}}
clean = mcpcfg.clean(spec)
ok("health" in clean, "clean() 不许把 health 吃掉（不然一保存灯就没了）")
eq(clean["health"]["label"], "下载器", "health 内容原样")
eq(mcpcfg.validate("freedl", mcpcfg.clean(spec)), "", "这份配置校验通过")

from ui.dialogs.mcp_manage import PRESETS                        # noqa: E402

ok("freedl" in PRESETS, "加了 freedl 预设")
pre = PRESETS["freedl"]["spec"]
eq(pre["mode"], "read", "默认只读")
for n in ("add_download", "job_action", "open_folder"):
    eq(pre["tool_modes"].get(n), "write", f"{n} 提到标准")
for n in ("search_models", "list_model_files", "analyze_link"):
    ok(n not in pre["tool_modes"], f"{n} 保持只读")
ok(pre["timeout"] >= 600, "超时够下完一个大文件")
ok(pre.get("health", {}).get("url", "").endswith("/api/ping"), "预设自带探活")

print("— 样式 —")
theme = (ROOT / "ui" / "theme.py").read_text(encoding="utf-8")
ok("#healthOn" in theme and "#healthOff" in theme, "灯的两档颜色都在")

print()
print(f"FreeDL 插头 {PASS}/{PASS + FAIL}" + ("" if not FAIL else f"（{FAIL} 条没过）"))
sys.exit(0 if not FAIL else 1)
