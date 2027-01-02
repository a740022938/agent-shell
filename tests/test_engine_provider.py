"""引擎协议层测试（S8-3b / 方案 §12.5）。

验七件事：

    1. manifest 的 transport / capabilities / host / timeout：缺省对不对、按 kind 推、
       写错要报错（不许静默降级成「没协议」）；
    2. provider 的身份与能力：id / kind / capabilities / can() / base_url()；
    3. 不支持的能力抛 CapabilityNotSupported，且它是 NotImplementedError——
       调用方能把它当「换一台试试」的信号，不是当错误上报；
    4. 探活**复用 _endpoint.health 那一套口径**（ok / loading / down / 没写端口），
       并且真的认 manifest 里点名的 health 路径（拿本地真 http 打桩，不打外部网）；
    5. registry.provider 按 transport 选适配器、providers() 一次造一批、
       没登记的名字抛 KeyError 而不是返回 None；
    6. entry() / standalone_cfg() 翻出来的条目能被 config.active 原样读回
       （base_url 带 /v1、managed=True——思考参数形状要靠它）；
    7. chat_stream 逐字透传给实现层（core.client.LLMClient），返回值原样上来。
"""
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.infra import config as cfgmod  # noqa: E402
from core.infra.engine import adapters, manifest as mf, provider as pv, registry as rg  # noqa: E402

checks = []


def check(name, ok, detail=""):
    checks.append(bool(ok))
    print(("  OK  " if ok else "  FAIL") + f" {name}" + (f" — {detail}" if detail else ""))


def raises(fn, exc, must="") -> bool:
    """跑一次，看它抛不抛；`must` 是错误文案里必须出现的一段。"""
    try:
        fn()
    except exc as e:
        return (not must) or (must in str(e))
    except Exception:
        return False
    return False


def loads(raw):
    return mf.Manifest.loads(raw, path="t.json")


# ---------- 本地 http 打桩：只给自己回，不碰外网 ----------

class _Probe:
    """给定 {path: code}，其余路径 404 —— 故意让「有效路径」和「无效路径」分开。"""

    def __init__(self, routes):
        routes = dict(routes)

        class H(BaseHTTPRequestHandler):
            def do_GET(self):
                code = routes.get(self.path, 404)
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b"{}")

            def log_message(self, *a):
                pass

        self.httpd = HTTPServer(("127.0.0.1", 0), H)
        self.port = self.httpd.server_address[1]
        self.t = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.t.start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


# ---------- 1. manifest 新字段 ----------

d = loads({"name": "x"})
check("不写 transport → 空（没协议，只探活）", d.transport == "")
check("不写 capabilities → 按 kind 推（other 为空）", d.capabilities == (), str(d.capabilities))
check("host 缺省 127.0.0.1", d.host == "127.0.0.1", d.host)
check("timeout 缺省 30.0", d.timeout == 30.0, str(d.timeout))
check("kind=other 时 can('chat') 为假", not d.can("chat"))

check("kind=llm 缺省能力 = chat", loads({"name": "x", "kind": "llm"}).capabilities == ("chat",))
check("kind=image 缺省能力 = image_gen",
      loads({"name": "x", "kind": "image"}).capabilities == ("image_gen",))
check("kind=audio 缺省能力 = asr", loads({"name": "x", "kind": "audio"}).capabilities == ("asr",))
check("capabilities 写字符串也收（当一条）",
      loads({"name": "x", "capabilities": "embed"}).capabilities == ("embed",))
check("capabilities 里空串被丢掉，不占位",
      loads({"name": "x", "capabilities": ["chat", " "]}).capabilities == ("chat",))

check("transport 写错要报错（别静默当没协议）",
      raises(lambda: loads({"name": "x", "transport": "grpc"}), mf.ManifestError, "transport"))
check("capabilities 有不认识的能力要报错，并说出哪个",
      raises(lambda: loads({"name": "x", "capabilities": ["chat", "flight"]}),
             mf.ManifestError, "flight"))
check("capabilities 不是列表要报错",
      raises(lambda: loads({"name": "x", "capabilities": 3}), mf.ManifestError, "capabilities"))
check("timeout 不是数字要报错",
      raises(lambda: loads({"name": "x", "timeout": "abc"}), mf.ManifestError, "timeout"))
check("timeout <= 0 要报错", raises(lambda: loads({"name": "x", "timeout": 0}),
                                   mf.ManifestError, "timeout"))

