"""配置读写。

优先级：内置 DEFAULTS < config/defaults.json < config/config.json

多服务商设计：providers 里每一项是一套独立的「地址 / 模型 / 密钥」，
provider 指向当前用哪一套。加新服务商只是往 providers 加一段，代码不用动。
密钥留空时读环境变量，例如 DeepSeek 读 DEEPSEEK_API_KEY。
"""
import copy
import json
import os
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = ROOT / "config"
CONFIG_FILE = CONFIG_DIR / "config.json"
DEFAULTS_FILE = CONFIG_DIR / "defaults.json"
DATA_DIR = ROOT / "data"
TOOLS_DIR = ROOT / "tools"

# 模型能力缺省值：没标过的模型按"支持工具、支持 JSON、不能看图"算，
# 保证老配置不会因为没写 model_caps 就突然失去工具。
CAPS_DEFAULT = {"tools": True, "json": True, "vision": False}

PRESETS = {
    "deepseek": {
        "label": "DeepSeek",
        "base_url": "https://api.deepseek.com/v1",
        "model": "deepseek-flash",
        "models": ["deepseek-flash", "deepseek-v4-pro"],
        "model_ctx": {
            "deepseek-flash": {"max_tokens": 128000, "reserve": 8000},
            "deepseek-v4-pro": {"max_tokens": 128000, "reserve": 16000},
        },
        "model_caps": {
            "deepseek-flash": {"tools": True, "json": True, "vision": True},
            "deepseek-v4-pro": {"tools": True, "json": True, "vision": False},
        },
        "api_key": "",
        "temperature": 0.3,
        "request_timeout": 120,
        "thinking": True,
    },
    "openai": {
        "label": "OpenAI",
        "base_url": "https://api.openai.com/v1",
        "model": "gpt-4o-mini",
        "models": ["gpt-4o-mini", "gpt-4o", "o4-mini"],
        "model_ctx": {
            "gpt-4o-mini": {"max_tokens": 128000, "reserve": 8192},
            "gpt-4o": {"max_tokens": 128000, "reserve": 8192},
            "o4-mini": {"max_tokens": 200000, "reserve": 16384},
        },
        "model_caps": {
            "gpt-4o-mini": {"tools": True, "json": True, "vision": True},
            "gpt-4o": {"tools": True, "json": True, "vision": True},
            "o4-mini": {"tools": True, "json": True, "vision": True},
        },
        "api_key": "",
        "temperature": 0.3,
        "request_timeout": 120,
        "thinking": False,
    },
    "ollama": {
        "label": "Ollama",
        "base_url": "http://127.0.0.1:11434/v1",
        "model": "qwen2.5:7b",
        "models": ["qwen2.5:7b"],
        "model_ctx": {
            "qwen2.5:7b": {"max_tokens": 32768, "reserve": 4096},
        },
        "model_caps": {
            "qwen2.5:7b": {"tools": True, "json": True, "vision": False},
        },
        "api_key": "ollama",
        "temperature": 0.6,
        "request_timeout": 600,
        "thinking": False,
    },
    "local": {
        "label": "本地 llama.cpp",
        "base_url": "http://127.0.0.1:8686/v1",
        # 服务在哪个 exe 上跑：换档时要靠它起进程，也靠这个名字认进程
        "server_exe": r"C:\llama.cpp\b13171\llama-server.exe",
        "threads": 6,
        # 档位：一个 gguf 一套启动参数。换档 = 停旧的、起新的、等真就绪（core/llamasrv.py）
        "profiles": {
            "Qwen4-35B": {
                "model": (r"D:\AI-Models\unsloth__Qwen4-35B-A3B-GGUF\UD-Q4_K_M"
                          r"\Qwen4-35B-A3B-UD-Q4_K_M-00001-of-00002.gguf"),
                "mmproj": (r"D:\AI-Models\unsloth__Qwen4-35B-A3B-GGUF\UD-Q4_K_M"
                           r"\mmproj-F16.gguf"),
                "port": 8686,
                "ctx": 131072,
                "ngl": 999,
                "no_think": False,
                "vision": True,
                "reasoning_budget": -1,
                "load_timeout": 420,
                "note": "硬骨头：35GB / 128K / 约 1.4 tok/s，能真看图，会吃满内存",
                "extra": ["--n-cpu-moe", "40", "--moe-cache-mib", "5120",
                          "--load-mode", "none", "--fit", "off", "--reasoning", "auto"],
            },
            "Qwen4-35B-IQ2XS": {
                "model": (r"D:\AI-Models\unsloth__Qwen4-35B-A3B-GGUF\UD-IQ2_XS"
                          r"\Qwen4-35B-A3B-UD-IQ2_XS-00001-of-00002.gguf"),
                "port": 8686,
                "ctx": 32768,
                "ngl": 999,
                "no_think": False,
                "vision": False,
                "reasoning_budget": -1,
                "load_timeout": 600,
                "note": "主力干活：22.8GB / 32K / 18-26 tok/s，会拆步骤、工具挑得省",
                "extra": ["--n-cpu-moe", "24", "--moe-cache-mib", "3072",
                          "--load-mode", "none", "--fit", "off", "--reasoning", "auto"],
            },
        },
        "model": "qwen4",
        "models": ["qwen4"],
        "model_ctx": {
            "qwen4": {"max_tokens": 32768, "reserve": 4096},
        },
        "model_caps": {
            "qwen4": {"tools": True, "json": True, "vision": False},
        },
        "api_key": "sk-local",
        "temperature": 0.6,
        "request_timeout": 600,
        "thinking": False,
        "no_think": True,           # 本地 Qwen3 系：软关思考，工具调用更快更干净
    },
    "custom": {
        "label": "自定义",
        "base_url": "",
        "model": "",
        "models": [],
        "model_ctx": {},
        "api_key": "",
        "temperature": 0.6,
        "request_timeout": 300,
        "thinking": False,
    },
}

