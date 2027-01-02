"""手机端的角色档与本机启动器：接口通不通、白名单拦不拦、页面有没有这两个口子。

不真跑一轮对话，也不真起模型——角色只验「写进会话/配置、新会话继承、切会话跟上」，
启动器只验「清单外的路径一律拒绝」（这条是安全边界：fire 等于在这台电脑上执行程序，
手机端 token 只防随手连）和「清单内路径不存在时说清楚」。
"""
import json
import shutil
import sys
import urllib.error
import urllib.parse
import http.cookiejar
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import attach, personas, tools
from core.infra import config, store
from core.phone import PhoneServer, RemoteAgent                  # noqa: E402

checks = []
PORT = 8797


def check(name, ok, detail=""):
    checks.append(bool(ok))
    print(("  OK  " if ok else "  FAIL") + f" {name}" + (f" — {detail}" if detail else ""))


def _get(base, path, token=""):
    url = base + path
    if token:
        url += ("&" if "?" in path else "?") + "token=" + urllib.parse.quote(token)
    return urllib.request.urlopen(url, timeout=8)


def _open_page(base, token):
    """像手机浏览器那样走一遍：带票进首页 → 跟着 302 → cookie 落进罐子。

    S7b-4 之后 `/?token=` 只是**入场券**：直接 urlopen 会跟到不带票的 `/` 然后 401。
    """
    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
    return opener.open(base + "/?token=" + urllib.parse.quote(token), timeout=8)


def _post(base, path, body, token):
    """返回 (状态码, JSON)；HTTPError 也当正常应答读，方便断言 4xx。"""
    req = urllib.request.Request(
        base + path + "?token=" + urllib.parse.quote(token),
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"}, method="POST")
    try:
        r = urllib.request.urlopen(req, timeout=8)
        return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode("utf-8"))


