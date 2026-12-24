"""一键接管：模型清单 / 窗口取证 / 工具实测。

跑法：& .\\venv\\Scripts\\python.exe tests\\test_discover.py
"""
import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from core import config, discover                            # noqa: E402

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


MODELS = ["qwen4", "qwen4-vl", "mystery-model"]


class LlamaCpp(BaseHTTPRequestHandler):
    """llama.cpp 风格：/props 直接报 n_ctx，模型会调工具。"""
    hit = []

    def log_message(self, *a):
        pass

    def _json(self, obj, code=200):
        b = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        LlamaCpp.hit.append(self.path)
        if self.path.endswith("/models"):
            self._json({"data": [{"id": m} for m in MODELS]})
        elif self.path.endswith("/props"):
            self._json({"default_generation_settings": {"n_ctx": 65536}})
        else:
            self._json({"error": "not found"}, 404)

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(n) or b"{}")
        if self.path.endswith("/chat/completions"):
            has_tools = bool(body.get("tools"))
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            if has_tools:
                payload = {"choices": [{"delta": {"tool_calls": [{
                    "index": 0, "id": "c1", "type": "function",
                    "function": {"name": "get_time", "arguments": "{}"}}]}}]}
            else:
                payload = {"choices": [{"delta": {"content": "我不知道。"}}]}
            self.wfile.write(("data: " + json.dumps(payload) + "\n\n").encode())
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()
        else:
            self._json({"error": "not found"}, 404)


class OllamaOnly(BaseHTTPRequestHandler):
    """只有 Ollama 的 /api/show 报窗口，/props 没有。"""
    def log_message(self, *a):
        pass

    def _json(self, obj, code=200):
        b = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        if self.path.endswith("/models"):
            self._json({"data": [{"id": "deepseek-fake"}]})
        else:
            self._json({"error": "not found"}, 404)

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        self.rfile.read(n)
        if self.path.endswith("/api/show"):
            self._json({"model_info": {"qwen2.context_length": 128000}})
        else:
            self._json({"error": "not found"}, 404)


print("— 纯函数 —")
chk("deepseek 猜 64K", discover.known_ctx("deepseek-chat") == 64000)
chk("gpt-4o 猜 128K", discover.known_ctx("gpt-4o-mini") == 128000)
chk("不认识的返回 None", discover.known_ctx("totally-unknown") is None)
chk("vl 认成能看图", discover.guess_vision("qwen4-vl") is True)
chk("纯文本不认看图", discover.guess_vision("qwen4") is False)

chk("合并去重保序、探测排后",
    discover.merge_models(["a", "b"], ["b", "c"]) == ["a", "b", "c"])
chk("手写空也能合探测", discover.merge_models([], ["x", "x"]) == ["x"])
chk("探测空回退手写", discover.merge_models(["a"], []) == ["a"])

print("— llama.cpp：模型清单 + /props 报窗口 —")
srv = HTTPServer(("127.0.0.1", 18821), LlamaCpp)
threading.Thread(target=srv.serve_forever, daemon=True).start()
base = "http://127.0.0.1:18821/v1"

names = discover.list_models(base, "x")
chk("拉到 3 个模型", names == MODELS, names)

ctx, src = discover.server_ctx(base, "x", "")
chk("从 /props 拿到 65536", ctx == 65536, ctx)
chk("来源标的是 llama.cpp", "llama.cpp" in src, src)

LlamaCpp.hit.clear()          # 只看 survey 自己问了几次

rep = discover.survey(base, "x", probe_tool_for=["qwen4"])
chk("survey 带回全部模型", rep["models"] == MODELS, rep["models"])
chk("每个模型都拿到 65536",
    all(v == 65536 for v in rep["ctx"].values()), rep["ctx"])
chk("来源都是服务端报的",
    all("llama.cpp" in s for s in rep["ctx_src"].values()), rep["ctx_src"])
chk("实测工具：会调", rep["caps"]["qwen4"]["tools"] is True,
    rep["caps"]["qwen4"].get("_why"))
chk("vl 模型按名字猜出能看图", rep["caps"]["qwen4-vl"]["vision"] is True)
chk("没实测的模型默认按支持工具算",
    rep["caps"]["mystery-model"]["tools"] is True)
chk("/props 只问了一次（不按模型重复叩）",
    sum(1 for p in LlamaCpp.hit if p.endswith("/props")) == 1,
    [p for p in LlamaCpp.hit if p.endswith("/props")])
