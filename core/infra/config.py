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
import threading
from pathlib import Path

from core.infra import dpapi
from core.infra.home import ROOT as _SHELL_ROOT

# 壳根统一从 core.infra.home 来：打包态是 exe 同级，不是 PyInstaller 的 _internal。
ROOT = Path(_SHELL_ROOT)
CONFIG_DIR = ROOT / "config"
CONFIG_FILE = CONFIG_DIR / "config.json"
DEFAULTS_FILE = CONFIG_DIR / "defaults.json"
DATA_DIR = ROOT / "data"
TOOLS_DIR = ROOT / "tools"

# 产品名与版本号：窗口标题 / 关于展示统一从这里取，发版只动这一处。
APP_NAME = "Halm"
APP_VERSION = "1.1.9"

# 模型能力缺省值：没标过的模型按"支持工具、支持 JSON、不能看图"算，
# 保证老配置不会因为没写 model_caps 就突然失去工具。
# effort：这个模型认不认 `reasoning_effort`（低/中/高那三档靠它说话）。
# 默认 False——不认的模型收到这个字段是 400，宁可少一档也别撞墙。
CAPS_DEFAULT = {"tools": True, "json": True, "vision": False, "effort": False}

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
        #
        # 出厂不带任何模型名（2027-01-02）：以前这里写死 `qwen4`，于是每台新机器、
        # 每次重置都会长出一条本机根本没有的模型，用户还得手工去删。模型名由
        # 「探一下服务端」按 llama-server 实际报的名字填（那才是能用的那个）。
        "model": "",
        "models": [],
        "model_ctx": {},
        "model_caps": {},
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
    # 工作目录（#51）：给的是「文档\Halm」这个子目录，不是整个用户家目录——
    # 家目录下有浏览器档案、密钥、别家软件的配置，一次 full 权限就把它们全交出去，
    # 面太宽。默认值只用于首次运行，用户改过的值一个字节都不动。
    "work_dir": str(Path.home() / "Documents" / "Halm"),
    # 模型权重放哪儿（S7m-2c-3）：manifest 里的 `${MODELS}` 占位就吃这一条。
    # 默认给壳内正式仓 `<壳根>/models`，写 `${ROOT}` 占位而不是盘符：
    # 老值 `D:\AI-Models` 是没有 D 盘的机器上一装就废的那条（#40 / #51），
    # 而写死盘符的默认值换台电脑就得回来手改。
    "models_dir": "${ROOT}/models",
    # 另外几个模型目录（S7m-2c-9）：壳自带的 models_dir 永远是第一根，这些排在后面。
    # 加一个盘/文件夹就是往这一行里多写一个路径，引擎的「模型」下拉里就多出一批。
    # 默认给壳内正式仓 `<宿主>/models`：下载器按类型往那儿落，写 ${ROOT} 占位而不是
    # 盘符——整个壳搬到别的盘，这一行不用跟着改（S7m-2c-13h）。
    "model_roots": ["${ROOT}/models"],
    # 引擎下载走的代理（#57）：GitHub release 包国内直连被墙、公共 gh 镜像基本
    # 全死，接用户自备的局域网代理才能满速。写 `http://host:port`；空 = 不指定，
    # 走系统代理自动检测。只作用于「引擎包」下载，模型下载走 ModelScope 直连不掺它。
    "download_proxy": "",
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
    # think：按服务商记思考档位（off / auto / low / medium / high），见 core/think.py。
    # 老配置里的全局 `ui.thinking` 由 think.migrate() 在第一次读时换算过来。
    "ui": {"font_size": 13, "window": [1240, 780], "think": {}},
    # 后台任务外送通知：托盘气泡 + 提示音。tray/sound 各管一路，设置里可关。
    "notify": {"tray": True, "sound": True},
    # 壳自身更新（#54）：检测源是 GitHub Releases 的 latest。auto=启动时自动查（一天一次，
    # 只报告不安装），last_check 是上次查完的时间戳。
    "update": {"auto": True, "last_check": 0},
    # 手机局域网接入：同一 WiFi 下浏览器扫码/输地址连本机；token 空则运行时随机。
    # cookie_hours：手机链接 / 会话票的有效期（小时）。0 = 不过期，坏值回 12（#58）。
    "phone": {"enabled": False, "host": "0.0.0.0", "port": 8765, "token": "",
              "cookie_hours": 12},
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
LAZY_BASE = ("fs", "ask", "plan", "code", "meta", "text", "mail", "memory", "web", "shell", "system")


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
    except FileNotFoundError:
        return {}                    # 没这个文件是常态（第一次跑、没写过 defaults）
    except Exception as e:           # noqa: BLE001
        # 配置文件坏了不能把壳带塌，但**也不能静悄悄当没配过**：整份 providers/key
        # 会退回默认，界面上只是「模型连不上」，根因在这行日志里。
        # 这里延迟导入：logging 模块加载时要 import 本模块。
        from core.infra.logging import problem
        problem(f"core.infra.config._read[{path.name}]", e)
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