full = loads({"name": "x", "kind": "llm", "port": 1234, "host": "0.0.0.0",
              "transport": "openai-compat", "capabilities": ["chat", "embed"],
              "timeout": 5})
check("transport 收合法值", full.transport == "openai-compat")
check("url() 用 manifest 里写的 host", full.url() == "http://0.0.0.0:1234", full.url())
check("url() 可被参数覆盖（远端探活用）", full.url("10.0.0.9") == "http://10.0.0.9:1234")
check("brief() 带出协议与能力（界面要显示）",
      full.brief().get("transport") == "openai-compat"
      and full.brief().get("capabilities") == ["chat", "embed"])

# ---------- 2. provider 身份与能力 ----------

p = pv.EngineProvider(full, cfg={})
check("provider.id 跟 manifest.name 一致", p.id == "x")
check("provider.kind 跟 manifest.kind 一致", p.kind == "llm")
check("provider.capabilities 跟 manifest 一致", p.capabilities == ("chat", "embed"))
check("provider.can('chat') 为真", p.can("chat"))
check("provider.can('image_gen') 为假", not p.can("image_gen"))
check("provider.base_url 带 /v1", p.base_url() == "http://0.0.0.0:1234/v1", p.base_url())
check("provider.base_url(versioned=False) 不带 /v1",
      p.base_url(versioned=False) == "http://0.0.0.0:1234")
check("describe() 给界面一行（不含探活副作用）",
      set(p.describe()) == {"id", "label", "kind", "transport", "capabilities",
                            "base_url", "port"})

# ---------- 3. 不支持的能力 ----------

nochat = pv.EngineProvider(loads({"name": "pix", "kind": "image"}), cfg={})
check("不会聊天的引擎抛 CapabilityNotSupported",
      raises(lambda: nochat.chat_stream([]), pv.CapabilityNotSupported))
check("CapabilityNotSupported 是 NotImplementedError（可当「换一台」信号）",
      isinstance(pv.CapabilityNotSupported("a", "chat"), NotImplementedError))
try:
    nochat.chat_stream([])
except pv.CapabilityNotSupported as e:
    check("错误文案说清哪台、哪个能力、它有哪些能力",
          "pix" in str(e) and "chat" in str(e) and "image_gen" in str(e), str(e))
    check("错误对象带 provider / capability 字段", e.provider == "pix" and e.capability == "chat")

# ---------- 4. 探活（本地真 http，认清单的 health 路径） ----------

s_ok = _Probe({"/health": 200})
try:
    m = loads({"name": "probe", "port": s_ok.port})
    st = pv.EngineProvider(m, cfg={}).health()
    check("/health 返 200 → ok", st["state"] == "ok", str(st))
    check("alive() 跟 health() 同口径", pv.EngineProvider(m, cfg={}).alive() is True)
finally:
    s_ok.close()

s_named = _Probe({"/system_stats": 200})
try:
    named = pv.EngineProvider(loads({"name": "c", "port": s_named.port,
                                    "health": "/system_stats"}), cfg={}).health()
    check("清单点名的 health 路径真的被用上（/system_stats → ok）",
          named["state"] == "ok", str(named))
    # 同一台但没点名 → /health 与 /v1/models 都 404 → down，证明不是「碰巧通了」
    plain = pv.EngineProvider(loads({"name": "c", "port": s_named.port}), cfg={}).health()
    check("不点名而该后端没有通用端点 → down（不假装活着）",
          plain["state"] == "down", str(plain))
finally:
    s_named.close()

s_load = _Probe({"/health": 503})
try:
    st = pv.EngineProvider(loads({"name": "l", "port": s_load.port}), cfg={}).health()
    check("/health 返 503 → loading（加载中不是挂了）", st["state"] == "loading", str(st))
finally:
    s_load.close()

st = pv.EngineProvider(loads({"name": "noport"}), cfg={}).health()
check("没写端口 → down + 说「没写端口」，不瞎猜 8080",
      st["state"] == "down" and "没写端口" in st["detail"], str(st))
check("alive() 在没端口时为假", pv.EngineProvider(loads({"name": "noport"}), cfg={}).alive() is False)
check("连不上的口 → down（port 1 没人听）",
      pv.EngineProvider(loads({"name": "dead", "port": 1}), cfg={}).health()["state"] == "down")

# ---------- 5. registry 按 transport 选适配器 ----------

reg = rg.load()
check("现役四台引擎都在表里", reg.names() == ["comfyui", "llama-server", "sd-server", "strata"],
      str(reg.names()))

