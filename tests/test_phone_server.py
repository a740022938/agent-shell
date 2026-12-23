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

from core import attach, config, tools  # noqa: E402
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

    # 无令牌 → 401
    try:
        _get(base, "/")
        check("无令牌被拒", False)
    except urllib.error.HTTPError as e:
        check("无令牌被拒 401", e.code == 401, str(e.code))

    # 错令牌 → 401
    try:
        _get(base, "/", token="wrong")
        check("错令牌被拒", False)
    except urllib.error.HTTPError as e:
        check("错令牌被拒 401", e.code == 401, str(e.code))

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