def _expand_root(x) -> str:
    """把 `${ROOT}` / `$ROOT` / `%VAR%` 展开成绝对路径（#51）。

    `models_dir` 与 `model_roots` 共用这一套：默认值写占位，内存里一律是展开后的
    绝对路径（拿起来就能用），落盘前由 `_portable()` 再还原成占位，整个壳换盘
    或换台电脑都不用回来改配置。
    """
    s = str(x or "").replace("${ROOT}", str(ROOT)).replace("$ROOT", str(ROOT)).strip()
    return os.path.normpath(os.path.expandvars(s)) if s else ""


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

    # 模型根（S7m-2c-9）：models_dir 永远第一根，用户加的排后面；去重、去空、展开变量。
    # 顺手并进 extra_roots——模型目录里得能读（算 sha256、看清单），不然「加了目录」
    # 却读不了自己加的盘，等于没加。
    # 内存里的 models_dir 是**展开后的绝对路径**（#51）：下游拿起来就能 makedirs /
    # 拼路径，不必人人再自己 replace 一遍占位。
    first = _expand_root(cfg.get("models_dir") or DEFAULTS["models_dir"])
    if first:
        cfg["models_dir"] = first
    roots = [first] if first else []
    for x in cfg.get("model_roots") or []:
        s = _expand_root(x)
        if s and s not in roots:
            roots.append(s)
    cfg["model_roots"] = roots
    for s in roots:
        if s not in extra:
            extra.append(s)
    return _decrypt_keys(_migrate(sanitize(cfg)))


# 落盘加密的记账：解不开的 key 不许静悄悄变成空串（那会让人以为"没配"，
# 一整天在排查为什么连不上）。攒在这里给界面/日志一次看完。
KEY_WARNINGS: list = []


def _encrypt_keys(cfg: dict) -> dict:
    """落盘前把 providers 里的 api_key 换成 dpapi 密文。

    返回的是副本——内存里的 cfg 永远拿明文用（请求要拼 Bearer），
    这条界线不能混：混了就会出现"发出去的 Authorization 是一串 base64"。
    """
    out = copy.deepcopy(cfg)
    for name, p in (out.get("providers") or {}).items():
        if not isinstance(p, dict):
            continue
        v = p.get("api_key")
        if isinstance(v, str) and v.strip() and not dpapi.is_protected(v):
            try:
                p["api_key"] = dpapi.protect(v.strip())
            except dpapi.DpapiError as e:
                KEY_WARNINGS.append(f"{name}.api_key 没加密：{e}")
    return out


def _decrypt_keys(cfg: dict) -> dict:
    """读盘后把密文还原成明文；明文原样留着（老配置、测试直接写盘都能读）。"""
    for name, p in (cfg.get("providers") or {}).items():
        if not isinstance(p, dict):
            continue
        v = p.get("api_key")
        if dpapi.is_protected(v):
            try:
                p["api_key"] = dpapi.unprotect(v)
            except dpapi.DpapiError as e:
                KEY_WARNINGS.append(f"{name}.api_key 解不开：{e}")
                p["api_key"] = ""
    return cfg


def _builtin_local_roots() -> list:
    """本机该被文件工具碰的目录：壳自身代码目录 + data 下的下载/产物夹。

    这里**只留壳自己**（#51）：早先还并过 `%LOCALAPPDATA%\\Strata` 与 `C:\\llama.cpp`
    ——那是开发机上的自用链路，装到别人机器上只会变成两条不存在的路径，或者更糟：
    一台装着同名目录的机器白得两个可访问目录。产品默认值只认自己壳根下那几处，
    用户要加自己的盘，走设置里的「可访问目录」。"""
    roots = []
    # 壳自身代码目录：翻工具定义、默认配置排障时，不该被围栏挡在自己壳外。
    if ROOT.is_dir():
        roots.append(str(ROOT))
    return roots


