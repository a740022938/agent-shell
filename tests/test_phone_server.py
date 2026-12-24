"""手机局域网接入层测试：鉴权、路由、事件订阅、闸门回送。

不真跑一轮对话（不连模型）：内核只构造不执行；HTTP 层验令牌、页面、
状态接口与闸门回送路由。真流式对话留真机验证。
"""
import base64
import json
import shutil
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import attach, config, tools, tts  # noqa: E402
from core.phone import PhoneServer, RemoteAgent  # noqa: E402

checks = []
PORT = 8799


def check(name, ok, detail=""):
    checks.append(bool(ok))
    print(("  OK  " if ok else "  FAIL") + f" {name}" + (f" — {detail}" if detail else ""))


def _get(base, path, token=""):
    url = base + path
    if token:
        url += ("&" if "?" in path else "?") + "token=" + urllib.parse.quote(token)
    return urllib.request.urlopen(url, timeout=5)


def _post(base, path, body, token):
    req = urllib.request.Request(
        base + path + "?token=" + urllib.parse.quote(token),
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"}, method="POST")
    return urllib.request.urlopen(req, timeout=5)


def main():
    work = ROOT / "data" / "phone-test"
    bak = ROOT / "data" / "phone-test-bak"
    shutil.rmtree(work, ignore_errors=True)
    shutil.rmtree(bak, ignore_errors=True)
    work.mkdir(parents=True)

    cfg = config.load()
    # 会话库/下载/产物都指到临时库，避免测试读写真实 data/sessions 与 config.json
    config.DATA_DIR = work
    cfg["work_dir"] = str(work)
    cfg["access"] = "full"
    cfg["phone"] = {"enabled": True, "host": "127.0.0.1", "port": PORT, "token": "test-token"}
    attach.DIR = work / "attachments"
    tools.configure(cfg)
    tools.load_all()

    # ── 远程会话：事件订阅 / 缓冲 ──────────────────────────
    print("1. 远程会话事件订阅")
    remote = RemoteAgent(cfg)
    check("初始空闲", remote.busy is False)
    check("初始会话为空", remote.history() == [])

    got = []
    hist = remote.subscribe(lambda ev: got.append(ev))
    check("订阅先回填历史（空）", hist == [])
    remote._on_event({"type": "status", "text": "你好"})
    remote._on_event({"type": "note", "text": "自检结论"})
    check("事件推给订阅者", len(got) == 2, str(got))
    check("缓冲可回看", len(remote.events_history()) == 2)
    remote.unsubscribe(lambda ev: got.append(ev))  # 没注册过，不报错
    remote._on_event({"type": "delta", "text": "x"})
    check("退订不影响已订阅者", len(got) == 3)

    try:
        remote.send("   ")
        check("空文本被拒", False)
    except ValueError as e:
        check("空文本被拒", "说点什么" in str(e), str(e))

    # ── HTTP 服务 ──────────────────────────────────────────
    print("2. HTTP 鉴权与路由")
    ps = PhoneServer(cfg)
    ps.remote = remote
    ps.start()
    base = f"http://127.0.0.1:{PORT}"
    token = ps.token

    # 无令牌 → 401，且返回可读 HTML 而不是 JSON 下载体
    try:
        _get(base, "/")
        check("无令牌被拒", False)
    except urllib.error.HTTPError as e:
        ct = e.headers.get("Content-Type", "")
        body = e.read().decode("utf-8")
        check("无令牌被拒 401", e.code == 401, str(e.code))
        check("401 返回 HTML 提示页", "text/html" in ct and "失效" in body, ct)

    # 错令牌 → 401
    try:
        _get(base, "/", token="wrong")
        check("错令牌被拒", False)
    except urllib.error.HTTPError as e:
        check("错令牌被拒 401", e.code == 401, str(e.code))

    # POST 无令牌同样回 HTML 提示页
    try:
        req = urllib.request.Request(base + "/api/chat", data=b"{}",
                                     headers={"Content-Type": "application/json"}, method="POST")
        urllib.request.urlopen(req, timeout=5)
        check("POST 无令牌被拒", False)
    except urllib.error.HTTPError as e:
        ct = e.headers.get("Content-Type", "")
        check("POST 401 也是 HTML", e.code == 401 and "text/html" in ct, ct)

    # 对令牌：首页
    r = _get(base, "/", token)
    html = r.read().decode("utf-8")
    check("首页 200 且含标题", r.status == 200 and "Agent 手机端" in html, str(r.status))

    # 状态接口
    r = _get(base, "/api/state", token)
    state = json.loads(r.read().decode("utf-8"))
    check("状态接口返回 busy/history", "busy" in state and "history" in state, str(state))

    # 二维码 PNG（装了 qrcode 才出图，缺库回 404）
    r = _get(base, "/qr", token)
    png = r.read()
    ctype = r.headers.get("Content-Type", "")
    check("二维码 /qr 返回 PNG", r.status == 200 and ctype.startswith("image/png")
          and png[:8] == b"\x89PNG\r\n\x1a\n", ctype)

    # 404
    try:
        _get(base, "/nope", token)
        check("未知路由 404", False)
    except urllib.error.HTTPError as e:
        check("未知路由 404", e.code == 404, str(e.code))

    # 闸门回送路由（不联网，只验通道通）
    r = _post(base, "/api/approval", {"call_id": "c1", "allow": True}, token)
    check("审批回送 200", r.status == 200)
    r = _post(base, "/api/answer", {"call_id": "c2", "picks": ["甲"]}, token)
    check("提问回送 200", r.status == 200)
    r = _post(base, "/api/grant", {"call_id": "c3", "allow": False}, token)
    check("授权回送 200", r.status == 200)

    # ── 运行时设置 / 停止 / 新会话（打桩落盘，不写真实 config.json）──
    print("2a. 停止、切换、思考开关与新会话")
    saved_save = config.save
    config.save = lambda _cfg: None

    def _post_body(path, body):
        req = urllib.request.Request(
            base + path + "?token=" + urllib.parse.quote(token),
            data=json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json"}, method="POST")
        try:
            rr = urllib.request.urlopen(req, timeout=5)
            return rr.status, json.loads(rr.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read().decode("utf-8"))

    st, j = _post_body("/api/stop", {})
    check("停止接口 200", st == 200 and j.get("ok"), str((st, j)))

    # ── 后端离线合成兜底（模型在才真合成，缺引擎回 409）──
    print("2a2. 后端 TTS 合成")
    if tts.available() == "":
        req = urllib.request.Request(
            base + "/api/tts?token=" + urllib.parse.quote(token),
            data=json.dumps({"text": "离线合成兜底测试。", "rate": "normal"}).encode("utf-8"),
            headers={"Content-Type": "application/json"}, method="POST")
        rr = urllib.request.urlopen(req, timeout=30)
        j = json.loads(rr.read().decode("utf-8"))
        check("后端合成 200 回音频 token", rr.status == 200 and j.get("ok") and j.get("file"), str(j))
        if j.get("file"):
            r = _get(base, "/file/" + j["file"], token)
            check("合成音频可下载且非空",
                  r.status == 200 and int(r.headers.get("Content-Length", 0)) > 0,
                  r.headers.get("Content-Type"))
    else:
        st, j = _post_body("/api/tts", {"text": "测试"})
        check("缺引擎 tts 回 409", st == 409, str((st, j)))

    st, j = _post_body("/api/switch-provider", {"name": "no-such"})
    check("非法服务商被拒 400", st == 400, str((st, j)))

    st, j = _post_body("/api/switch-provider", {"name": "deepseek"})
    check("切到 deepseek 200", st == 200 and j.get("ok") and j["settings"]["provider"] == "deepseek",
          str((st, j)))

    st, j = _post_body("/api/switch-model", {"model": "no-model"})
    check("非法模型被拒 400", st == 400, str((st, j)))

    ds_models = cfg["providers"]["deepseek"]["models"]
    st, j = _post_body("/api/switch-model", {"model": ds_models[0]})
    check("切模型 200 且回写", st == 200 and j.get("ok") and j["settings"]["model"] == ds_models[0],
          str((st, j)))

    st, j = _post_body("/api/thinking", {"value": "off"})
    check("思考关 200", st == 200 and cfg.get("ui", {}).get("thinking") is False, str((st, j)))
    st, j = _post_body("/api/thinking", {"value": "auto"})
    check("思考自动回写 auto", st == 200 and cfg.get("ui", {}).get("thinking") == "auto", str((st, j)))
    st, j = _post_body("/api/thinking", {"value": "on"})
    check("思考开 200", st == 200 and cfg.get("ui", {}).get("thinking") is True, str((st, j)))

    # ── 会话落盘与多会话（共享 data/sessions 临时库）──────────
    print("2c. 会话持久化 / 多会话切换与删除")
    remote._agent.add_user("会话A的问题", None)
    remote._agent.session.add_assistant("会话A的答复")
    remote._save_session()
    sidA = remote._agent.session.id

    remote.new_session()
    remote._agent.add_user("会话B的问题", None)
    remote._agent.session.add_assistant("会话B的答复")
    remote._save_session()
    sidB = remote._agent.session.id

    metas = remote.list_sessions()
    check("落盘两条会话", len(metas) >= 2, str([m["title"] for m in metas]))

    remote.load_session(sidA)
    histA = remote.history()
    check("切回 A 历史含其问答",
          any("会话A" in m.get("content", "") for m in histA), str(histA))

    remote.delete_session(sidA)
    check("删除后列表不再有 A", not any(m["id"] == sidA for m in remote.list_sessions()))
    remote.load_session(sidB)

    # ── 设置草稿保存：一次性校验应用，留空 Key 不覆盖 ──────────
    print("2d. 设置草稿保存与校验")
    cur = remote.current()
    good = {
        "provider": cur["provider"],
        "model": cur["model"],
        "base_url": cur["base_url"] or "http://127.0.0.1:8080/v1",
        "api_key": "",                       # 留空保持不变
        "temperature": 0.7,
        "request_timeout": 300,
        "thinking": "on",
    }
    st, j = _post_body("/api/settings/save", good)
    p = cfg["providers"][cur["provider"]]
    check("草稿保存 200 且回填", st == 200 and j.get("ok") and j["settings"]["thinking"] is True,
          str((st, j)))
    check("温度/超时写进草稿", p.get("temperature") == 0.7 and p.get("request_timeout") == 300,
          str((p.get("temperature"), p.get("request_timeout"))))

    st, j = _post_body("/api/settings/save", {**good, "provider": "no-such"})
    check("非法服务商被拒 400", st == 400, str((st, j)))
    st, j = _post_body("/api/settings/save", {**good, "base_url": ""})
    check("空接口地址被拒 400", st == 400, str((st, j)))
    st, j = _post_body("/api/settings/save", {**good, "model": ""})
    check("空模型被拒 400", st == 400, str((st, j)))

    # 造一条会话消息再开新对话，确认被清空
    remote._agent.add_user("临时一条", None)
    st, j = _post_body("/api/new-session", {})
    check("新对话 200 且清空历史", st == 200 and j.get("ok") and remote.history() == [],
          str((st, j, remote.history())))

    config.save = saved_save

    # 附件上传 / 产物回传 / 路径脱敏
    print("2b. 附件上传与产物回传")
    png = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk"
        "+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==")
    b64 = base64.b64encode(png).decode()

    r = _post(base, "/api/attach", {"files": [{"name": "t.png", "data": b64}]}, token)
    j = json.loads(r.read().decode())
    check("上传返回附件 id", j.get("ok") and len(j.get("images") or []) == 1, str(j))
    att_id = (j.get("images") or [""])[0]
    check("附件落盘在临时库", bool(attach.path_of(att_id)))

    r = _post(base, "/api/attach", {"files": [{"name": "x.exe", "data": b64}]}, token)
    j = json.loads(r.read().decode())
    check("非图片后缀被拒", j.get("images") == [], str(j))

    art = work / "out.png"
    art.write_bytes(png)
    tok = ps._register_file(art)
    check("放行根内产物注册成功", bool(tok), str(art))
    if tok:
        r = _get(base, f"/file/{tok}", token)
        check("产物文件回传 200 且字节一致",
              r.status == 200 and r.read() == png, str(r.status))

    sys_target = r"C:\Windows\win.ini"
    check("系统目录文件不注册", ps._register_file(sys_target) is None)

    ev = {"type": "artifact", "path": str(art), "name": "out.png",
          "kind": "image", "size": len(png)}
    rw = ps._rewrite(ev)
    check("artifact 换成 file token 且不下发绝对路径",
          bool(rw) and "file" in rw and "path" not in rw, str(rw))

    # 计划事件（普通轮 plan / 自治 task_plan）：非 artifact/image，原样透传、步骤结构不动
    plan_ev = {"type": "plan", "steps": [{"text": "第一步", "state": "doing"}],
               "progress": "0/1", "note": "先看目录"}
    rw = ps._rewrite(plan_ev)
    check("plan 事件原样透传、步骤保留",
          bool(rw) and rw["steps"] == plan_ev["steps"] and rw.get("note") == "先看目录", str(rw))
    task_plan_ev = {"type": "task_plan", "tid": "x",
                    "steps": [{"text": "第一步", "state": "todo"}], "acceptance": []}
    rw = ps._rewrite(task_plan_ev)
    check("task_plan 事件原样透传、步骤保留",
          bool(rw) and rw["steps"] == task_plan_ev["steps"], str(rw))

    # 历史回填：历史消息里的附件图 id / 产物路径同样换成 file token，不下发绝对路径
    hist_msgs = [
        {"role": "user", "content": "看这张", "images": [att_id]},
        {"role": "assistant", "content": "见图", "images": [att_id],
         "ui": {"arts": [{"path": str(art), "name": "out.png",
                           "kind": "image", "size": len(png)}]}},
        {"role": "assistant", "content": "孤儿图", "images": ["deadbeef00000000"]},
    ]
    wh = ps._wrap_history(hist_msgs)
    check("历史 user 附件 id 换成 token",
          len(wh[0].get("images") or []) == 1 and wh[0]["images"][0] != att_id, str(wh[0]))
    check("历史 assistant 回传图 id 换成 token",
          len(wh[1].get("images") or []) == 1 and wh[1]["images"][0] != att_id, str(wh[1]))
    ha = wh[1]["ui"]["arts"][0]
    check("历史产物路径换成 file token 且去掉绝对路径",
          bool(ha.get("file")) and "path" not in ha, str(ha))
    check("历史产物保留名称/类型",
          ha.get("name") == "out.png" and ha.get("kind") == "image", str(ha))
    check("打不开的孤儿附件被剥掉、不留 images",
          "images" not in wh[2] and "ui" not in wh[2], str(wh[2]))

    # 回传图（附件库）：IMAGE 事件换 token，文件可回传
    img_ev = {"type": "image", "images": [att_id]}
    rw = ps._rewrite(img_ev)
    check("image 事件附件 id 换成 token",
          bool(rw) and len(rw.get("images") or []) == 1
          and rw["images"][0] != att_id, str(rw))
    if rw:
        r = _get(base, f"/file/{rw['images'][0]}", token)
        check("回传图文件回传 200 且字节一致",
              r.status == 200 and r.read() == png, str(r.status))
    check("不认的附件 id 被拒", ps._register_att("ffffffffffffffff") is None)

    # SSE：订阅后事件回流
    print("3. SSE 事件回流")
    es = _get(base, "/events", token)
    remote._on_event({"type": "note", "text": "回流测试"})
    line = es.readline().decode("utf-8").strip()
    check("SSE 收到 data 行", line.startswith("data: "), line[:60])
    es.close()

    ps.stop()

    ok = all(checks)
    print(f"\n手机接入测试 {sum(checks)}/{len(checks)}:", "通过" if ok else "失败")
    shutil.rmtree(work, ignore_errors=True)
    shutil.rmtree(bak, ignore_errors=True)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
