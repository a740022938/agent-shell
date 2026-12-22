"""子进程环境最小化：执行 Python / Shell 时只传必要变量，剥离密钥类。

壳主进程环境里可能挂着模型 API key（DEEPSEEK_API_KEY 等），执行工具起的
子进程不该默认拿到这些。这里走白名单：只挑启动解释器 / 跑脚本 / 联网代理
必需的项，其余不传；白名单之外再按敏感词兜底剥一遍，避免误混。
"""
import os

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


def _is_secret(name: str) -> bool:
    up = name.upper()
    return any(mark in up for mark in _SECRET_MARKS)


def clean_env(extra: dict | None = None) -> dict:
    """从当前环境挑白名单项；``extra`` 覆盖 / 补充。

    只保留当前环境里存在的键，不造默认值；``extra`` 里的值为 None 则忽略。
    """
    out: dict[str, str] = {}
    for k, v in os.environ.items():
        if k.upper() in _KEEP and not _is_secret(k):
            out[k] = v
    if extra:
        for k, v in extra.items():
            if v is not None:
                out[k] = v
    return out
