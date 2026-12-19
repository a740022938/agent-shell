"""人工审批测试：危险工具执行前挂起等确认，允许才跑，拒绝/超时都算不放行。

用 mock 模型返回一个 run_shell 调用，不联网。
"""
import json
import queue
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import config, events, tools  # noqa: E402
from core.agent import Agent  # noqa: E402
from core.session import Session  # noqa: E402

checks = []


def check(name, ok, detail=""):
    checks.append(ok)
    print(("  OK  " if ok else "  FAIL") + f" {name}" + (f" — {detail}" if detail else ""))


class Mock(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(n))
        seen_tool = any(m.get("role") == "tool" for m in body["messages"])

        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()

        def sse(delta):
            payload = {"choices": [{"delta": delta}]}
            self.wfile.write(("data: " + json.dumps(payload) + "\n\n").encode())
            self.wfile.flush()

        if not seen_tool:
            sse({"tool_calls": [{
                "index": 0, "id": "call_shell", "type": "function",
                "function": {"name": "run_shell", "arguments": '{"command":"echo hi"}'},
            }]})
        else:
            sse({"content": "完事了。"})
        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()


def make_cfg(confirm=True, shell=True):
    cfg = config.load()
    cfg["provider"] = "mock"
    cfg.setdefault("providers", {})["mock"] = {
        "label": "mock", "base_url": "http://127.0.0.1:18768/v1",
        "model": "mock", "api_key": "x", "temperature": 0.1, "request_timeout": 20,
    }
    cfg["enable_shell"] = shell
    cfg["confirm_danger"] = confirm
    # 权限档必须钉死在「标准」：完全档按设计就不问，直接放行。
    # 不钉的话，用户把界面切到「完全」再跑测试，这一套会假失败。
    cfg["access"] = "standard"
    cfg["max_steps"] = 3
    return cfg


def run_round(cfg, answer, approval_timeout=0.4):
    """answer=None 表示不回应（测超时）。"""
    q = queue.Queue()
    agent = Agent(cfg, q.put, session=Session())
    agent.approval_timeout = approval_timeout
    agent.add_user("执行 echo hi")
    th = threading.Thread(target=agent.run, daemon=True)
    th.start()

    got = []
    deadline = time.time() + 20
    while time.time() < deadline:
        try:
            ev = q.get(timeout=3)
        except queue.Empty:
            break
        got.append(ev)
        if ev["type"] == events.APPROVAL and answer is not None:
            agent.resolve_approval(ev["call_id"], answer)
        if ev["type"] == events.DONE:
            break
    th.join(3)
    return got


def main():
    srv = HTTPServer(("127.0.0.1", 18768), Mock)
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    tools.configure(make_cfg())
    tools.load_all()

    # ① 允许执行
    tools.configure(make_cfg())
    got = run_round(make_cfg(confirm=True), True)
    appr = [e for e in got if e["type"] == events.APPROVAL]
    res = [e for e in got if e["type"] == events.TOOL_RESULT]
    check("弹了确认窗", len(appr) == 1 and appr[0]["name"] == "run_shell",
          appr[0]["args"] if appr else "")
    check("允许后真的执行了", bool(res) and res[0]["ok"] and "hi" in res[0]["output"],
          res[0]["output"][:60] if res else "无结果")

    # ② 拒绝
    got = run_round(make_cfg(confirm=True), False)
    res = [e for e in got if e["type"] == events.TOOL_RESULT]
    check("拒绝后没有执行", bool(res) and not res[0]["ok"] and "拒绝" in res[0]["output"],
          res[0]["output"][:60] if res else "无结果")

    # ③ 关掉确认开关 → 不弹窗直接跑
    got = run_round(make_cfg(confirm=False), True)
    appr = [e for e in got if e["type"] == events.APPROVAL]
    res = [e for e in got if e["type"] == events.TOOL_RESULT]
    check("confirm_danger=false 不弹窗", not appr)
    check("不弹窗也照常执行", bool(res) and res[0]["ok"])

    # ④ 没人理 → 超时按拒绝
    got = run_round(make_cfg(confirm=True), None, approval_timeout=0.3)
    appr = [e for e in got if e["type"] == events.APPROVAL]
    res = [e for e in got if e["type"] == events.TOOL_RESULT]
    check("超时前确实挂起等过", len(appr) == 1)
    check("超时按拒绝处理", bool(res) and not res[0]["ok"])

    # ⑤ 没开 enable_shell 时，连弹窗机会都没有，直接被拦
    tools.configure(make_cfg(confirm=True, shell=False))
    got = run_round(make_cfg(confirm=True, shell=False), True)
    res = [e for e in got if e["type"] == events.TOOL_RESULT]
    check("未放行 danger 工具直接拦下", bool(res) and not res[0]["ok"])

    # 还原成真实配置，别把测试状态留下去
    tools.configure(config.load())
    srv.shutdown()

    ok = all(checks)
    print(f"\n审批测试 {sum(checks)}/{len(checks)}:", "通过" if ok else "失败")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
