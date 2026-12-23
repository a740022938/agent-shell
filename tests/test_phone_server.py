"""手机局域网接入层测试：鉴权、路由、事件订阅、闸门回送。

不真跑一轮对话（不连模型）：内核只构造不执行；HTTP 层验令牌、页面、
状态接口与闸门回送路由。真流式对话留真机验证。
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

from core import config, tools  # noqa: E402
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
