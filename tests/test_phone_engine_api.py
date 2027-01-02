"""手机端「引擎与模型」整页（#67）：/api/engine 这一趟给什么、页面有没有这三个口子。

只验接口口径与页面挂点，不真起模型、不真切模型（切模型那次会 409/400，正好验边界）：

  · `/api/engine` 一次给齐：显卡读数（可能为 null，绝不编 0）、引擎清单（与
    `/api/launchers` 同一份）、现在这家服务商与它登记的模型名；
  · 「现在用哪个模型」与 `/api/state.settings.model` 同源，不另算一遍；
  · 换模型仍走老端点 `/api/switch-model`，乱传名字回 400 且不改配置；
  · 页面：显卡条（gpuBox）、模型清单（engModelBox）、探活钮（engProbe）都在，
    app.js 真的打了 /api/engine 且模型行能点着切。
"""
import json
import shutil
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import attach, tools
from core.infra import config
from core.phone import PhoneServer, RemoteAgent                  # noqa: E402

checks = []
PORT = 8792


def check(name, ok, detail=""):
    checks.append(bool(ok))
    print(("  OK  " if ok else "  FAIL") + f" {name}" + (f" — {detail}" if detail else ""))


def _get(base, path, token=""):
    url = base + path
    if token:
        url += ("&" if "?" in path else "?") + "token=" + urllib.parse.quote(token)
    return urllib.request.urlopen(url, timeout=8)


def _post(base, path, body, token):
    req = urllib.request.Request(
        base + path + "?token=" + urllib.parse.quote(token),
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"}, method="POST")
    try:
        r = urllib.request.urlopen(req, timeout=8)
        return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode("utf-8"))


def _js_text() -> str:
    return (ROOT / "core/phone/static/v2/js/app.js").read_text(encoding="utf-8")


def _page_text() -> str:
    return (ROOT / "core/phone/static/v2/index.html").read_text(encoding="utf-8")