# 写盘前留档的份数（S7d 按方案 §4.6「备份只留最近 3 份」收窄，原来 5）。
# 密钥被写成占位、某个开关被谁关掉，这类事从界面上看不出来，只能靠「上一次是
# 什么样」回去找；同样的内容不重复存档——记账式的写盘很频繁（每次起停启动器都
# 写一遍），不去重的话几秒钟就堆一堆一样的文件。
AUTO_KEEP = 3

# 落盘/自检的账：结构不对的键、写盘失败都攒在这里，给界面与日志一次看完。
# 为什么不抛异常：配置坏一点就把壳带塌，等于让人连"去设置里改回来"的机会都没有。
CONFIG_WARNINGS: list = []
_WRITE_LOCK = threading.Lock()


def _atomic_write(path: Path, text: str) -> None:
    """先写同目录临时文件再 os.replace 换过去（S7d，体检 P2-4）。

    直接 `write_text` 写到一半被打断（断电、杀进程、盘满），留下的是**半个 JSON**：
    下次启动整份配置退回默认，providers 与 key 全没了。os.replace 在同一个卷上是
    原子的，要么旧版、要么新版，不会有中间态。
    """
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def _autobak(i: int) -> Path:
    return CONFIG_DIR / ("config.json.autobak-%d" % i)


def _keep_backup() -> None:
    """把现在这份轮转留一档：autobak-0 最新，往后越来越旧。

    只复制、不搬走主文件——万一后面写盘失败，配置本身还在原位。
    去重不在这里做：内容没变时 save() 压根不会走到这一步。
    """
    if not CONFIG_FILE.is_file():
        return
    try:
        now = CONFIG_FILE.read_bytes()
    except OSError:
        return                       # silent-ok: 读不到就别留档，写还得照写
    for i in range(AUTO_KEEP - 1, 0, -1):
        src = _autobak(i - 1)
        if src.is_file():
            try:
                os.replace(src, _autobak(i))
            except OSError:
                pass                 # silent-ok: 挪不动是磁盘/占用问题，不能挡住主写
    try:
        _autobak(0).write_bytes(now)
    except OSError:
        pass                         # silent-ok: 留档失败也照写，配置本身更要紧
    # 收掉超出份数的旧档（S8-4）：轮转只搬 0..AUTO_KEEP-2，没人管 AUTO_KEEP 以后的
    # ——AUTO_KEEP 从 5 收到 3 时，旧的 autobak-3/4 就永远躺在 config/ 根下，界面上
    # 看着像「配置坏了一堆」。这里补上，「只留最近 3 份」才算真做到。
    for old in CONFIG_DIR.glob("config.json.autobak-*"):
        try:
            idx = int(old.name.rsplit("-", 1)[1])
        except (IndexError, ValueError):
            continue                 # silent-ok: 不是轮转档（名字被人改过），不动它
        if idx < AUTO_KEEP:
            continue
        try:
            old.unlink()
        except OSError:
            pass                     # silent-ok: 删不动（占用/权限）不影响这次写盘


def _portable(cfg: dict) -> dict:
    """落盘形态：把「默认模型目录」还原成 `${ROOT}/models` 占位（#51）。

    内存里 models_dir 是展开后的绝对路径（`<壳根>\\models`），直接落盘等于把
    安装位置固化进配置文件——壳整个搬到别的盘、或换台电脑装到别的目录，配置就
    指向一个不存在的地方。只有**恰好等于默认值**时才还原；用户在设置里自己挑的
    目录原样写（那是他自己的选择，固化了正是他要的）。
    """
    out = copy.deepcopy(cfg)
    d = out.get("models_dir")
    default_abs = os.path.normpath(str(Path(ROOT) / "models"))
    if (isinstance(d, str) and d.strip()
            and os.path.normcase(os.path.normpath(d)) == os.path.normcase(default_abs)):
        out["models_dir"] = "${ROOT}/models"
    return out


