"""手机端「这台电脑」页（#68）：点进来不再是空页，且 Qwen4 不再从出厂值里长出来。

这一页以前只有一行 `provider · model`，而一级页那行写的是
「在线状态 · 内存 / 显卡 · 当前 provider」——承诺了四样、给了半行。这里验：

  · `/api/engine.host` 现读这台机器：主机名 / 系统 / CPU 线程 / 内存 / 磁盘 /
    开机时长 / 壳版本 / 工作目录；采不到的就少那几个键，绝不补 0；
  · 系统名不能是 `platform.platform()` 那个「Windows 11 说成 Windows-10」；
  · 「关闭」亮不亮与 `launchers.close()` 同口径：账上没有它、但端口有人听着，
    也算能关——llama-server 常常是桌面上手动开的；
  · 页面五张卡 + 看状态钮都在，脚本进页才拉、且不跟 state 一起刷；
  · 出厂 DEFAULTS 里一个 `qwen4` 都不许有（用户要求「从底层删掉」）。
"""
import json
import shutil
import sys
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import threading

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import attach, tools
from core.infra import config
from core.phone import PhoneServer, RemoteAgent                  # noqa: E402

checks = []
PORT = 8793
PROBE_PORT = 8794


def check(name, ok, detail=""):
    checks.append(bool(ok))
    print(("  OK  " if ok else "  FAIL") + f" {name}" + (f" — {detail}" if detail else ""))


def _get(base, path, token=""):
    url = base + path
    if token:
        url += ("&" if "?" in path else "?") + "token=" + urllib.parse.quote(token)
    return urllib.request.urlopen(url, timeout=8)


class _Quiet(BaseHTTPRequestHandler):
    def do_GET(self):                                # noqa: N802  测试用探活靶子
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(b'{"data":[]}')

    def log_message(self, *_a):                       # silent-ok: 测试靶子不刷屏
        pass


