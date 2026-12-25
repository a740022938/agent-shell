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

# 产品名与版本号：窗口标题 / 关于展示统一从这里取，发版只动这一处。
APP_NAME = "Agent Shell"
APP_VERSION = "1.0.0"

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
        # 起引擎的不在这儿：exe 路径、gguf、ctx、ngl、--n-cpu-moe 这些启动参数
        # 归启动器或插头管，这个程序只认 base_url + model。老配置里还留着
        # server_exe / profiles / threads 也没事——代码不读它们了，不影响连接。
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
    "tools": {"disabled": {}, "lazy": True,
              "scheduler": {"cache": True, "retry": True,
                            "timeout": {"read": 30, "write": 120, "exec": 120}},
              "exec": {"memory_mb": 0,
                       "default_timeout": 120,   # 前台命令默认超时秒
                       "max_timeout": 300,       # 单命令超时上限秒
                       "max_out": 6000,          # 前台输出截断字符
                       "background_timeout": 3600,  # 后台命令默认超时秒
                       "text_keep": 600}},       # 后台/回执截断字符
    "mcp": {                    # 外部 MCP server：命令 + 参数，见 core/mcp.py
        "servers": {},
    },
    "web": {                    # 联网搜索：默认打本机自建的 SearXNG
        "searxng_url": "http://127.0.0.1:8888",
        "autostart": True,      # 开着的时候，8888 没响应就自己拉起来
        "home": "~/searxng",  # SearXNG 源码目录（run.py / settings.yml 在这）
        "max_results": 8,
        "show_engine": True,
    },
    "ui": {"font_size": 13, "window": [1240, 780], "thinking": False},
    # 后台任务外送通知：托盘气泡 + 提示音。tray/sound 各管一路，设置里可关。
    "notify": {"tray": True, "sound": True},
    # 手机局域网接入：同一 WiFi 下浏览器扫码/输地址连本机；token 空则运行时随机。
    "phone": {"enabled": False, "host": "0.0.0.0", "port": 8765, "token": ""},
    # 自治长程任务：标准档护栏。max_tokens=0 表示按上下文长度自动算；
    # 普通聊天的 max_steps=8 不受这里影响，自治单轮步长单独走 autonomous.max_steps。
    "autonomous": {
        "max_seconds": 7200,      # 总时长 2 小时
        "max_rework": 5,          # 最大回炉次数
        "max_steps": 20,          # 单轮步长（一轮内工具调用上限）
        "max_total_steps": 0,     # 跨轮累计工具步数全局上限，0=不判总步数
        "max_stuck": 3,           # 同一动作+同一报错连续几次判死循环
        "max_empty": 2,           # 连续几轮空回判卡死
        "max_stall": 3,           # 连续几轮没落新产物判原地打转，0=不判
        "max_tokens": 0,          # 总 token 预算，0=按上下文自动
        "round_pause": 3,         # 轮间停顿秒数（自治降速，不挤前台）
    },
}

# 工具懒加载的默认基础组：一轮里最常动的几组。
# 挂起那几组（desktop / ui / flow / job / mcp:browser / mcp:demo）合计 8.1K token，
# 占全部工具说明书的 52%，却是一轮里最少用到的——真要用了 enable_group 一句话揽回来。
LAZY_BASE = ("fs", "ask", "plan", "code", "meta", "text", "memory", "web", "shell", "system")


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
    extra.extend(_builtin_local_roots())
    for x in cfg.get("extra_roots") or []:
        s = os.path.expandvars(str(x))
        if s not in extra:
            extra.append(s)
    cfg["extra_roots"] = extra
    return _migrate(cfg)


def _builtin_local_roots() -> list:
    """本机该被文件工具碰的目录：排障要读自己壳的代码/工具定义，也要读本机各
    AI 链路的配置和日志。按现路径 / 环境变量现取，目录不存在就不并进来（换机器 /
    卸了引擎都不报错）。不整盘放开 AppData，权重大盘也不放进名单。"""
    roots = []
    # 壳自身代码目录：翻工具定义、默认配置排障时，不该被围栏挡在自己壳外。
    if ROOT.is_dir():
        roots.append(str(ROOT))
    candidates = []
    local = os.environ.get("LOCALAPPDATA")
    if local:
        candidates.append(Path(local) / "Strata")     # 新链路引擎配置/日志
    candidates.append(Path(r"C:\llama.cpp"))          # 旧 llama.cpp 面板（存在才并）
    for p in candidates:
        if p.is_dir():
            roots.append(str(p))
    return roots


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


def remember_caps(name: str, model: str, caps: dict) -> bool:
    """把一条实测结果只并进**磁盘上**的 config.json 的那一个格子。

    为什么不直接 `save(cfg)`：内存里的 cfg 可能是一份拼出来的副本（测试、
    脚本、另一个服务商的草稿），整份 dump 回去等于拿假配置盖掉用户的真配置。
    这里读盘、只改 `providers.<name>.model_caps.<model>`，别的原样留着。
    """
    if not (name and model and isinstance(caps, dict)):
        return False
    disk = _read(CONFIG_FILE)
    if not isinstance(disk, dict):
        return False
    p = ((disk.get("providers") or {}).get(name))
    if not isinstance(p, dict):
        return False
    cur = p.setdefault("model_caps", {}).setdefault(model, dict(CAPS_DEFAULT))
    for k in CAPS_DEFAULT:
        if k in caps:
            cur[k] = bool(caps[k])
    try:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        CONFIG_FILE.write_text(
            json.dumps(disk, ensure_ascii=False, indent=2), encoding="utf-8")
        return True
    except Exception:                                  # noqa: BLE001
        return False


def data_dir(*parts: str) -> Path:
    p = DATA_DIR.joinpath(*parts)
    p.mkdir(parents=True, exist_ok=True)
    return p


# ── 执行资源阈值：缺省回落现有硬编码，读不到配置不炸 ──
_EXEC_DEFAULTS = {
    "default_timeout": 120,
    "max_timeout": 300,
    "max_out": 6000,
    "background_timeout": 3600,
    "text_keep": 600,
}


# 阈值类型：超时类按下限 1 秒收口，截断 / 保留长度类按下限 0 收口。
# 配置写成负数 / 脏值时在出口夹紧，不把负值传进 communicate(timeout) 或截断切片。
_TIMEOUT_KEYS = {"default_timeout", "max_timeout", "background_timeout"}
_LEN_KEYS = {"max_out", "text_keep"}


def exec_cfg(key: str, fallback: int | None = None) -> int:
    """读 tools.exec 下的整数阈值；缺省/读不到回落 _EXEC_DEFAULTS 或 fallback。

    出口按阈值类型按下限夹紧：超时类 ≥1 秒，长度类 ≥0；非数字 / 空值回落默认。
    """
    floor = 1 if key in _TIMEOUT_KEYS else 0
    try:
        cfg = load()
        exec_cfg = (cfg.get("tools") or {}).get("exec") or {}
        raw = exec_cfg.get(key)
        val = int(raw) if raw is not None else None
        if val is not None:
            return val if val >= floor else floor
        return _EXEC_DEFAULTS.get(key, fallback if fallback is not None else 0)
    except (TypeError, ValueError, OSError):
        return _EXEC_DEFAULTS.get(key, fallback if fallback is not None else 0)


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