DEFAULTS = {
    "provider": "local",
    "providers": {
        "local": copy.deepcopy(PRESETS["local"]),
        "deepseek": copy.deepcopy(PRESETS["deepseek"]),
    },
    "max_steps": 8,
    "access": "standard",       # read / standard / full，见 core/tools/registry.py
    "work_dir": str(Path.home()),
    "enable_shell": False,
    "confirm_danger": True,     # 危险工具执行前弹窗确认
    "context": {                # 上下文预算：超了自动丢最老的几轮
        "max_tokens": 60000,
        "reserve": 8000,
        "min_keep": 2,
    },
    # 工具开关按服务商各存一份：本地小模型工具少反而选得准，云端可以全开。
    # 结构是 {服务商名: [停用的工具名]}，没配过的那档就是全开。
    "tools": {"disabled": {}, "lazy": True},
    "mcp": {                    # 外部 MCP server：命令 + 参数，见 core/mcp.py
        "servers": {},
    },
    "web": {                    # 联网搜索：默认打本机自建的 SearXNG
        "searxng_url": "http://127.0.0.1:8888",
        "autostart": True,      # 开着的时候，8888 没响应就自己拉起来
        "home": r"D:\searxng",  # SearXNG 源码目录（run.py / settings.yml 在这）
        "max_results": 8,
        "show_engine": True,
    },
    "ui": {"font_size": 13, "window": [1240, 780], "thinking": False},
}

# 工具懒加载的默认基础组：一轮里最常动的几组。
# 挂起那几组（desktop / ui / flow / job / mcp:browser / mcp:demo）合计 8.1K token，
# 占全部工具说明书的 52%，却是一轮里最少用到的——真要用了 enable_group 一句话揽回来。
LAZY_BASE = ("fs", "ask", "plan", "code", "meta", "text", "memory", "web", "shell")


def lazy_groups(cfg: dict, name: str = None):
    """这一轮先下发哪几组工具。None = 全量下发（老行为）。

    config.json → tools.lazy 的三种写法：
        false            关掉懒加载，69 个全下发
        ["fs", "ask"]    自己定基础组
        不写 / true      用 LAZY_BASE
    """
    raw = (cfg.get("tools") or {}).get("lazy", True)
    if raw is False:
        return None
    if isinstance(raw, (list, tuple)) and raw:
        return {str(x) for x in raw}
    return set(LAZY_BASE)


