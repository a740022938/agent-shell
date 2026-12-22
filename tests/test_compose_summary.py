"""K1 链路：长历史超预算时，被裁早期消息压成小结挂进 system。

不依赖真实模型：本地 mock 接口，直接核对发出的 messages 形状。
"""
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
ok = 0
fail = 0


def check(name, cond, extra=""):
    global ok, fail
    if cond:
        ok += 1
        print(f"  OK   {name}")
    else:
        fail += 1
        print(f"  FAIL {name}  {extra}")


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

        def sse(delta):
            self.wfile.write(
                ("data: " + json.dumps({"choices": [{"delta": delta}]}) + "\n\n").encode())
            self.wfile.flush()

        sse({"content": "收尾答复。"})
        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()


def main():
    srv = HTTPServer(("127.0.0.1", 18771), Mock)
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    cfg = config.load()
    cfg["provider"] = "mock"
    cfg.setdefault("providers", {})["mock"] = {
        "label": "mock", "base_url": "http://127.0.0.1:18771/v1",
        "model": "mock", "api_key": "x", "temperature": 0.1, "request_timeout": 30}
    cfg["context"] = {"max_tokens": 500, "reserve": 120, "min_keep": 2}
    cfg["max_steps"] = 2
    tools.configure(cfg)
    tools.load_all()

    sess = Session()
    # 最早的目标 + 一条带产物的答复
    sess.add_user("把季度报告整理成一页摘要")
    sess.add_assistant("大纲已列好。", ui={"arts": [{"path": "D:\\out\\outline.md"}]})
    # 一堆会把预算顶爆的早期往返
    for i in range(12):
        sess.add_assistant(f"第 {i} 步进展" + "嗯" * 30)
        sess.add_user(f"继续 {i}")
    sess.add_user("现在继续收尾")

    agent = Agent(cfg, lambda e: None, session=sess)
    agent.run()
    srv.shutdown()

    check("至少发出一轮请求", len(captured) >= 1, str(len(captured)))
    if not captured:
        return 1

    msgs = captured[-1]
    sysmsg = msgs[0]["content"]
    check("首条仍是 system", msgs[0]["role"] == "system", str(msgs[0]["role"]))
    check("小结挂进 system 末尾", "早期对话小结" in sysmsg, sysmsg)
    check("小结保留最初目标", "季度报告" in sysmsg, sysmsg)
    check("小结保留产物路径", "outline.md" in sysmsg, sysmsg)
    check("没新增第二条 system", sum(m["role"] == "system" for m in msgs) == 1,
          str([m["role"] for m in msgs]))
    early = [m for m in msgs
             if m.get("role") == "assistant" and "第 0 步进展" in (m.get("content") or "")]
    check("早期冗长消息已被裁掉", not early, str([m.get("content") for m in early]))

    print(f"\nK1 链路测试 {ok}/{ok + fail}: " + ("通过" if not fail else "有失败"))
    return 1 if fail else 0


if __name__ == "__main__":
    sys.exit(main())
