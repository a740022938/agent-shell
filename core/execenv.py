"""子进程环境最小化：执行 Python / Shell 时只传必要变量，剥离密钥类。

壳主进程环境里可能挂着模型 API key（DEEPSEEK_API_KEY 等），执行工具起的
子进程不该默认拿到这些。这里走白名单：只挑启动解释器 / 跑脚本 / 联网代理
必需的项，其余不传；白名单之外再按敏感词兜底剥一遍，避免误混。
"""
import os
from pathlib import Path

# 子进程启动解释器、跑脚本、联网代理必需的环境变量（匹配时大小写归一化；
# Windows 下环境变量键是大写，Python dict 原样存，直接比会漏）。
_KEEP = {k.upper() for k in {
    # 路径 / 用户 / 临时目录
    "PATH", "HOME", "USERPROFILE", "HOMEDRIVE", "HOMEPATH", "USERNAME",
    "USERDOMAIN", "TMP", "TEMP", "LOCALAPPDATA", "APPDATA",
    "SystemRoot", "SystemDrive", "windir", "ComSpec",
    "PATHEXT", "PSModulePath",
    # 处理器 / 系统
    "PROCESSOR_ARCHITECTURE", "NUMBER_OF_PROCESSORS", "OS", "TZ",
    # 语言 / 编码 / Python
    "LANG", "LC_ALL", "LC_CTYPE", "PYTHONUTF8", "PYTHONIOENCODING",
    "PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV",
    # 代理（git / pip / 联网命令需要；指向本地代理，不是密钥）
    "http_proxy", "https_proxy", "all_proxy", "no_proxy",
    "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY",
}}

# 键名含这些片段（大写后算）就剥，即便误进白名单也不给子进程。
_SECRET_MARKS = ("KEY", "TOKEN", "SECRET", "PASSWORD", "PASSWD",
                 "CREDENTIAL", "APIKEY", "AUTH")

# 代理变量统一名（小写归一化）；子进程只透探活成功的代理，死地址剥掉。
_PROXY_KEYS = ("http_proxy", "https_proxy", "all_proxy")


def _is_secret(name: str) -> bool:
    up = name.upper()
    return any(mark in up for mark in _SECRET_MARKS)


def _apply_proxies(out: dict) -> None:
    """把探活成功的代理写进子进程环境；探不到就剥掉代理变量（直连）。

    原环境里可能挂着已经失效的代理地址（换网后旧手机共享地址），子进程的
    git / pip / 脚本不能跟着走死代理，先剥干净再按探测结果重写。
    """
    from . import proxy

    for k in list(out):
        if k.lower() in _PROXY_KEYS:
            out.pop(k, None)

    proxies = proxy.detect()
    http_p = proxies.get("http") or proxies.get("https")
    https_p = proxies.get("https") or proxies.get("http")
    if http_p:
        out["HTTP_PROXY"] = http_p
    if https_p:
        out["HTTPS_PROXY"] = https_p
    if http_p:
        out["ALL_PROXY"] = http_p


def clean_env(extra: dict | None = None) -> dict:
    """从当前环境挑白名单项；``extra`` 覆盖 / 补充。

    只保留当前环境里存在的键，不造默认值；``extra`` 里的值为 None 则忽略。
    """
    out: dict[str, str] = {}
    for k, v in os.environ.items():
        if k.upper() in _KEEP and not _is_secret(k):
            out[k] = v
    _apply_proxies(out)
    if extra:
        for k, v in extra.items():
            if v is not None:
                out[k] = v
    return out


def child_env(extra: dict | None = None,
              venv_dir: str | Path | None = None,
              root: str | Path | None = None) -> dict:
    """公共子进程环境：最小化 + 对齐项目 venv Scripts 进 PATH。

    前台 shell、后台 job_run 共用，避免两份 venv 拼接逻辑漂移。
    app 本身用 venv python 起，但启动脚本没把 venv\\Scripts 加进 PATH，
    子进程里裸 `python` / `pytest` 会落到 PATH 上另一个解释器；这里前置
    成跟 app 同一个 venv；venv 不存在就不强加。环境不做全量继承，密钥不下放。
    """
    env = clean_env(extra)
    venv = Path(venv_dir) if venv_dir else None
    if venv is None:
        base = Path(root) if root else Path(__file__).resolve().parent.parent
        venv = base / "venv"
    scripts = venv / "Scripts"
    if scripts.is_dir():
        env["VIRTUAL_ENV"] = str(venv)
        env["PATH"] = str(scripts) + os.pathsep + env.get("PATH", "")
    return env