def _disk_matches(cfg: dict) -> bool:
    """盘上那份（解密后）是不是已经等于要写的这份。

    `cfg` 传的是**落盘形态**（`_portable()` 之后），否则盘上的 `${ROOT}/models`
    永远比不过内存里的绝对路径，每次都白轮转一份 autobak。

    不能比字符串：DPAPI 每次加密都带随机量，同一把 key 两次写出的密文不一样，
    照字符串比就永远"内容变了"，每次起停启动器都白轮转一份 autobak。
    """
    try:
        disk = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False                 # silent-ok: 读不出来/坏文件都当"内容变了"，照写
    # 盘上还是明文 key 的话，就算"内容一样"也要重写一遍——不然老配置永远升不到密文：
    # 每次都是"内容没变 → 不写盘"，这条加密等于没做。
    for p in (disk.get("providers") or {}).values():
        if isinstance(p, dict):
            v = p.get("api_key")
            if isinstance(v, str) and v.strip() and not dpapi.is_protected(v):
                return False
    return (json.dumps(_decrypt_keys(disk), ensure_ascii=False, indent=2)
            == json.dumps(cfg, ensure_ascii=False, indent=2))


def save(cfg: dict) -> None:
    """写盘：结构自检 → 去重比较 → 留档 → 原子替换。

    S7d 之前这里是「write_text 一次写完」：既没有自检（写进去什么就是什么），
    也没有原子性（写一半就留下半个 JSON）。现在两件事都补上，顺序是**先自检、
    再比是否需要写、最后才动盘**——自检发现的问题记进 CONFIG_WARNINGS 照写，
    不拦人，但界面上能看见。
    """
    cfg = sanitize(cfg)
    for msg in selfcheck(cfg):
        if msg not in CONFIG_WARNINGS:
            CONFIG_WARNINGS.append(msg)
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    form = _portable(cfg)
    text = json.dumps(_encrypt_keys(form), ensure_ascii=False, indent=2)
    with _WRITE_LOCK:
        if CONFIG_FILE.is_file() and _disk_matches(form):
            return                       # 一个字都没变：不写盘，也不留档
        _keep_backup()
        _atomic_write(CONFIG_FILE, text)


# ── 结构自检（S7d，对应方案 §4.6 / §7.5） ────────────────────────────────
# 不做重型 JSON Schema：配置基本由界面写入，Schema 拦不住「App 自己造出来的错」
# （幽灵模型就是这么来的）。这里只查三件够用的事：键类型、枚举取值、必填项，
# 出口一律「记一条 + 出口夹紧」，绝不抛异常。
_SELFCHECK_ENUMS = {
    ("access",): ("read", "standard", "full"),
    ("memory", "inject"): ("full", "facts", "off"),
}
_SELFCHECK_INT = ("max_steps", "ask_timeout")


def selfcheck(cfg: dict) -> list:
    """配置长得对不对。返回人话清单（空 = 没问题），不改传进来的那份。"""
    out = []
    if not isinstance(cfg, dict):
        return ["配置根不是对象，整份配置无效"]
    provs = cfg.get("providers")
    if not isinstance(provs, dict) or not provs:
        out.append("providers 不是对象或为空，模型连不上")
        provs = {}
    cur = cfg.get("provider")
    if cur and cur not in provs:
        out.append(f"provider={cur} 不在 providers 里（可选项：{', '.join(provs) or '无'}）")
    for name, p in provs.items():
        if not isinstance(p, dict):
            out.append(f"providers.{name} 不是对象")
            continue
        if not str(p.get("base_url") or "").strip():
            out.append(f"providers.{name}.base_url 为空")
        if not str(p.get("model") or "").strip():
            out.append(f"providers.{name}.model 为空")
        ms = p.get("models")
        if ms is not None and not isinstance(ms, list):
            out.append(f"providers.{name}.models 不是列表")
        for k in ("model_ctx", "model_caps", "model_steps"):
            if p.get(k) is not None and not isinstance(p.get(k), dict):
                out.append(f"providers.{name}.{k} 不是对象")
    for path, allowed in _SELFCHECK_ENUMS.items():
        val = cfg.get(path[0])
        for k in path[1:]:
            val = (val or {}).get(k) if isinstance(val, dict) else None
        if val is not None and val not in allowed:
            out.append(f"{'.'.join(path)}={val!r} 不在可选值里（{', '.join(allowed)}）")
    for key in _SELFCHECK_INT:
        v = cfg.get(key)
        if v is not None:
            try:
                int(v)
            except (TypeError, ValueError):
                out.append(f"{key} 不是整数：{v!r}")
    for key in ("context", "tools", "ui", "phone", "web", "mcp", "notify",
                "autonomous"):
        if cfg.get(key) is not None and not isinstance(cfg.get(key), dict):
            out.append(f"{key} 不是对象")
    return out


