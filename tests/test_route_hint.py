# -*- coding: utf-8 -*-
"""K5 链路：偏强任务在首轮状态栏给档位建议（只提示，不改配置）。"""
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import config, tools  # noqa: E402
from core.agent import Agent  # noqa: E402
from core.session import Session  # noqa: E402

captured = []


class Mock(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(n))
        captured.append(body["messages"])
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        self.wfile.write(
            ("data: " + json.dumps({"choices": [{"delta": {"content": "收尾。"}}]})
             + "\n\n").encode())
        self.wfile.write(b"data: [DONE]\n\n")


def main():
    srv = HTTPServer(("127.0.0.1", 18773), Mock)
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    cfg = config.load()
    cfg["provider"] = "mock"
    cfg.setdefault("providers", {})["mock"] = {
        "label": "mock", "base_url": "http://127.0.0.1:18773/v1",
        "model": "mock", "api_key": "x", "temperature": 0.1, "request_timeout": 30}
    cfg["max_steps"] = 2
    tools.configure(cfg)
    tools.load_all()

    sess = Session()
    sess.add_user("帮我写个 python 脚本，调试这个 bug，再跑 pytest 测试")
    got = []
    agent = Agent(cfg, got.append, session=sess)
    agent.run()
    srv.shutdown()

    hints = [e for e in got if e["type"] == "status"]
    ok = 0
    fail = 0

    def check(name, cond, extra=""):
        nonlocal ok, fail
        if cond:
            ok += 1
            print(f"  OK   {name}")
        else:
            fail += 1
            print(f"  FAIL {name}  {extra}")

    check("发了档位建议", len(hints) >= 1, str([h.get("text") for h in hints]))
    check("建议指向强推理档", any("强推理档" in h["text"] for h in hints),
          str([h.get("text") for h in hints]))
    # 建议不改配置：当前 provider/model 仍是 mock
    check("没有自动切档", cfg["provider"] == "mock", cfg["provider"])

    print(f"\nK5 链路测试 {ok}/{ok + fail}: " + ("通过" if not fail else "有失败"))
    return 1 if fail else 0


if __name__ == "__main__":
    sys.exit(main())
