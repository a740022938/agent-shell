"""启动器：能起，也得能关。

三条边界，别的都不验：
  1. 起了要记下「这次新冒出来的进程」——不然没处关；
  2. 关闭要真的把那条进程连子树收走（.bat 里挂着 ping，进程表上看得见）；
  3. 没记录的不许乱杀（从桌面手动开的，宁可说关不了）。

不碰真实 config.json、不碰真实启动器：临时目录里自己写一个 .bat。
"""
import json
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import http.cookiejar
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import attach, launchers, tools
from core.infra import config
from core.phone import PhoneServer, RemoteAgent  # noqa: E402

checks = []
PORT = 8793


def check(name, ok, detail=""):
    checks.append(bool(ok))
    print(("  OK  " if ok else "  FAIL") + f" {name}" + (f" — {detail}" if detail else ""))


def _get(base, path, token=""):
    url = base + path
    if token:
        url += ("&" if "?" in path else "?") + "token=" + urllib.parse.quote(token)
    return urllib.request.urlopen(url, timeout=20)


def _open_page(base, token):
    """像手机浏览器那样走一遍：带票进首页 → 跟着 302 → cookie 落进罐子。

    S7b-4 之后 `/?token=` 只是**入场券**：直接 urlopen 会跟到不带票的 `/` 然后 401。
    """
    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
    return opener.open(base + "/?token=" + urllib.parse.quote(token), timeout=8)


def _post(base, path, body, token):
    req = urllib.request.Request(
        base + path + "?token=" + urllib.parse.quote(token),
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"}, method="POST")
    try:
        r = urllib.request.urlopen(req, timeout=30)
        return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode("utf-8"))