def main():
    work = ROOT / "data" / "phone-engine-test"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)

    cfg = config.load()
    config.DATA_DIR = work
    cfg["work_dir"] = str(work)
    cfg["access"] = "standard"
    cfg["provider"] = "strata"
    cfg["providers"] = {"strata": {"label": "Strata 本机", "base_url": "http://127.0.0.1:9/v1",
                                   "model": "qwen4-35b-a3b-balanced",
                                   "models": ["qwen4-35b-a3b-balanced",
                                              "qwen4-35b-a3b-compact"]}}
    gone = str(work / "不存在.vbs")
    cfg["launchers"] = [{"label": "测试引擎", "path": gone, "probe": "http://127.0.0.1:9/v1"}]
    cfg["phone"] = {"enabled": True, "host": "127.0.0.1", "port": PORT,
                    "token": "engine-token"}
    attach.DIR = work / "attachments"
    tools.configure(cfg)
    tools.load_all()
    config.save = lambda _cfg: None

    remote = RemoteAgent(cfg)
    ps = PhoneServer(cfg)
    ps.remote = remote
    ps.start()
    base = f"http://127.0.0.1:{PORT}"
    token = ps.token
    try:
        print("1. /api/engine 一次给齐三块")
        eng = json.loads(_get(base, "/api/engine", token).read().decode("utf-8"))
        for k in ("gpu", "engines", "provider", "label", "model", "models",
                  "providers", "base_url"):
            check(f"回执有 {k}", k in eng, str(list(eng.keys()))[:80])

        st = json.loads(_get(base, "/api/state", token).read().decode("utf-8"))
        cur = st.get("settings") or {}
        check("provider 与 /api/state 同源",
              eng.get("provider") == cur.get("provider"), str((eng.get("provider"), cur.get("provider"))))
        check("model 与 /api/state 同源",
              eng.get("model") == cur.get("model"), str((eng.get("model"), cur.get("model"))))
        check("模型清单就是这家登记的",
              eng.get("models") == ["qwen4-35b-a3b-balanced", "qwen4-35b-a3b-compact"],
              str(eng.get("models")))
        check("服务商卡片带 label 与在用标记",
              bool((eng.get("providers") or [{}])[0].get("label"))
              and any(p.get("active") for p in eng.get("providers") or []),
              str(eng.get("providers")))

        print("2. 引擎清单与 /api/launchers 同一份")
        la = json.loads(_get(base, "/api/launchers", token).read().decode("utf-8"))
        a = [(i.get("label"), i.get("state")) for i in eng.get("engines") or []]
        b = [(i.get("label"), i.get("state")) for i in la.get("launchers") or []]
        check("两条口径完全一致", a == b, str((a, b)))
        check("死端口探成没起", a and a[0][1] == "down", str(a))

        print("3. 显卡：查得到就给真数，查不到就 null（不编 0）")
        g = eng.get("gpu")
        if g is None:
            check("这台确实问不到显存（回 null）", True, "nvidia-smi 不在或没卡")
        else:
            check("字段齐", all(k in g for k in
                              ("name", "used_mb", "total_mb", "free_mb", "percent", "load", "temp")),
                  str(sorted(g.keys())))
            check("已用不超过总量", 0 <= int(g.get("used_mb") or 0) <= int(g.get("total_mb") or 0),
                  f"{g.get('used_mb')}/{g.get('total_mb')}")
            check("空着 = 总量 − 已用",
                  int(g.get("free_mb") or 0) == max(int(g.get("total_mb") or 0)
                                                     - int(g.get("used_mb") or 0), 0), str(g))
            if int(g.get("total_mb") or 0):
                want = int(round(int(g["used_mb"]) * 100 / int(g["total_mb"])))
                check("百分比按已用/总量算", int(g.get("percent") or 0) == want, str(g))

        print("4. 换模型仍走老端点，边界不松")
        code, j = _post(base, "/api/switch-model", {"model": "根本不存在的模型"}, token)
        check("乱传模型名回 400", code == 400 and not j.get("ok"), str((code, j)))
        check("拒绝后配置里没被写成乱名",
              (cfg.get("providers") or {}).get("strata", {}).get("model")
              != "根本不存在的模型", str(cfg.get("providers")))
        code, j = _post(base, "/api/switch-model", {"model": "qwen4-35b-a3b-compact"}, token)
        check("清单内的能切（跑着时后端挡 409 也算按规矩回）", code in (200, 409), str((code, j)))

        print("5. 页面与脚本的挂点")
        js = _js_text()
        page = _page_text()
        check("页面有显卡块", 'id="gpuBox"' in page)
        check("页面有模型块", 'id="engModelBox"' in page)
        check("页面有探活钮", 'id="engProbe"' in page)
        check("引擎清单与看状态还在（老测试认）",
              'id="engList"' in page and 'id="engFetch"' in page)
        check("脚本打 /api/engine", '"/api/engine"' in js)
        check("脚本仍走 /api/launchers（老口径）", '"/api/launchers"' in js)
        check("换模型走 /api/switch-model", '"/api/switch-model"' in js)
        check("探活走 /api/models/probe", '"/api/models/probe"' in js)
        check("问不到显存时说的是「问不到」而不是 0",
              "问不到显存" in js and "没独显" in js)
        check("显卡块没读之前有占位话，不显示 0%",
              'id="gpuBox"' in page and "读一眼" in page)
        check("进引擎页才拉这一页", 'view === "me-engine"' in js and "loadEnginePage(true)" in js)
        check("起了/关了引擎之后整页重画（显存跟着变）"
              , "await loadEnginePage(true);" in js)
    finally:
        ps.stop()

    # #78：换档改的是引擎自己的 params.json——不再有 var\strata\tier.txt 那份第二真相
    import tempfile
    from core.phone.server import _apply_engine_tier
    tmp = Path(tempfile.mkdtemp(prefix="engtier-"))
    try:
        want = tmp / "engines" / "strata" / "params.json"
        want.parent.mkdir(parents=True)
        want.write_text('{"context": 16384, "mtp": "off"}', encoding="utf-8")
        where = _apply_engine_tier(tmp, "inkling-2-mini", "SQ-10")
        saved = json.loads(where.read_text(encoding="utf-8"))
        check("换档写进 engines/strata/params.json", where == want, str(where))
        check("家族与档位落盘，已经存过的其它参数不被抹掉",
              saved.get("family") == "inkling-2-mini" and saved.get("model") == "SQ-10"
              and saved.get("context") == 16384 and saved.get("mtp") == "off", str(saved))
        check("不再生成 var/strata/tier.txt 那份第二真相",
              not (tmp / "var").exists(), str(tmp / "var"))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print()
    ok = sum(1 for c in checks if c)
    print(f"{ok}/{len(checks)} 通过")
    return 0 if ok == len(checks) else 1


if __name__ == "__main__":
    sys.exit(main())
