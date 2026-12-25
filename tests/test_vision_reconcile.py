"""看图这一项按服务端自述校正：别名那条旧账不能把视觉塔盖死。

真机撞出来的账：启动器明明加载了视觉塔（/props 报 modalities.vision=true，
配置里真 id 那条也写着 true），可运行时是按别名 `qwen4` 查 model_caps，
命中的是一条旧账 vision=false——于是图贴进来只回一句「这个模型不能看图」，
模型对着纯画面干瞪眼。反方向（配置 true、引擎没带视觉塔）会让 llama.cpp
直接 500，也要收。

跑法：& .\\venv\\Scripts\\python.exe tests\\test_vision_reconcile.py
"""
import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from core import config, discover, events                      # noqa: E402
from core.agent import Agent, wire_message                     # noqa: E402

OK = 0
BAD = 0


def chk(name, cond, detail=""):
    global OK, BAD
    if cond:
        OK += 1
        print(f"  ok  {name}")
    else:
        BAD += 1
        print(f"  FAIL {name}  {detail}")


class Llama(BaseHTTPRequestHandler):
    """llama.cpp 风格的自述：/props 报窗口和视觉塔，/models 报清单。"""
    vision = True
    modality = True            # False = /props 干脆不提 modalities（老版本）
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
        Llama.hit.append(self.path)
        if self.path.endswith("/props"):
            d = {"default_generation_settings": {"n_ctx": 65536}}
            if Llama.modality:
                d["modalities"] = {"vision": Llama.vision, "video": Llama.vision}
            self._json(d)
        elif self.path.endswith("/models"):
            self._json({"data": [{"id": "qwen4"}]})
        else:
            self._json({"error": "not found"}, 404)


def serve(vision=True, modality=True):
    Llama.vision = vision
    Llama.modality = modality
    Llama.hit = []
    srv = HTTPServer(("127.0.0.1", 0), Llama)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}/v1"


def make(base, vision, model="qwen4"):
    """一份只属于这个测试的配置：别名那条账按 vision 标。"""
    cfg = config.load()
    cfg["provider"] = "mock"
    cfg.setdefault("providers", {})["mock"] = {
        "label": "mock", "model": model, "api_key": "x",
        "base_url": base, "temperature": 0, "request_timeout": 10,
        "model_caps": {model: {"tools": True, "json": True, "vision": vision}},
    }
    got = []
    return cfg, Agent(cfg, got.append), got


STATUS = events.STATUS

print("— 旧账写「不能看图」，服务端其实带着视觉塔 —")
srv, base = serve(vision=True)
cfg, a, got = make(base, False)
chk("校正前配置说不能看", config.model_caps(cfg)["vision"] is False)
a._reconcile_vision()
chk("按服务端改成能看图", a.caps["vision"] is True, a.caps)
chk("内存里的账也跟着改", config.model_caps(cfg)["vision"] is True)
st = [e for e in got if e["type"] == STATUS]
chk("界面说清楚了这一改", len(st) == 1 and "视觉塔" in st[0]["text"], st)
chk("探的是 /props", any(p.endswith("/props") for p in Llama.hit), Llama.hit)

print("— 图真能进请求（治的就是这一条）—")
parts = wire_message({"role": "user", "content": "这张图写了什么？",
                      "images": ["0123456789abcdef"]}, a.caps["vision"])["content"]
chk("多模态里带了图", any(p.get("type") == "image_url" for p in parts), parts)
chk("没有那句「不能看图」",
    not any("不能看图" in (p.get("text") or "") for p in parts), parts)
srv.shutdown()

print("— 反方向：配置说能看，引擎这次没带视觉塔 —")
srv, base = serve(vision=False)
cfg, a, got = make(base, True)
a._reconcile_vision()
chk("按服务端改成不能看", a.caps["vision"] is False, a.caps)
st = [e for e in got if e["type"] == STATUS]
chk("界面说这一轮不塞图", len(st) == 1 and "不塞图" in st[0]["text"], st)
srv.shutdown()

print("— 服务端不报 modalities：沿用配置，不猜 —")
srv, base = serve(modality=False)
cfg, a, got = make(base, False)
a._reconcile_vision()
chk("还是不能看", a.caps["vision"] is False, a.caps)
chk("不打扰人（没有状态行）", not [e for e in got if e["type"] == STATUS], got)
srv.shutdown()

print("— 换档不认旧缓存 —")
srv, base = serve(vision=True)
cfg, a, got = make(base, False)
discover.forget_props()
first, _ = discover.server_vision(base)
chk("先问到能看", first is True)
Llama.vision = False                     # 引擎重启，这次没带视觉塔
cfg2, a2, got2 = make(base, True)
a2._reconcile_vision()
chk("换成不能看（缓存没骗人）", a2.caps["vision"] is False, a2.caps)
srv.shutdown()

print("— 云端口不探 /props —")
cfg, a, got = make("https://api.deepseek.com/v1", False)
hit0 = len(Llama.hit)
a._reconcile_vision()
chk("配置原样不动", a.caps["vision"] is False, a.caps)
chk("也没发出请求", len(Llama.hit) == hit0, Llama.hit)

print("— 本地口探不到（端口上没东西）也不乱改 —")
cfg, a, got = make("http://127.0.0.1:1/v1", False)
a._reconcile_vision()
chk("还是按配置走", a.caps["vision"] is False, a.caps)

print(f"\n看图对账测试 {OK}/{OK + BAD}"
      + ("" if not BAD else "：有失败"))
sys.exit(0 if not BAD else 1)