def sanitize(cfg: dict) -> dict:
    """出口夹紧：把自检能修的直接修好，剩下的留给 selfcheck 记账。

    - `models` 清空串与重复、把当前 model 补进清单（幽灵模型的第一层清道）；
    - `max_steps` 夹到 1..64；`context.max_tokens` 不小于 4000。
    """
    if not isinstance(cfg, dict):
        return cfg
    provs = cfg.get("providers")
    if isinstance(provs, dict):
        for p in provs.values():
            if not isinstance(p, dict):
                continue
            _clean_models(p)
            for k in ("model_ctx", "model_caps", "model_steps"):
                d = p.get(k)
                if isinstance(d, dict):
                    for bad in [x for x in d if not str(x or "").strip()]:
                        d.pop(bad, None)
    try:
        cfg["max_steps"] = max(1, min(64, int(cfg.get("max_steps") or 8)))
    except (TypeError, ValueError):
        cfg["max_steps"] = 8
    ctx = cfg.get("context")
    if isinstance(ctx, dict):
        try:
            ctx["max_tokens"] = max(4000, int(ctx.get("max_tokens") or 0))
        except (TypeError, ValueError):
            ctx["max_tokens"] = 60000
    return cfg


def _clean_models(p: dict) -> None:
    """服务商那份模型清单去空去重，并把当前 model 放进去。

    另外清掉「敲字打出来的半截名字」（体检 P2-2 幽灵键）：界面上模型名是逐字符
    写进 cfg 的，敲 `qwen4` 会留下 `q`、`qw`、`qwe` 三个假模型名。判据很保守——
    **不在清单里、又是清单里某个名字的严格前缀**，才算幽灵；`gpt-4o` 这种真模型
    因为在清单里，不会被误删。
    """
    ms = p.get("models")
    if not isinstance(ms, list):
        ms = []
    keep, seen = [], set()
    for m in ms:
        s = str(m or "").strip()
        if s and s not in seen:
            keep.append(s)
            seen.add(s)
    model = str(p.get("model") or "").strip()
    if model and model not in seen:
        keep.insert(0, model)
        seen.add(model)
    for k in ("model_ctx", "model_caps", "model_steps"):
        d = p.get(k)
        if not isinstance(d, dict):
            continue
        ghosts = [x for x in d
                  if x not in seen and any(m.startswith(x) for m in seen)]
        for g in ghosts:
            d.pop(g, None)
    p["models"] = keep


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


def model_steps(cfg: dict, name: str = None, model: str = None) -> int:
    """这个模型档位的单轮步数上限。没单独记过的返回 0。"""
    if name is None:
        p = active(cfg)
    else:
        p = dict((cfg.get("providers") or {}).get(name) or {})
    key = model if model is not None else (p.get("model") or "")
    v = (p.get("model_steps") or {}).get(key)
    try:
        return int(v)
    except (TypeError, ValueError):
        return 0


def set_model_steps(cfg: dict, name: str, model: str, steps: int) -> None:
    """把步数记到这个模型名下。步数是按档记的：切模型不该把别的档一起改掉。"""
    if not (name and model):
        return
    p = cfg.setdefault("providers", {}).setdefault(name, {})
    p.setdefault("model_steps", {})[model] = max(1, int(steps))


def apply_model_steps(cfg: dict, name: str = None, model: str = None) -> bool:
    """切模型时把它的步数套进全局 max_steps。返回有没有套上。

    没单独记过的档保持不动——不能让一个没设置过的模型把用户刚调好的值冲掉。
    """
    v = model_steps(cfg, name, model)
    if v <= 0:
        return False
    cfg["max_steps"] = v
    return True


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
        _atomic_write(CONFIG_FILE,
                      json.dumps(disk, ensure_ascii=False, indent=2))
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
