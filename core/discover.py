"""一键接管：把一个 OpenAI 兼容服务的清单、窗口、能力一次问清楚。

三层取证，能问到的绝不猜：

1. `GET /models`      → 模型清单（凡是 OpenAI 兼容的都支持）
2. `GET /props`       → llama.cpp 报的真实窗口 `n_ctx`
   `POST /api/show`   → Ollama 报的 `context_length`
3. 都没有就查内置知识表，再没有就按 32K 保守算（并在结果里标明是猜的）

工具能力只能实测：给它一个必须调工具的问题，看返回里有没有 `tool_calls`。
"""

import json
import re
import urllib.error
import urllib.request

DEFAULT_CTX = 32768
DEFAULT_RESERVE = 4096

# 猜窗口用的知识表：按顺序匹配模型名里的片段（小写）。只当兜底，服务端报数优先。
KNOWN_CTX = [
    ("deepseek-flash", 128000),      # V4.1 官方标 1M，这里按 128K 保守估
    ("deepseek-v4-pro", 128000),     # 同上
    ("deepseek-reasoner", 64000),
    ("deepseek", 64000),
    ("gpt-4o", 128000),
    ("gpt-4.1", 1047576),
    ("o4", 200000),
    ("o3", 200000),
    ("kimi", 131072),
    ("moonshot", 131072),
    ("glm-4", 131072),
    ("llama-3", 131072),
    ("qwen2.5", 32768),
    ("qwen3", 32768),
    ("qwen", 32768),
    ("minicpm", 32768),
    ("mistral", 32768),
]

VISION_HINTS = ("vision", "-vl", "vl-", "4o", "omni", "llava", "minicpm-v", "gemma3")