llm = reg.provider("llama-server")
check("llama-server 造出 OpenAI 兼容适配器", isinstance(llm, adapters.OpenAICompatChat), type(llm).__name__)
check("…并且它确实是 ChatProvider", isinstance(llm, pv.ChatProvider))
check("…能力表里有 chat", llm.can("chat"), str(llm.capabilities))
check("…base_url 是本机 8686 + /v1", llm.base_url() == "http://127.0.0.1:8686/v1", llm.base_url())

sd = reg.provider("sd-server")
check("sd-server 只给基类（native 没有通用适配器）", type(sd) is pv.EngineProvider, type(sd).__name__)
check("…所以它不是 ChatProvider（不会聊天就该说不会）", not isinstance(sd, pv.ChatProvider))
check("…但能力表里有 image_gen", sd.can("image_gen"))

check("没登记的名字抛 KeyError（不返回 None）",
      raises(lambda: reg.provider("vllm"), KeyError, "vllm"))
check("providers() 一次造一批", len(reg.providers()) == 4)
check("providers(kind='llm') 只留大模型那两台（llama + Strata）",
      [x.id for x in reg.providers(kind="llm")] == ["llama-server", "strata"])

# ---------- 6. manifest → 配置条目 ----------

# #52：清单不再预设模型名 —— model_hint() 就是空。发给服务端的 model 由 entry()
# 现补一手：用本机扫到的第一个（只取文件名），扫不到就留空。
check("清单不预设模型时 model_hint() 是空", llm.model_hint() == "", repr(llm.model_hint()))
e = llm.entry()
check("entry() 的 model 是字符串（扫到就用扫到的，扫不到允许留空）",
      isinstance(e.get("model"), str), e.get("model"))
check("entry() 的 base_url 带 /v1", e["base_url"] == "http://127.0.0.1:8686/v1", e["base_url"])
check("entry().managed=True（思考参数形状靠它）", e["managed"] is True)
check("entry() 预填 api_key=sk-local（本机不吃 key 也得给值）", e["api_key"] == "sk-local")
check("entry().label 用清单的中文名", e["label"] == "本地大模型", e["label"])
check("entry() 可覆盖模型名", llm.entry(model="别的.gguf")["model"] == "别的.gguf")

mini = llm.standalone_cfg()
check("standalone_cfg 的名字带 engine: 前缀（一眼看出不是用户手配的）",
      mini["provider"] == "engine:llama-server", mini["provider"])
act = cfgmod.active(mini)
check("config.active() 能原样读回（缺项自动回落，不炸）",
      act["base_url"] == "http://127.0.0.1:8686/v1"
      and act["model"] == mini["providers"]["engine:llama-server"]["model"]
      and act["name"] == "engine:llama-server", str(act.get("base_url")))
check("…read 回来的 temperature/request_timeout 也有值（不会给 None）",
      isinstance(act["temperature"], float) and isinstance(act["request_timeout"], int),
      f"{act['temperature']} / {act['request_timeout']}")

# ---------- 7. chat_stream 透传 ----------

class _Stub:
    def __init__(self):
        self.got = None

    def stream(self, messages, tool_schemas=None, **kw):
        self.got = (messages, tool_schemas, kw)
        return "正文", [{"id": "call_0", "type": "function",
                         "function": {"name": "t", "arguments": "{}"}}]


stub = _Stub()
ad = adapters.OpenAICompatChat(loads({"name": "s", "kind": "llm", "port": 1234}), client=stub)
msgs = [{"role": "user", "content": "hi"}]
schemas = [{"type": "function", "function": {"name": "t"}}]
seen = []
out = ad.chat_stream(msgs, schemas, on_delta=seen.append, thinking="low", on_usage=None)
check("返回值原样上来（文本 + tool_calls）",
      out[0] == "正文" and out[1][0]["function"]["name"] == "t", str(out))
check("messages / tool_schemas 逐字传下去", stub.got[0] is msgs and stub.got[1] is schemas)
check("回调与思考档位都透传（不自造协议）",
      stub.got[2].get("on_delta") is not None and stub.got[2].get("thinking") == "low",
      str(sorted(stub.got[2])))
check("client 属性给出实现层对象（默认才是 LLMClient，塞了桩就用桩）", ad.client is stub)

print()
if all(checks):
    print(f"引擎协议层（S8-3b）{len(checks)}/{len(checks)} 通过")
else:
    print(f"失败 {checks.count(False)} 项 / 共 {len(checks)}")
    sys.exit(1)
