"""core.engine：端点抽象。界面不该知道谁在监听那个 URL。

第八十四刀起这一层**只连、不起、也不杀**：`profiles/switch/stop/status` 连同
`core/llamasrv.py`、`ui/srv_worker.py` 一起拆了。所以末尾那组「启停」用例换成了
「这些口子必须已经不在了」——负向断言，防的是有人手滑把它们加回来。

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
    # profiles 是老的档位配置：故意留着，证明「配置里还有它，代码也不读了」
    local = {"base_url": "http://127.0.0.1:18686/v1", "model": "a.gguf",
             "profiles": {"Qwen4-35B": {"note": "35B 主用"}}}
    if local_managed is not None:
        local["managed"] = local_managed
    cloud = {"base_url": "https://api.example.com/v1", "api_key": "k",
             "models": ["deepseek-chat"], "model": "deepseek-chat"}
    if cloud_managed is not None:
        cloud["managed"] = cloud_managed
    return {"provider": "local", "providers": {"local": local, "cloud1": cloud}}


print("— 谁算「本机那一家」（只管分组和思考参数，管不了进程）—")
c = cfg()
chk("local 默认算本机", engine.managed(c, "local") is True)
chk("别的名字默认算远端", engine.managed(c, "cloud1") is False)
chk("显式 managed=false 压过默认", engine.managed(cfg(local_managed=False), "local") is False)
chk("显式 managed=true 也认", engine.managed(cfg(cloud_managed=True), "cloud1") is True)
chk("不传名字时看当前 provider", engine.managed(c) is True)

print("— 地址判定 —")
chk("127.0.0.1 算本机地址", engine.is_local_url("http://127.0.0.1:8686/v1") is True)
chk("localhost 算本机地址", engine.is_local_url("http://localhost:8080/v1") is True)
chk("空串不算本机地址", engine.is_local_url("") is False)
chk("公网地址不算本机", engine.is_local_url("https://api.deepseek.com/v1") is False)

print("— 可切换的本机端点：只列本机地址、且不归本机那一家 —")
c2 = cfg()
c2["providers"]["strata"] = {"base_url": "http://127.0.0.1:8080/v1",
                             "model": "strata"}
c2["providers"]["remote"] = {"base_url": "https://api.example.com/v1"}
chk("列出 strata、不列 remote、不列 local",
    engine.external_names(c2) == ["strata"], engine.external_names(c2))
chk("标了 managed 的就不算外部", engine.external_names(cfg(cloud_managed=True)) == [],
    engine.external_names(cfg(cloud_managed=True)))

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

print("— 启停口子必须已经拆干净（防手滑加回来）—")
for gone in ("switch", "stop", "status", "profiles", "flat_profiles",
             "engine_name", "managed_names"):
    chk(f"engine 里没有 {gone}()", not hasattr(engine, gone),
        [n for n in dir(engine) if not n.startswith("_")])
chk("core 里没有 llamasrv 模块", "core.llamasrv" not in sys.modules)
try:
    import core.llamasrv                                 # noqa: F401
    chk("import core.llamasrv 应该失败", False)
except ImportError:
    chk("import core.llamasrv 确实失败", True)

print(f"\n全部 {N} 项通过")