def main():
    work = ROOT / "data" / "phone-role-test"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)

    cfg = config.load()
    config.DATA_DIR = work            # 会话库指到临时库，别碰真实 data/sessions
    cfg["work_dir"] = str(work)
    cfg["access"] = "full"
    cfg["persona"] = "general"
    gone = str(work / "不存在.bat")
    no_probe = str(work / "另一个.vbs")
    cfg["launchers"] = [
        {"label": "测试启动器", "path": gone, "probe": "http://127.0.0.1:9/v1"},
        {"label": "没配探活", "path": no_probe},
    ]
    cfg["phone"] = {"enabled": True, "host": "127.0.0.1", "port": PORT,
                    "token": "role-token"}
    attach.DIR = work / "attachments"
    tools.configure(cfg)
    tools.load_all()
    config.save = lambda _cfg: None   # 打桩：这一轮别写真实 config.json

    # ── 1. 角色的读写与继承 ────────────────────────────────
    print("1. 角色：默认 / 切档 / 继承 / 随会话走")
    remote = RemoteAgent(cfg)
    check("默认是通用助理", remote.persona() == personas.DEFAULT, remote.persona())

    remote._agent.add_user("随便一句", None)
    remote.set_persona("engineer")
    check("切档写进会话", remote._agent.session.persona == "engineer",
          remote._agent.session.persona)
    check("切档写进全局配置", cfg.get("persona") == "engineer", str(cfg.get("persona")))
    check("读回来是这一档", remote.persona() == "engineer", remote.persona())

    try:
        remote.set_persona("乱写一档")
        check("不认识的档被拒", False)
    except ValueError as e:
        check("不认识的档被拒", "没有这一档" in str(e), str(e))
    check("拒绝后档位没变", remote.persona() == "engineer", remote.persona())

    remote._save_session()
    sid = remote._agent.session.id
    check("角色随会话落盘", store.load(sid).persona == "engineer",
          store.load(sid).persona)

    remote.set_persona("project")
    remote.new_session()
    check("新会话继承全局那一档", remote._agent.session.persona == "project",
          remote._agent.session.persona)
    check("新会话是另一条", remote._agent.session.id != sid)

    # 老会话（没存过角色）载进来要按全局补齐
    remote._agent.session.persona = "research"      # 会话优先于全局
    check("会话里的档压过全局", remote.persona() == "research", remote.persona())
    remote._agent.session.persona = ""
    check("会话没记就跟全局", remote.persona() == "project", remote.persona())

    # ── 2. HTTP 层 ─────────────────────────────────────────
    print("2. HTTP：/api/state 带角色、/api/persona 能改")
    ps = PhoneServer(cfg)
    ps.remote = remote
    ps.start()
    base = f"http://127.0.0.1:{PORT}"
    token = ps.token
    try:
        st, _ = _post(base, "/api/persona", {"key": "office"}, token)
        state = json.loads(_get(base, "/api/state", token).read().decode("utf-8"))
        check("切角色 200", st == 200, str(st))
        check("状态里角色是办公专家",
              (state.get("settings") or {}).get("persona") == "office",
              str((state.get("settings") or {}).get("persona")))
        got = state.get("personas") or []
        check("状态里带五档候选", len(got) == len(personas.keys()),
              str([g.get("key") for g in got]))
        check("候选带名字与一句话说明",
              all(g.get("key") and g.get("name") and "hint" in g for g in got), str(got[:2]))
        check("候选顺序与桌面一致",
              [g.get("key") for g in got] == list(personas.keys()), str([g.get("key") for g in got]))

        st, j = _post(base, "/api/persona", {"key": "nope"}, token)
        check("乱传档位回 400 且不静默改成默认", st == 400 and not j.get("ok"), str((st, j)))

        st, j = _post(base, "/api/persona", {"key": "office"}, token)
        check("改名接口回名字", st == 200 and j.get("name") == "办公专家", str((st, j)))

        # ── 3. 启动器清单与白名单 ─────────────────────────────
        print("3. 启动器：清单、探活、白名单")
        la = json.loads(_get(base, "/api/launchers", token).read().decode("utf-8"))
        items = la.get("launchers") or []
        check("清单两条", len(items) == 2, str([i.get("label") for i in items]))
        check("清单带名字和路径", all(i.get("label") and i.get("path") for i in items), str(items))
        first = next((i for i in items if i["label"] == "测试启动器"), {})
        check("死端口探成没起", first.get("state") == "down", str(first))
        second = next((i for i in items if i["label"] == "没配探活"), {})
        check("没配探活给空状态", second.get("state") == "", str(second))

        st, j = _post(base, "/api/launcher/fire",
                      {"path": "C:\\Windows\\System32\\calc.exe"}, token)
        check("白名单外的路径被拒 400", st == 400 and not j.get("ok"), str((st, j)))
        check("拒绝理由说清是清单的事", "清单" in str(j.get("error")), str(j))

        st, j = _post(base, "/api/launcher/fire", {"path": ""}, token)
        check("空路径被拒 400", st == 400, str((st, j)))

        st, j = _post(base, "/api/launcher/fire", {"path": gone}, token)
        check("清单内但文件不在 → 409", st == 409 and "找不到" in str(j.get("error")),
              str((st, j)))

        # ── 4. 页面钩子 ──────────────────────────────────────
        print("4. 页面：角色胶囊 / 引擎那节")
        # 首页走真实入口：票换 cookie 再 302 到 /v2（S9-8c 起 `/` 也落到同一张页）
        idx = _open_page(base, token).read().decode("utf-8")
        # v2 是「骨架 + js」，胶囊的行为在外链脚本里
        appjs = (ROOT / "core" / "phone" / "static" / "v2" / "js"
                 / "app.js").read_text(encoding="utf-8")
        for mark in ('id="chipRole"', 'id="chipRoleV"'):
            check(f"首页有角色胶囊 {mark}", mark in idx, mark)
        for mark in ("chipPersona", "/api/persona", "通用助理"):
            check(f"app.js 含角色钩子 {mark}", mark in appjs, mark)
        for mark in ('id="engList"', 'id="engFetch"', "这台电脑的引擎"):
            check(f"首页有引擎那节 {mark}", mark in idx, mark)
        for mark in ("launcherDo", '"/api/launcher/" + what', "loadEnginePage"):
            check(f"app.js 含引擎钩子 {mark}", mark in appjs, mark)

        # ── 5. 切会话时角色跟着回 ─────────────────────────────
        print("5. 切会话：角色跟着会话走，应答里带回来")
        remote.set_persona("general")      # A：通用助理
        remote._agent.add_user("A 的问题", None)   # 空会话不落盘，得先有一句
        remote._save_session()
        sidA = remote._agent.session.id
        remote.new_session()               # B：新开一条再切研发工程师
        remote._agent.add_user("B 的问题", None)
        remote.set_persona("engineer")
        remote._save_session()
        st, j = _post(base, "/api/session/load", {"sid": sidA}, token)
        check("切回 A 时应答带回 A 的档", st == 200 and j.get("persona") == "general",
              str((st, j.get("persona"))))
        check("切回后 remote 那边也是 A 的档", remote.persona() == "general",
              remote.persona())

        st, j = _post(base, "/api/new-session", {}, token)
        check("新会话按全局那一档（engineer）开", st == 200 and j.get("persona") == "engineer",
              str((st, j.get("persona"))))
    finally:
        ps.stop()
        shutil.rmtree(work, ignore_errors=True)

    ok = all(checks)
    print(f"\n{'全绿' if ok else '有红'}：{sum(checks)}/{len(checks)}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