def _read(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _migrate(cfg: dict) -> dict:
    """把老的扁平配置（base_url / model / api_key）搬进 providers。"""
    providers = cfg.get("providers")
    if not isinstance(providers, dict):
        providers = {}
    if cfg.get("base_url") and "local" not in providers:
        providers["local"] = {
            "label": "本地 llama.cpp",
            "base_url": cfg["base_url"],
            "model": cfg.get("model", ""),
            "api_key": cfg.get("api_key", ""),
            "temperature": cfg.get("temperature", 0.6),
            "request_timeout": cfg.get("request_timeout", 600),
        }
    cfg["providers"] = providers
    if cfg.get("provider") not in providers:
        cfg["provider"] = next(iter(providers)) if providers else "local"

    # 工具开关原先是一份全局列表，现在改成按服务商各存一份。
    # 老配置原样保留不了——归到当前在用的那档，其余档默认全开
    # （用户的心思就是「本地省着开、云端全开」，默认值正好合上）。
    tools_cfg = cfg.get("tools")
    if not isinstance(tools_cfg, dict):
        tools_cfg = {}
    dis = tools_cfg.get("disabled")
    if isinstance(dis, list):
        tools_cfg["disabled"] = {cfg["provider"]: list(dis)} if dis else {}
    elif not isinstance(dis, dict):
        tools_cfg["disabled"] = {}
    cfg["tools"] = tools_cfg
    return cfg


def tool_switch(cfg: dict, provider: str = None) -> list:
    """某个服务商这档的停用清单。没配过的档就是空（全开）。"""
    d = (cfg.get("tools") or {}).get("disabled")
    if isinstance(d, list):          # 没走迁移的老结构，直接认
        return list(d)
    prov = provider or cfg.get("provider") or "local"
    return list((d or {}).get(prov) or [])


def set_tool_switch(cfg: dict, names, provider: str = None) -> None:
    """改某一档的停用清单；别的档一个字都不动。"""
    d = (cfg.get("tools") or {}).get("disabled")
    if isinstance(d, list):
        d = {cfg.get("provider") or "local": d}
    elif not isinstance(d, dict):
        d = {}
    prov = provider or cfg.get("provider") or "local"
    d[prov] = sorted(set(names))
    cfg.setdefault("tools", {})["disabled"] = d


def load() -> dict:
    cfg = copy.deepcopy(DEFAULTS)
    for src in (_read(DEFAULTS_FILE), _read(CONFIG_FILE)):
        for k, v in src.items():
            if k == "providers" and isinstance(v, dict):
                # 服务商按名字合并，新加的能力字段（thinking 等）不会因为
                # 用户的老 config 缺项就被抹掉
                for name, item in v.items():
                    if isinstance(item, dict) and isinstance(cfg["providers"].get(name), dict):
                        cfg["providers"][name] = {**cfg["providers"][name], **item}
                    else:
                        cfg["providers"][name] = item
            elif isinstance(v, dict) and isinstance(cfg.get(k), dict):
                cfg[k] = {**cfg[k], **v}        # ui / context / tools 同理
            else:
                cfg[k] = v
    # 浏览器的下载夹和会话产物目录都在 data 下，得进「文件工具能碰的目录」名单，
    # 否则模型下完文件读不了自己刚下的东西、也写不进自己的产物目录（第八十刀）。
    # 用户另配的照样并进来。
    extra = [str((DATA_DIR / "downloads")), str((DATA_DIR / "artifacts"))]
    for x in cfg.get("extra_roots") or []:
        s = str(x)
        if s not in extra:
            extra.append(s)
    cfg["extra_roots"] = extra
    return _migrate(cfg)


def save(cfg: dict) -> None:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    CONFIG_FILE.write_text(
        json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def active(cfg: dict) -> dict:
    """当前服务商的完整参数，缺项回落到顶层与默认值。"""
    providers = cfg.get("providers") or {}
    name = cfg.get("provider") or "local"
    p = dict(providers.get(name) or {})

    p["base_url"] = p.get("base_url") or cfg.get("base_url", "")
    p["model"] = p.get("model") or cfg.get("model", "")
    p["api_key"] = p.get("api_key") or ""
    p["temperature"] = float(p.get("temperature", cfg.get("temperature", 0.6)))
    p["request_timeout"] = int(p.get("request_timeout", cfg.get("request_timeout", 600)))

    # 这家下面配过哪些模型；当前用的那个永远排第一，切起来才顺手
    models = [m for m in (p.get("models") or []) if m]
    if p["model"] and p["model"] in models:
        models.remove(p["model"])
    if p["model"]:
        models.insert(0, p["model"])
    p["models"] = models or ([p["model"]] if p["model"] else [])

    if not p["api_key"]:
        p["api_key"] = os.environ.get(f"{name.upper()}_API_KEY", "")

    p["name"] = name
    p["label"] = p.get("label") or name
    return p


def no_think(cfg: dict) -> bool:
    """要不要在 system 末尾挂一个 /no_think。

    Qwen3 家族自带"思考开关"：默认先把推理写一大段再动手。Agent 每一步都在等，
    这笔账很贵——实测同一道工具题（点「保存」）：
        开着思考 6.4 秒 318 token，还顺手多调了一个没用的工具；
        挂 /no_think 1.5 秒 32 token，调对了、只调一次。
    多轮收尾也只要 0.4 秒。所以本地通道默认关掉。

    只有认这个软开关的模型才该开：对不认的模型（Qwen2.5、DeepSeek 等），
    "/no_think" 就是六个普通字符，会平白污染 system。所以做成一档配置，别自动猜。
    """
    return bool(active(cfg).get("no_think", False))


# ---------- 每个模型各记一档窗口 ----------
# 全局 context.max_tokens 只能有一个值，可模型窗口差别很大（本地 32K / DeepSeek 64K /
# GPT-4o 128K）。所以按 "服务商 + 模型" 各记一份，切到哪个就套哪份。

def short_model(name: str) -> str:
    """给界面看的短名字。

    llama.cpp 的模型 id 是完整 gguf 路径（八十来个字符），直接塞进下拉框
    能把整行撑爆。这里只负责"显示"，真值仍然用全名——发请求时认全名。
    """
    if not name:
        return ""
    if "\\" in name or "/" in name:
        base = name.replace("\\", "/").rsplit("/", 1)[-1]
        base = re.sub(r"-(\d{5})-of-\d{5}\.gguf$", "", base, flags=re.I)
        base = re.sub(r"\.gguf$", "", base, flags=re.I)
        return base or name
    return name if len(name) <= 28 else name[:26] + "…"


def model_ctx(cfg: dict, name: str = None, model: str = None) -> dict:
    """这个模型记过的窗口设置；没记过返回空 dict。"""
    if name is None:
        p = active(cfg)
    else:
        p = dict((cfg.get("providers") or {}).get(name) or {})
    key = model if model is not None else (p.get("model") or "")
    rec = (p.get("model_ctx") or {}).get(key)
    if not isinstance(rec, dict):
        return {}
    out = {}
    try:
        if rec.get("max_tokens"):
            out["max_tokens"] = int(rec["max_tokens"])
        if rec.get("reserve"):
            out["reserve"] = int(rec["reserve"])
    except (TypeError, ValueError):
        return {}
    return out


def set_model_ctx(cfg: dict, name: str, model: str,
                  max_tokens: int, reserve: int) -> None:
    if not (name and model):
        return
    p = cfg.setdefault("providers", {}).setdefault(name, {})
    p.setdefault("model_ctx", {})[model] = {
        "max_tokens": int(max_tokens), "reserve": int(reserve),
    }


def apply_model_ctx(cfg: dict, name: str = None, model: str = None) -> bool:
    """切模型时把它的窗口套进全局 context。返回有没有套上。"""
    rec = model_ctx(cfg, name, model)
    if not rec.get("max_tokens"):
        return False
    ctx = cfg.setdefault("context", {})
    ctx["max_tokens"] = rec["max_tokens"]
    ctx["reserve"] = min(int(rec.get("reserve", ctx.get("reserve", 8000))),
                         max(1000, rec["max_tokens"] - 4000))
    return True


def model_caps(cfg: dict, name: str = None, model: str = None) -> dict:
    """这个模型能干哪些事。没标过的按 CAPS_DEFAULT，老配置不会突然失去工具。"""
    if name is None:
        p = active(cfg)
    else:
        p = dict((cfg.get("providers") or {}).get(name) or {})
    key = model if model is not None else (p.get("model") or "")
    rec = (p.get("model_caps") or {}).get(key)
    out = dict(CAPS_DEFAULT)
    if isinstance(rec, dict):
        for k in out:
            if k in rec:
                out[k] = bool(rec[k])
    return out


def set_model_caps(cfg: dict, name: str, model: str, caps: dict) -> None:
    if not (name and model):
        return
    p = cfg.setdefault("providers", {}).setdefault(name, {})
    cur = p.setdefault("model_caps", {}).setdefault(model, dict(CAPS_DEFAULT))
    for k in CAPS_DEFAULT:
        if k in caps:
            cur[k] = bool(caps[k])


def data_dir(*parts: str) -> Path:
    p = DATA_DIR.joinpath(*parts)
    p.mkdir(parents=True, exist_ok=True)
    return p


# ── 跨会话记忆要不要带进 system prompt ──
# 三档：full（结论 + 最近几个会话）/ facts（只带结论）/ off（不注入，工具仍可用）
# 按服务商分档——本地 35B 嫌吵就关，云端窗口大就全带，跟 tools.disabled 一个路子。
MEMORY_MODES = ("full", "facts", "off")
MEMORY_MODE_LABELS = {
    "full": "全带：结论 + 最近几个会话",
    "facts": "只带结论（不列最近会话）",
    "off": "关：不往上下文里放，工具照旧能用",
}


def memory_mode(cfg: dict, name: str = None) -> str:
    """这一档要不要把跨会话记忆带进 system prompt。

    老结构写成单个字符串也认；没配过一律 full——
    默认关掉的功能，用户永远想不起来它存在。
    """
    raw = (cfg or {}).get("memory")
    val = raw.get("inject") if isinstance(raw, dict) else raw
    if isinstance(val, dict):
        val = val.get(name or (cfg or {}).get("provider") or "local")
    return val if val in MEMORY_MODES else "full"


def set_memory_mode(cfg: dict, mode: str, name: str = None) -> dict:
    """写回某一个服务商的档，别把别的档冲掉。返回改好的 memory 段。"""
    if mode not in MEMORY_MODES:
        mode = "full"
    mem = dict((cfg or {}).get("memory") or {})
    raw = mem.get("inject")
    cur = dict(raw) if isinstance(raw, dict) else {}
    cur[name or (cfg or {}).get("provider") or "local"] = mode
    mem["inject"] = cur
    return mem
