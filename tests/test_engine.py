"""core.engine：端点抽象。界面不该知道谁在监听那个 URL。

跑法：& .\\venv\\Scripts\\python.exe tests\\test_engine.py
"""
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import engine                                        # noqa: E402

N = 0


def chk(name: str, cond: bool, got="") -> None:
    global N
    if cond:
        N += 1
        print(f"  ok  {name}")
    else:
        print(f"  FAIL {name}   got={got}")
        raise SystemExit(1)


def serve(health: int = 200, models: int = 200):
    """起一个假后端：/health 和 /v1/models 各自返回指定状态码。"""

    class H(BaseHTTPRequestHandler):
        def do_GET(self):                                     # noqa: N802
            code = health if self.path.startswith("/health") else models
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b"{}")

        def log_message(self, *a):                            # 静音
            pass

    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def cfg(local_managed=None, cloud_managed=None) -> dict:
    local = {"base_url": "http://127.0.0.1:18686/v1", "model": "a.gguf",
             "profiles": {"Qwen4-35B": {"note": "35B 主用"}, "Qwen3-8B": {}}}
    if local_managed is not None:
        local["managed"] = local_managed
    cloud = {"base_url": "https://api.example.com/v1", "api_key": "k",
             "models": ["deepseek-chat"], "model": "deepseek-chat"}
    if cloud_managed is not None:
        cloud["managed"] = cloud_managed
    return {"provider": "local", "providers": {"local": local, "cloud1": cloud}}


print("— 谁归本机管 —")
c = cfg()
chk("local 默认算本机", engine.managed(c, "local") is True)
chk("别的名字默认算远端", engine.managed(c, "cloud1") is False)
chk("显式 managed=false 压过默认", engine.managed(cfg(local_managed=False), "local") is False)
chk("显式 managed=true 也认", engine.managed(cfg(cloud_managed=True), "cloud1") is True)
chk("不传名字时看当前 provider", engine.managed(c) is True)
chk("managed_names 只列本机", engine.managed_names(c) == ["local"], engine.managed_names(c))

print("— 档位只来自配置，不认识框架 —")
chk("profiles 只含本机服务商", list(engine.profiles(c)) == ["local"], list(engine.profiles(c)))
chk("档位名原样透出", "Qwen4-35B" in engine.flat_profiles(c))
chk("档位参数原样透出", engine.flat_profiles(c)["Qwen4-35B"]["note"] == "35B 主用")
chk("没有本机服务商时返回空", engine.flat_profiles(
    {"provider": "x", "providers": {"x": {"base_url": "http://h/v1"}}}) == {})

print("— 探活：四种状态 —")
s1 = serve(200, 200)
u1 = f"http://127.0.0.1:{s1.server_port}/v1"
chk("/health 200 -> ok", engine.health(u1)["state"] == "ok", engine.health(u1))

s2 = serve(503, 200)
u2 = f"http://127.0.0.1:{s2.server_port}/v1"
chk("/health 503 -> loading（加载中不许说成没起）",
    engine.health(u2)["state"] == "loading", engine.health(u2))

s3 = serve(404, 200)
u3 = f"http://127.0.0.1:{s3.server_port}/v1"
chk("没有 /health 时退到 /v1/models -> ok",
    engine.health(u3)["state"] == "ok", engine.health(u3))

s4 = serve(404, 404)
u4 = f"http://127.0.0.1:{s4.server_port}/v1"
chk("两个端点都没有 -> down", engine.health(u4)["state"] == "down", engine.health(u4))

chk("端口没人听 -> down", engine.health("http://127.0.0.1:9/v1")["state"] == "down")
chk("base_url 空 -> down", engine.health("")["state"] == "down")
chk("base_url 没 scheme -> down", engine.health("127.0.0.1:8686")["state"] == "down")

print("— 启停：远端端点一律拒绝 —")
r = engine.switch(c, "cloud1")
chk("不给远端端点起进程", r["ok"] is False, r)
chk("拒绝理由说清楚是远端", "远端" in r["detail"], r)

c2 = cfg(cloud_managed=True)
r2 = engine.switch(c2, "cloud1")
chk("标了归本机管却没写引擎名 -> 拒绝，不瞎猜 llama",
    r2["ok"] is False and "engine" in r2["detail"], r2)

c3 = cfg(cloud_managed=True)
c3["providers"]["cloud1"]["engine"] = "vllm"
r3 = engine.switch(c3, "cloud1")
chk("写了没实现的引擎名 -> 明确报错", "引擎实现" in r3.get("detail", ""), r3)

print(f"\n全部 {N} 项通过")