def main():
    work = ROOT / "data" / "phone-host-test"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)

    cfg = config.load()
    config.DATA_DIR = work
    cfg["work_dir"] = str(work)
    cfg["access"] = "standard"
    cfg["provider"] = "local"
    cfg["providers"] = {"local": {"label": "本地 llama.cpp",
                                  "base_url": "http://127.0.0.1:8686/v1",
                                  "model": "qwen3-4b", "models": ["qwen3-4b"]}}
    dead = str(work / "不存在.vbs")
    # 一条死的（端口没人听）、一条活的（本测试自己开一个口子当靶子）
    cfg["launchers"] = [
        {"label": "死引擎", "path": dead, "probe": "http://127.0.0.1:9/v1"},
        {"label": "活引擎", "path": dead, "probe": f"http://127.0.0.1:{PROBE_PORT}/v1",
         "cold": 8},
    ]
    cfg["phone"] = {"enabled": True, "host": "127.0.0.1", "port": PORT,
                    "token": "host-token"}
    attach.DIR = work / "attachments"
    tools.configure(cfg)
    tools.load_all()
    config.save = lambda _cfg: None

    target = ThreadingHTTPServer(("127.0.0.1", PROBE_PORT), _Quiet)
    threading.Thread(target=target.serve_forever, daemon=True).start()

    remote = RemoteAgent(cfg)
    ps = PhoneServer(cfg)
    ps.remote = remote
    ps.start()
    base = f"http://127.0.0.1:{PORT}"
    token = ps.token
    try:
        print("1. host 段：现读这台机器")
        eng = json.loads(_get(base, "/api/engine", token).read().decode("utf-8"))
        h = eng.get("host") or {}
        check("回执里有 host", bool(h), str(list(eng.keys())))
        for k in ("name", "os", "cpu_cores", "mem_total", "mem_used", "disk_free",
                  "uptime", "version", "work_dir"):
            check(f"host 有 {k}", k in h, str(sorted(h.keys())))
        check("主机名不是空串", bool(h.get("name")), str(h.get("name")))
        check("系统名是能对上号的（不写 Windows-10 糊过去）",
              bool(h.get("os")) and "Windows" in str(h.get("os")), str(h.get("os")))
        check("内存已用不超过总量",
              0 <= int(h.get("mem_used") or 0) <= int(h.get("mem_total") or 0),
              f"{h.get('mem_used')}/{h.get('mem_total')}")
        check("磁盘空闲不超过总量",
              0 <= int(h.get("disk_free") or 0) <= int(h.get("disk_total") or 0),
              f"{h.get('disk_free')}/{h.get('disk_total')}")
        check("开机时长是正数", int(h.get("uptime") or 0) > 0, str(h.get("uptime")))
        check("版本就是 config.APP_VERSION", h.get("version") == config.APP_VERSION,
              str((h.get("version"), config.APP_VERSION)))
        check("工作目录就是这台壳的工作目录", h.get("work_dir") == cfg["work_dir"],
              str(h.get("work_dir")))

        print("2. 引擎「关闭」口径 = close() 的口径")
        dl = {i.get("label"): i for i in eng.get("engines") or []}
        check("死端口那条不给关", dl.get("死引擎", {}).get("canClose") is False, str(dl.get("死引擎")))
        check("端口有人听着的那条能关（账上没有也认）",
              dl.get("活引擎", {}).get("canClose") is True, str(dl.get("活引擎")))
        check("活的那条探成在跑", dl.get("活引擎", {}).get("state") == "ok", str(dl.get("活引擎")))
        # 冷启秒数能一条一条写：4B 的小模型三四秒就上来，写死「约 20 秒」显得像卡死
        check("自己写了 cold 就按它的来", dl.get("活引擎", {}).get("cold") == 8,
              str(dl.get("活引擎", {}).get("cold")))
        check("没写的仍按老规矩猜（20 秒）", dl.get("死引擎", {}).get("cold") == 20,
              str(dl.get("死引擎", {}).get("cold")))

        print("3. 页面与脚本挂点")
        page = (ROOT / "core/phone/static/v2/index.html").read_text(encoding="utf-8")
        js = (ROOT / "core/phone/static/v2/js/app.js").read_text(encoding="utf-8")
        for pid, what in (("hostNote", "谁"), ("hostCalc", "算力"), ("gpuBox2", "显卡"),
                          ("hostUsing", "在用什么"), ("hostShell", "这个壳"),
                          ("hostFetch", "看状态钮")):
            check(f"页面有 {what}（#{pid}）", f'id="{pid}"' in page)
        for fn, what in (("function paintHost", "画 host"), ("function loadHostPage", "拉 host"),
                         ("function bindHost", "绑钮"), ("function upText", "开机时长换成人话")):
            check(f"脚本有 {what}", fn in js)
        check("进这台电脑页才拉", 'view === "me-host"' in js and "loadHostPage(true)" in js)
        check("显卡块能复用（第二块 gpuBox2）", '"gpuBox2"' in js)
        check("读不到时不写 0，写「读不到」", "读不到" in js)

        print("3b. 长路径只短显示，不碰真名")
        check("有 shortName", "function shortName" in js)
        check("这台电脑页在用短名", "shortName(c.model)" in js)
        check("底栏胶囊也在用短名", "shortName(st.model)" in js)
        check("模型行用短名", "shortName(name)" in js)
        check("会扒掉 -00001-of-00002 这种分片尾巴", "-of-" in js)
        check("切模型仍回传真名（短名只给眼睛看）",
              "engSwitchModel(m)" in js and "API.post(\"/api/switch-model\", { model: name })" in js)

        print("4. 出厂值里不许再有 Qwen4")
        dump = json.dumps(config.DEFAULTS, ensure_ascii=False).lower()
        check("DEFAULTS 里没有 qwen4", "qwen4" not in dump,
              dump[dump.find("qwen4") - 60:dump.find("qwen4") + 60] if "qwen4" in dump else "")
        check("出厂 local 不预置模型名",
              not (config.DEFAULTS.get("providers", {}).get("local", {}).get("model") or ""),
              str(config.DEFAULTS.get("providers", {}).get("local", {}).get("model")))
    finally:
        ps.stop()
        target.shutdown()

    print()
    ok = sum(1 for c in checks if c)
    print(f"{ok}/{len(checks)} 通过")
    return 0 if ok == len(checks) else 1


if __name__ == "__main__":
    sys.exit(main())