srv.shutdown()

print("— 只有 Ollama /api/show —")
srv2 = HTTPServer(("127.0.0.1", 18822), OllamaOnly)
threading.Thread(target=srv2.serve_forever, daemon=True).start()
base2 = "http://127.0.0.1:18822/v1"
ctx, src = discover.server_ctx(base2, "x", "deepseek-fake")
chk("从 /api/show 拿到 128000", ctx == 128000, ctx)
chk("来源标的是 Ollama", "Ollama" in src, src)

rep2 = discover.survey(base2, "x", probe_tool_for=[])
chk("survey 走 /api/show", rep2["ctx"]["deepseek-fake"] == 128000, rep2["ctx"])
chk("没让实测就不发 chat 请求", "_why" not in rep2["caps"]["deepseek-fake"])
srv2.shutdown()

print("— 服务端什么都不报：走知识表 —")


class Silent(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _json(self, obj, code=200):
        b = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        if self.path.endswith("/models"):
            self._json({"data": [{"id": "deepseek-chat"}, {"id": "weird-1b"}]})
        else:
            self._json({"error": "nf"}, 404)

    def do_POST(self):
        self._json({"error": "nf"}, 404)


srv3 = HTTPServer(("127.0.0.1", 18823), Silent)
threading.Thread(target=srv3.serve_forever, daemon=True).start()
rep3 = discover.survey("http://127.0.0.1:18823/v1", "x", probe_tool_for=[])
chk("认识的模型按知识表 64K",
    rep3["ctx"]["deepseek-chat"] == 64000, rep3["ctx"])
chk("来源标明是猜的", "猜" in rep3["ctx_src"]["deepseek-chat"],
    rep3["ctx_src"])
chk("不认识的按 32K 保守算",
    rep3["ctx"]["weird-1b"] == discover.DEFAULT_CTX, rep3["ctx"])
srv3.shutdown()


print("— safe_list_models：菜单兜底版，失败回空不抛 —")
class OkModels(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass
    def do_GET(self):
        b = json.dumps({"data": [{"id": "m-a"}, {"name": "m-b"}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

class Auth401(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass
    def do_GET(self):
        self.send_response(401)
        self.end_headers()
        self.wfile.write(b"unauthorized")

ok_srv = HTTPServer(("127.0.0.1", 18824), OkModels)
threading.Thread(target=ok_srv.serve_forever, daemon=True).start()
auth_srv = HTTPServer(("127.0.0.1", 18825), Auth401)
threading.Thread(target=auth_srv.serve_forever, daemon=True).start()

chk("活后端解析 id 和 name",
    discover.safe_list_models("http://127.0.0.1:18824/v1", "x") == ["m-a", "m-b"])
chk("401 鉴权不过返回空", discover.safe_list_models(
    "http://127.0.0.1:18825/v1", "x") == [])
chk("端口没人听返回空", discover.safe_list_models(
    "http://127.0.0.1:9/v1", "x") == [])
chk("空地址返回空", discover.safe_list_models("", "x") == [])
ok_srv.shutdown()
auth_srv.shutdown()

print("— 接管结果写得进配置 —")
cfg = {"provider": "local", "providers": {"local": {
    "label": "本地", "base_url": base, "model": "qwen4", "api_key": "x"}}}
cfg["context"] = {"max_tokens": 60000, "reserve": 8000, "min_keep": 2}
for m in rep["models"]:
    config.set_model_ctx(cfg, "local", m, rep["ctx"][m], max(1024, rep["ctx"][m] // 8))
    config.set_model_caps(cfg, "local", m, rep["caps"][m])
chk("窗口写进去了", config.model_ctx(cfg, "local", "mystery-model")["max_tokens"] == 65536)
chk("预留按 1/8 算", config.model_ctx(cfg, "local", "mystery-model")["reserve"] == 8192)
chk("能力写进去了", config.model_caps(cfg, "local", "qwen4-vl")["vision"] is True)
chk("apply 能套到全局",
    config.apply_model_ctx(cfg, "local", "qwen4") is True
    and cfg["context"]["max_tokens"] == 65536, cfg["context"])

print()
print(f"{ok} 通过 / {len(bad)} 失败")
if bad:
    for b in bad:
        print("  ✗", b)
sys.exit(1 if bad else 0)
