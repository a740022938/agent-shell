"""core.client 空闲读超时兜底。

假后端两种模式：
  · 正常：回一段 SSE 内容 + [DONE]，链路要读得通；
  · 挂起：先回 200 响应头，body 不发数据；客户端 idle_timeout 内
          无数据应抛 ModelError，不能一直挂到总超时。

跑法：venv\\Scripts\\python.exe tests\\test_client_idle.py
"""
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.client import LLMClient, ModelError  # noqa: E402

N = 0
SUSPEND = {"on": False}


def chk(name: str, cond: bool, got="") -> None:
    global N
    if cond:
        N += 1
        print(f"  ok  {name}")
    else:
        print(f"  FAIL {name}  got={got}")
        raise SystemExit(1)


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):  # noqa: N802
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        if SUSPEND["on"]:
            time.sleep(30)          # body 挂起：回了头但不发数据
            return
        self.wfile.write(b'data: {"choices":[{"delta":{"content":"hi"}}]}\n\n')
        self.wfile.write(b"data: [DONE]\n\n")

    def log_message(self, *a):
        pass


srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
threading.Thread(target=srv.serve_forever, daemon=True).start()
PORT = srv.server_port


def make_cfg() -> dict:
    return {"provider": "local", "providers": {"local": {
        "base_url": f"http://127.0.0.1:{PORT}/v1",
        "model": "x", "api_key": "k",
        "idle_timeout": 1, "request_timeout": 5,
    }}}


# 正常 SSE：读得通
text, calls = LLMClient(make_cfg()).stream(
    [{"role": "user", "content": "hi"}], [])
chk("正常 SSE 链路读通", "hi" in text, text)
chk("无工具调用", len(calls) == 0, calls)

# 挂起：body 空闲 1s 无数据应抛超时，不挂到总超时
SUSPEND["on"] = True
try:
    LLMClient(make_cfg()).stream([{"role": "user", "content": "hi"}], [])
    chk("挂起应抛空闲超时", False)
except ModelError as e:
    chk("挂起抛空闲超时 ModelError", "超时" in str(e), str(e))

srv.shutdown()
print(f"\n全部 {N} 项通过")
