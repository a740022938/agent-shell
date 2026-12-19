"""端到端链路测试：本地模拟接口，验证 SSE 分片、工具调用、结果回灌、收尾。

不依赖真实模型，任何时候都能跑。
"""
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import config, events, tools  # noqa: E402
from core.agent import Agent  # noqa: E402


class Mock(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(n))
        has_tool_msg = any(m.get("role") == "tool" for m in body["messages"])

        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()

        def sse(delta):
            payload = {"choices": [{"delta": delta}]}
            self.wfile.write(("data: " + json.dumps(payload) + "\n\n").encode())
            self.wfile.flush()

        if not has_tool_msg:
            # 故意把 arguments 拆成三段，验证分片拼接
            sse({"content": "我先看一下目录。"})
            sse({"tool_calls": [{"index": 0, "id": "call_1", "type": "function",
                                 "function": {"name": "list_dir", "arguments": ""}}]})
            sse({"tool_calls": [{"index": 0, "function": {"arguments": '{"path":'}}]})
            sse({"tool_calls": [{"index": 0, "function": {"arguments": '"."}'}}]})
        else:
            sse({"content": "目录拿到了，就这些。"})
        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()


def main():
    srv = HTTPServer(("127.0.0.1", 18767), Mock)
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    cfg = config.load()
    cfg["provider"] = "mock"
    cfg.setdefault("providers", {})["mock"] = {
        "label": "mock",
        "base_url": "http://127.0.0.1:18767/v1",
        "model": "mock",
        "api_key": "x",
        "temperature": 0.1,
        "request_timeout": 30,
    }
    cfg["max_steps"] = 4
    tools.configure(cfg)
    tools.load_all()

    got = []
    agent = Agent(cfg, got.append)
    agent.add_user("看看当前目录里有什么")
    agent.run()
    srv.shutdown()

    for ev in got:
        t = ev["type"]
        if t == events.DELTA:
            print(f"[文本] {ev['text']}")
        elif t == events.TOOL_CALL:
            print(f"[调用] {ev['name']} {ev['args']}")
        elif t == events.TOOL_RESULT:
            head = ev["output"].splitlines()[:3]
            print(f"[结果] ok={ev['ok']} {ev['elapsed']:.2f}s -> {head}")
        elif t == events.STEP:
            print(f"[步] {ev['index']}/{ev['of']}")
        else:
            print(f"[{t}] {ev.get('text') or ev.get('reason') or ev.get('message')}")

    ok_call = any(e["type"] == events.TOOL_RESULT and e["ok"] for e in got)
    ok_done = any(e["type"] == events.DONE for e in got)
    ok_parse = any(e["type"] == events.TOOL_CALL and e["args"] == {"path": "."} for e in got)
    all_ok = ok_call and ok_done and ok_parse
    print("\n链路测试:", "通过" if all_ok else
          f"失败 (call={ok_call} done={ok_done} 分片参数={ok_parse})")
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