def main():
    kids = []                  # 3b 起的那几个假服务，收尾时兜底清掉
    work = ROOT / "data" / "phone-launch-close-test"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)

    cfg = config.load()
    config.DATA_DIR = work            # 会话库指到临时库
    cfg["work_dir"] = str(work)
    cfg["access"] = "full"
    cfg.pop("launcher_pids", None)     # 不受真实配置里残留的记录影响

    bat = work / "挂着.bat"
    bat.write_text("@echo off\r\nping -n 60 127.0.0.1 >nul\r\n", encoding="utf-8")
    lazy = work / "慢档.bat"          # 起得来但端口上没有东西，用来验「正在起」
    lazy.write_text("@echo off\r\nexit\r\n", encoding="utf-8")
    cfg["launchers"] = [
        {"label": "挂着", "path": str(bat)},                     # 没配探活
        {"label": "不在", "path": str(work / "不存在.bat")},
        {"label": "慢档", "path": str(lazy),
         "probe": "http://127.0.0.1:8791/v1"},                  # 空端口：起完也不应答
    ]
    cfg["phone"] = {"enabled": True, "host": "127.0.0.1", "port": PORT,
                    "token": "close-token"}
    attach.DIR = work / "attachments"
    tools.configure(cfg)
    tools.load_all()
    config.save = lambda _cfg: None    # 打桩：别写真实 config.json

    # ── 1. 起：记到进程 ──────────────────────────────────
    print("1. 启动：记下这次新冒出来的进程")
    check("起之前没记录", launchers.recorded_pids(cfg, str(bat)) == [])
    ok, msg, pids = launchers.fire_tracked(cfg, str(bat))
    check("起了", ok, msg)
    check("记到了进程", bool(pids) and launchers.recorded_pids(cfg, str(bat)) == pids,
          str(pids))
    table = launchers._proc_table()
    check("记的 pid 有真名且在跑",
          bool(pids) and any((table.get(p) or "") for p in pids),
          str([(p, table.get(p)) for p in pids]))

    # ── 2. 关：连子树收走 ────────────────────────────────
    print("2. 关闭：收走进程，清掉记录")
    ok, msg = launchers.close(cfg, str(bat))
    check("关掉了", ok, msg)
    time.sleep(1.0)
    left = launchers._proc_table()
    check("真的没了", not any(p in left for p in pids),
          str([(p, left.get(p)) for p in pids]))
    check("记录清了", launchers.recorded_pids(cfg, str(bat)) == [])

    # ── 3. 没记录不乱杀 ──────────────────────────────────
    print("3. 没记录：不猜、不乱杀")
    ok, msg = launchers.close(cfg, str(bat))
    check("没探活就说找不到它是谁", (not ok) and "没记到它起的进程" in msg, msg)
    ok, msg = launchers.close(cfg, str(bat), probe="http://127.0.0.1:8791/v1")
    check("端口空着就说本来没跑", (not ok) and "本来就没在跑" in msg, msg)
    ok, msg = launchers.close(cfg, str(bat), probe="http://10.0.0.5:8080/v1")
    check("别人的端口不认", (not ok) and "没配探活地址" in msg, msg)

    # ── 3b. 配了探活、账上没有：按端口找 ─────────────────
    # 现场：启动器从桌面开的，手机端点「关闭」——文档里没记，但服务就在那个端口上。
    print("3b. 没账但端口在听：按端口找准并关掉")
    port = 8792
    kid = subprocess.Popen([sys.executable, "-c",
                            "import socket,time;"
                            f"s=socket.socket();s.setsockopt(socket.SOL_SOCKET,"
                            f"socket.SO_REUSEADDR,1);s.bind(('127.0.0.1',{port}));"
                            "s.listen(5);time.sleep(120)"])
    time.sleep(1.5)
    ok, msg = launchers.close(cfg, str(bat), probe=f"http://127.0.0.1:{port}/v1")
    check("按端口关掉", ok and str(port) in msg, msg)
    time.sleep(0.8)
    check("那个进程真退了", kid.poll() is not None, str(kid.poll()))
    kids.append(kid)

    # ── 3e. 账上记的进程死了，但端口上还有人在听 ─────────────
    # 现场踩过：记账抓的是启动器那层（cmd/ping/tasklist），不是真正干活的 llama-server；
    # 那些壳进程退了，账就「全是死的」，可模型还在端口上跑。这种时候得再按端口找一遍。
    print("3e. 记账进程全死但端口在听：仍按端口关掉，别说「已经不在跑了」")
    port2 = 8794
    # 账上塞一条死记录（pid 不存在）——模拟「记了壳、壳已退、引擎还活着」的现场
    cfg["launcher_pids"] = {launchers.launch_key(str(bat)): [
        {"pid": 999999, "name": "conhost.exe"}]}
    kid2 = subprocess.Popen([sys.executable, "-c",
                             "import socket,time;"
                             f"s=socket.socket();s.setsockopt(socket.SOL_SOCKET,"
                             f"socket.SO_REUSEADDR,1);s.bind(('127.0.0.1',{port2}));"
                             "s.listen(5);time.sleep(120)"])
    time.sleep(1.5)
    ok, msg = launchers.close(cfg, str(bat), probe=f"http://127.0.0.1:{port2}/v1")
    check("账死了仍按端口关掉", ok and str(port2) in msg, msg)
    time.sleep(0.8)
    check("端口上的进程真退了", kid2.poll() is not None, str(kid2.poll()))
    kids.append(kid2)
    # 没端口可关、账又全是死的，才照实说「已经不在跑了」（账死 + 端口空 = 真的没在跑）
    cfg["launcher_pids"] = {launchers.launch_key(str(bat)): [
        {"pid": 999999, "name": "conhost.exe"}]}
    ok, msg = launchers.close(cfg, str(bat), probe="http://127.0.0.1:8791/v1")
    check("账死 + 端口空 → 照实说已经不在跑", ok and "已经不在跑了" in msg, msg)

    # ── 3d. 杀完给几拍宽限 ───────────────────────────────
    # 现场踩过：taskkill 已经把进程干掉了，但进程表晚一拍才更新，立刻复查就报
    # 「端口 8686 上还有 1 个没关掉（可能要管理员权限）」——明明端口已经空了。
    print("3d. 宽限：进程正在退的时候别误报「关不掉」")
    ticks = {"n": 0}

    def slow_look():
        ticks["n"] += 1
        return {4242: "llama-server.exe"} if ticks["n"] <= 2 else {}

    left = launchers._wait_gone(slow_look, [4242], budget=2.0, step=0.05)
    check("前两拍还在、第三拍走了 → 算关掉", left == [], str(left))
    check("确实等了几拍", ticks["n"] >= 3, str(ticks["n"]))
    left = launchers._wait_gone(lambda: {4242: "x"}, [4242], budget=0.3, step=0.05)
    check("一直不退就老实报还活着", left == [4242], str(left))

    # ── 3c. 同一个端口上跑的是哪一档 ───────────────────
    # 两条启动器共用一个 8686（本机只该跑一个模型），光看端口通不通分不出来。
    print("3c. expect：端点通着，但跑的不是我这条")
    import http.server
    import threading

    class _H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):                                    # noqa: N802
            body = ('{"data":[{"id":"Qwen4-35B-A3B-Uncensored-AD-IQ2_XS.gguf"}]}'
                    if self.path.endswith("/models") else '{"status":"ok"}')
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body.encode("utf-8"))

        def log_message(self, *a):                           # 测试里别刷屏
            pass

    web = http.server.ThreadingHTTPServer(("127.0.0.1", 8790), _H)
    threading.Thread(target=web.serve_forever, daemon=True).start()
    try:
        k, _t = launchers.probe("http://127.0.0.1:8790/v1", "IQ2_XS")
        check("expect 对得上 → 在线", k == "ok", k)
        k, t = launchers.probe("http://127.0.0.1:8790/v1", "Q4_K_M")
        check("expect 对不上 → 别的档", k == "other" and "Q4_K_M" in t, (k, t))
        k, _t = launchers.probe("http://127.0.0.1:8790/v1", "")
        check("不配 expect 就不判是哪档", k == "ok", k)
        ent = launchers.entries({"launchers": [
            {"label": "A", "path": "x.bat", "probe": "http://127.0.0.1:8790/v1",
             "expect": "IQ2_XS"}]})
        check("entries 把 expect 带出来", ent and ent[0].get("expect") == "IQ2_XS", ent)
    finally:
        web.shutdown()

    # ── 4. HTTP 层 ───────────────────────────────────────
    print("4. HTTP：close 接口与 canClose 字段")
    ps = PhoneServer(cfg)
    ps.remote = RemoteAgent(cfg)
    ps.start()
    base = f"http://127.0.0.1:{PORT}"
    token = ps.token
    try:
        st, j = _post(base, "/api/launcher/close", {"path": ""}, token)
        check("空路径 400", st == 400 and not j.get("ok"), str((st, j)))
        st, j = _post(base, "/api/launcher/close",
                      {"path": "C:\\Windows\\System32\\calc.exe"}, token)
        check("清单外 400 且点明清单", st == 400 and "清单" in str(j.get("error")),
              str((st, j)))
        st, j = _post(base, "/api/launcher/close", {"path": str(bat)}, token)
        check("没记录 → 409 且不瞎杀",
              st == 409 and "没记到它起的进程" in str(j.get("error")),
              str((st, j)))

        st, j = _post(base, "/api/launcher/fire", {"path": str(bat)}, token)
        check("HTTP 起：回 ok 与 canClose", st == 200 and j.get("ok") and j.get("canClose"),
              str((st, j)))
        st, j = _post(base, "/api/launcher/close", {"path": str(bat)}, token)
        check("HTTP 关：回 ok 且 canClose 归零", st == 200 and j.get("ok")
              and j.get("canClose") is False, str((st, j)))

        la = json.loads(_get(base, "/api/launchers", token).read().decode("utf-8"))
        item = next(i for i in la["launchers"] if i["label"] == "挂着")
        check("清单里 canClose 是 false", item.get("canClose") is False, str(item))

        # ── 4b. 刚点过启动的窗口里，别说「没起」 ──────────────
        print("4b. 正在起：点了启动但端口还没通，得说「正在起」")
        launchers.clear_fire(str(lazy))
        st, j = _post(base, "/api/launcher/fire", {"path": str(lazy)}, token)
        check("起慢档：回 ok", st == 200 and j.get("ok"), str((st, j)))
        check("起完立刻的应答是「正在起」不是「没起」",
              j.get("state") == "loading" and "正在起，已" in str(j.get("detail")),
              str(j))
        la = json.loads(_get(base, "/api/launchers", token).read().decode("utf-8"))
        item = next(i for i in la["launchers"] if i["label"] == "慢档")
        check("别的客户端来问，也看得到「正在起」", item.get("state") == "loading", str(item))
        check("条目带 cold（冷启动预留秒数）", isinstance(item.get("cold"), int)
              and item["cold"] > 0, str(item.get("cold")))
        # 窗口过了就照实说没起（把时刻往前拨，不用真等）
        launchers.FIRED[launchers.launch_key(str(lazy))] -= 999
        la = json.loads(_get(base, "/api/launchers", token).read().decode("utf-8"))
        item = next(i for i in la["launchers"] if i["label"] == "慢档")
        check("窗口过了 → 回到「没起」", item.get("state") == "down", str(item))
        launchers.clear_fire(str(lazy))
        st, j = _post(base, "/api/launcher/fire", {"path": str(lazy)}, token)
        st, j = _post(base, "/api/launcher/close", {"path": str(lazy)}, token)
        la = json.loads(_get(base, "/api/launchers", token).read().decode("utf-8"))
        item = next(i for i in la["launchers"] if i["label"] == "慢档")
        check("关掉之后不再说「正在起」", item.get("state") == "down", str(item))

        # ── 5. 页面钩子 ──────────────────────────────────
        print("5. 页面：关闭按钮 / 起没起好（v2 口径）")
        # 首页走真实入口：票换 cookie 再 302 到 /v2（S9-8c 起 `/` 也落到同一张页）
        idx = _open_page(base, token).read().decode("utf-8")
        # v2 的胶囊与卡片行为在外链脚本里（老内联页 page.py 已于 S9-8c 下线）
        appjs = (ROOT / "core" / "phone" / "static" / "v2" / "js"
                 / "app.js").read_text(encoding="utf-8")
        for mark in ('id="engList"', 'id="engFetch"'):
            check(f"首页有引擎卡 {mark}", mark in idx, mark)
        for mark in ('launcherDo("close"', '"/api/launcher/" + what', "it.canClose",
                     "shut.disabled = !it.canClose"):
            check(f"app.js 含关闭钩子 {mark}", mark in appjs, mark)
        for mark in ("ENG_TEXT", "loading:", "Number(it.cold)", "await loadEnginePage(true)"):
            check(f"app.js 含「起没起好」{mark}", mark in appjs, mark)
        check("点下去立刻改字并置灰", 'what === "fire" ? "起…" : "关…"' in appjs
              and "btn.disabled = true" in appjs)
        check("冷启动时长按后端给的 cold（没有写死档位）",
              "Number(it.cold)" in appjs and '"Q4_K_M" ? 60 :' not in appjs)
        # 会话搜索/按天分组已经补进 v2（#27 已修）：自己一套本地过滤，不是复制老页
        check("v2 有会话搜索（#27 已修）", "sessSearch" in idx and "sessSearch" in appjs)
        check("搜索是本地过滤，不回服务端",
              'qEl.addEventListener("input"' in appjs and '"/api/sessions"' not in appjs)
    finally:
        ps.stop()
        for k in kids:
            if k.poll() is None:
                k.kill()
        shutil.rmtree(work, ignore_errors=True)

    ok = all(checks)
    print(f"\n{'全绿' if ok else '有红'}：{sum(checks)}/{len(checks)}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
