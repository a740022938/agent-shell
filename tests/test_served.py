"""服务端实跑模型：问 /v1/models 拿真正的量化档与窗口，别信配置。

起因很直白：启动器里换了 IQ2_XS，界面还挂着配置里的"Q4 主力"，
看界面的人（包括模型自己复盘）全跟着判错。

跑法：& .\\venv\\Scripts\\python.exe tests\\test_served.py
"""
import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from core import discover                            # noqa: E402

ok = 0
bad = []


def chk(name, cond, extra=""):
    global ok
    if cond:
        ok += 1
        print(f"  ok  {name}")
    else:
        bad.append(name)
        print(f" FAIL {name}  {extra}")


PAYLOAD = {}


class Srv(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        b = json.dumps(PAYLOAD).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)


def serve(payload):
    global PAYLOAD
    PAYLOAD = payload
    srv = HTTPServer(("127.0.0.1", 0), Srv)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_port}/v1"


PATH_IQ2 = ("D:\\AI-Models\\unsloth__Qwen4-35B-A3B-GGUF\\UD-IQ2_XS\\"
            "Qwen4-35B-A3B-UD-IQ2_XS-00001-of-00002.gguf")

print("— llama.cpp 报的量化档与窗口 —")
srv, base = serve({"data": [{
    "id": PATH_IQ2,
    "architecture": {"input_modalities": ["text"]},
    "meta": {"ftype": "IQ2_XS - 2.3125 bpw", "n_ctx": 32768},
}]})
info = discover.served_model(base)
srv.shutdown()
chk("量化档取到 IQ2_XS", info.get("quant") == "IQ2_XS", info)
chk("窗口取到 32768", info.get("n_ctx") == 32768, info)
chk("纯文本模型报不出视觉", info.get("vision") is False, info)
chk("压成一行短话", discover.served_summary(info) == "IQ2_XS · 32K · 纯文本",
    discover.served_summary(info))

print("— 挂了视觉塔的模型 —")
srv, base = serve({"data": [{
    "id": "C:/m/qwen4-vl.gguf",
    "architecture": {"input_modalities": ["text", "image"]},
    "meta": {"ftype": "Q4_K_M - 4.8 bpw", "n_ctx": 65536},
}]})
info = discover.served_model(base)
srv.shutdown()
chk("视觉能认出来", info.get("vision") is True, info)
chk("短话里写能看图", "能看图" in discover.served_summary(info),
    discover.served_summary(info))

print("— 只有 id、没有 meta（普通 OpenAI 兼容口） —")
srv, base = serve({"data": [{"id": PATH_IQ2}]})
info = discover.served_model(base)
srv.shutdown()
chk("从文件名里认出量化档", info.get("quant") == "UD-IQ2_XS", info)
chk("没有 meta 就不编窗口", info.get("n_ctx") == 0, info)

print("— 问不到的时候 —")
chk("端口上没东西就返回空",
    discover.served_model("http://127.0.0.1:1/v1", "", 0.5) == {})
chk("空结果压不出短话", discover.served_summary({}) == "")

print("— 配置名和实跑对账 —")
chk("Q4 配置 vs IQ2 实跑：对不上，该报警",
    discover.same_quant("Qwen4-35B-A3B-UD-Q4_K_M", "IQ2_XS") is False)
chk("Q4 配置 vs Q4 实跑：对得上，不报",
    discover.same_quant("Qwen4-35B-A3B-UD-Q4_K_M", "Q4_K_M") is True)
chk("实跑带 UD- 前缀也算对得上",
    discover.same_quant("Qwen4-35B-A3B-UD-Q4_K_M", "UD-Q4_K_M") is True)
chk("空档位一律当对得上", discover.same_quant("随便", "") is True)

print()
print(f"通过 {ok} 项" + ("" if not bad else f" · 失败 {len(bad)}：{bad}"))
sys.exit(1 if bad else 0)