def _get(url: str, key: str, timeout: float = 10) -> dict:
    req = urllib.request.Request(
        url, headers={"Authorization": f"Bearer {key or 'sk-local'}"})
    from . import httpopener
    with httpopener.open(url, req, timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def _post(url: str, key: str, body: dict, timeout: float = 10) -> dict:
    req = urllib.request.Request(
        url, data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json",
                 "Authorization": f"Bearer {key or 'sk-local'}"},
        method="POST")
    from . import httpopener
    with httpopener.open(url, req, timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def list_models(base_url: str, api_key: str = "", timeout: float = 10) -> list:
    """服务端支持哪些模型名。取不到会抛异常（survey 需要据此报错）。"""
    data = _get(base_url.rstrip("/") + "/models", api_key, timeout)
    return _parse_models(data)


def _parse_models(data: dict) -> list:
    out = []
    for m in (data.get("data") or data.get("models") or []):
        mid = m.get("id") or m.get("name")
        if mid and mid not in out:
            out.append(mid)
    return out


def safe_list_models(base_url: str, api_key: str = "",
                     timeout: float = 6.0) -> list:
    """菜单用的兜底版：服务没起 / 连不上 / 鉴权不过 / 不是 OpenAI 兼容口，
    都返回空列表，不抛异常。失败时上层回退手写列表。"""
    root = str(base_url or "").rstrip("/")
    if not root:
        return []
    base = root[:-3] if root.endswith("/v1") else root
    for url in dict.fromkeys((root + "/models", base + "/models")):
        try:
            names = _parse_models(_get(url, api_key, timeout))
            if names:
                return names
        except Exception:                                  # noqa: BLE001
            continue
    return []


def merge_models(handwritten, probed) -> list:
    """手写清单 ∪ 探测结果，去重保序；探测到的排在手写后面。"""
    out = []
    for n in list(handwritten or []) + list(probed or []):
        if n and n not in out:
            out.append(n)
    return out


def served_model(base_url: str, api_key: str = "", timeout: float = 2.5) -> dict:
    """服务端此刻真正加载的是哪个模型。

    配置里写的那个名字是"我们想让它跑哪个"，它在界面上是不会动的；可 8686
    上实际跑什么——换了档、被另一个启动器拉起、跑了另一个量化——只有服务端
    自己知道。所以要显示模型名，就去问它一次，别信配置文件。

    返回 {} 表示问不到（没起、端口不对、不是 OpenAI 兼容口）。
    """
    try:
        d = _get(base_url.rstrip("/") + "/models", api_key, timeout)
    except Exception:                                  # noqa: BLE001
        return {}
    arr = d.get("data") or d.get("models") or []
    m = arr[0] if arr and isinstance(arr[0], dict) else {}
    if not m:
        return {}
    mid = str(m.get("id") or m.get("name") or "")
    meta = m.get("meta") or {}
    arch = m.get("architecture") or {}
    # llama.cpp 的 meta.ftype 是 "IQ2_XS - 2.3125 bpw"，前半段正是量化档
    quant = str(meta.get("ftype") or "").split(" - ")[0].strip()
    fn = mid.replace("\\", "/").rsplit("/", 1)[-1]
    if not quant and fn:
        hit = re.search(r"(UD-)?(I?Q\d[\w_]*|F16|F32|BF16)", fn, re.I)
        if hit:
            quant = (hit.group(1) or "") + hit.group(2)
    mods = [str(x).lower() for x in (arch.get("input_modalities") or [])]
    return {
        "file": fn,
        "quant": quant,
        "n_ctx": int(meta.get("n_ctx") or 0),
        "vision": "image" in mods,
    }


def served_summary(info: dict) -> str:
    """把 served_model 的结果压成界面上一行：`IQ2_XS · 32K · 纯文本`。"""
    if not info:
        return ""
    bits = []
    if info.get("quant"):
        bits.append(str(info["quant"]))
    n = int(info.get("n_ctx") or 0)
    if n:
        bits.append(f"{round(n / 1024)}K" if n >= 1024 else str(n))
    bits.append("能看图" if info.get("vision") else "纯文本")
    return " · ".join(bits)


def same_quant(configured: str, quant: str) -> bool:
    """配置里那个名字是否已经写着这个量化档。

    `Qwen4-35B-A3B-UD-Q4_K_M` 含 `Q4_K_M` 就算对得上；服务端报 IQ2_XS
    而对不上，就是界面该标「⚠ 实跑」的情况。剥掉 UD- 前缀再比——它常在
    文件名里、不一定跟着短名走。
    """
    q = (quant or "").upper().replace("-", "_").replace("UD_", "")
    c = (configured or "").upper().replace("-", "_").replace("UD_", "")
    if not q:
        return True
    return q in c


_props_cache = {}


def server_props(base_url: str, api_key: str = "", timeout: float = 5) -> dict:
    """/props 问一次就记住——它跟具体模型无关，别每个模型都去敲。

    这也是最靠得住的一份自述：n_ctx 是真实 --ctx-size，modalities 是
    到底加载没加载视觉塔（mmproj），都比按模型名猜准。
    """
    root = base_url.rstrip("/")
    if root in _props_cache:
        return _props_cache[root]
    # llmam.cpp 的 /props 挂在根上，不认 /v1/props；两种都试一下
    base = root[:-3] if root.endswith("/v1") else root
    d = {}
    for url in dict.fromkeys([root + "/props", base + "/props"]):
        try:
            d = _get(url, api_key, timeout)
            if d:
                break
        except Exception:
            continue
    _props_cache[root] = d
    return d


def forget_props(base_url: str = "") -> None:
    """丢掉 /props 的缓存。换档、重启引擎、重载视觉塔之后，旧账会骗人：

    缓存里记着「没带视觉塔」，引擎其实已经挂上 mmproj 了，看图那一栏就永远
    停在"不能"；反过来更要命——缓存说能看，引擎这次没带，塞图直接 500。
    base_url 留空就全清。
    """
    if not base_url:
        _props_cache.clear()
        return
    _props_cache.pop(str(base_url).rstrip("/"), None)


def server_ctx(base_url: str, api_key: str = "",
               model: str = "", timeout: float = 5):
    """服务端自己报的窗口。返回 (tokens, 来源说明)；问不到返回 (None, "")。"""
    root = base_url.rstrip("/")

    # llama.cpp：/props 里 default_generation_settings.n_ctx 就是 --ctx-size
    d = server_props(base_url, api_key, timeout)
    gen = (d.get("default_generation_settings") or {})
    n = gen.get("n_ctx") or d.get("n_ctx")
    if n:
        return int(n), "llama.cpp /props"

    # Ollama：/api/show 的 model_info 里有 <arch>.context_length
    base = root[:-3] if root.endswith("/v1") else root
    if model:
        try:
            d = _post(base + "/api/show", api_key, {"name": model}, timeout)
            info = d.get("model_info") or {}
            for k, v in info.items():
                if str(k).endswith("context_length") and v:
                    return int(v), "Ollama /api/show"
        except Exception:
            pass
    return None, ""


def server_vision(base_url: str, api_key: str = "", timeout: float = 5):
    """服务端到底能不能看图。返回 (True/False/None, 来源说明)。

    llama.cpp 加载了 mmproj 就会在 /props 里报 modalities.vision=true，
    这比"名字里有没有 vl / vision"这种猜法可靠得多——它就明摆着告诉你。
    """
    mod = (server_props(base_url, api_key, timeout) or {}).get("modalities")
    if isinstance(mod, dict) and "vision" in mod:
        return bool(mod["vision"]), "服务端 /props 报的 modalities"
    return None, ""


def known_ctx(model: str):
    """按名字猜窗口，猜不到返回 None。"""
    low = (model or "").lower()
    for frag, n in KNOWN_CTX:
        if frag in low:
            return n
    return None


def guess_vision(model: str) -> bool:
    low = (model or "").lower()
    return any(h in low for h in VISION_HINTS)


def probe_tools(base_url: str, api_key: str = "", model: str = "",
                timeout: float = 60.0):
    """实测会不会调工具。返回 (bool, 说明)。"""
    from .client import LLMClient

    cfg = {"provider": "probe", "providers": {"probe": {
        "label": "probe", "base_url": base_url, "model": model,
        "api_key": api_key or "sk-local", "temperature": 0.0,
        "request_timeout": timeout, "thinking": False,
    }}}
    tools = [{"type": "function", "function": {
        "name": "get_time", "description": "获取当前时间",
        "parameters": {"type": "object", "properties": {}, "required": []}}}]
    msgs = [{"role": "user",
             "content": "现在几点了？必须调用 get_time 工具查，不要直接猜。"}]
    try:
        text, calls = LLMClient(cfg).stream(msgs, tools, thinking=False)
    except Exception as e:
        return False, f"请求失败：{e}"
    if calls:
        names = "、".join((c.get("function") or {}).get("name") or "?" for c in calls)
        return True, f"返回了 tool_calls：{names}"
    return False, f"没调工具，只回了话：{(text or '（空）')[:80]}"


def survey(base_url: str, api_key: str = "", models: list = None,
           probe_ctx: bool = True, probe_tool_for: list = None,
           timeout: float = 10.0, on_step=None) -> dict:
    """把一家服务扫一遍，返回报告（不改任何配置）。

    models         要纳管的模型名；None 表示服务端全给什么就纳什么
    probe_ctx      是否逐个问服务端窗口（本地服务很快）
    probe_tool_for 对哪些模型实测工具能力（每个都发一次极小请求）
    on_step(msg)   进度回调，界面用来更新提示
    """
    def step(msg):
        if on_step:
            on_step(msg)

    step("拉取模型清单…")
    names = list(models) if models is not None else list_models(base_url, api_key, timeout)
    if not names:
        raise RuntimeError("服务端没返回任何模型名")

    out = {"models": [], "ctx": {}, "ctx_src": {}, "caps": {}, "vis_src": {}}

    _props_cache.clear()                 # 服务可能刚重启过，别拿上次的 n_ctx

    # llama.cpp 的 /props 与具体模型无关，先问一次就够，别每个模型都去敲
    common_ctx, common_src = (None, "")
    common_vis, common_vis_src = (None, "")
    if probe_ctx:
        step("问服务端窗口…")
        common_ctx, common_src = server_ctx(base_url, api_key, "", min(timeout, 5))
        common_vis, common_vis_src = server_vision(base_url, api_key, min(timeout, 5))

    for i, name in enumerate(names, 1):
        step(f"探测窗口 {i}/{len(names)}：{name}")
        ctx, src = common_ctx, common_src
        if not ctx and probe_ctx:
            ctx, src = server_ctx(base_url, api_key, name, min(timeout, 5))
        if not ctx:
            guess = known_ctx(name)
            if guess:
                ctx, src = guess, "内置知识表（猜的）"
            else:
                ctx = DEFAULT_CTX
                src = "按 32K 保守算（猜的）"
        if common_vis is None:
            vis, vis_src = guess_vision(name), "按模型名猜的"
        else:
            vis, vis_src = common_vis, common_vis_src
        out["models"].append(name)
        out["ctx"][name] = int(ctx)
        out["ctx_src"][name] = src
        out["caps"][name] = {
            "tools": True,               # 没实测的按支持算，实测会改
            "json": True,
            "vision": vis,
        }
        out["vis_src"][name] = vis_src

    for name in (probe_tool_for or []):
        if name not in out["caps"]:
            continue
        step(f"实测工具调用：{name}")
        ok_tools, why = probe_tools(base_url, api_key, name, timeout=60)
        out["caps"][name]["tools"] = ok_tools
        out["caps"][name]["_why"] = why

    step("扫描完成")
    return out
