"""HTTP 出口统一收口：回环/本机端点直连，不碰外部代理。

**为什么要有这一层**

开了系统/环境代理（`HTTP_PROXY` / `HTTPS_PROXY`，指向局域网另一台机器的代理）后，
标准库 `urllib` 默认会把**所有**请求——包括访问本机 `127.0.0.1:xxxx` 的本地模型、
本机 searxng、本机下载器——都交给代理。远端代理在它自己那台机器上找 `127.0.0.1`，
根本没有我们的服务，于是回 `HTTP 503 Service Unavailable`，表现就是"一开代理壳子
就连不上本地模型"。

本机端点（回环地址）和外部云端 API 是两条路，不该共用一个代理策略：
  - 本机 / 回环：必须直连，绕过任何代理（绕远 + 远端代理的回环视角必然落空）；
  - 外部云端：走 `proxy` 探测到的可用代理；探测不到（平时没开代理）就直连，
    不死信环境/系统代理里已经失效的地址。

这里只做两件小事：判定一个 URL 是不是本机；按判定结果取对应 opener。
纯标准库，不引入 httpx / requests。
"""
from __future__ import annotations

import urllib.parse
import urllib.request

from . import proxy

# 回环与本机占位地址。口径与 engine.LOCAL_HOSTS 对齐，别两边各说一套。
LOCAL_HOSTS = ("127.0.0.1", "localhost", "::1", "0.0.0.0", "127.0.0.0",
               "[::1]", "localdomain")

# 只在进程内缓存一个"直连 opener"：它挂空的 ProxyHandler，显式忽略所有
# HTTP_PROXY/HTTPS_PROXY/ALL_PROXY 环境变量与系统代理。
_direct_opener: urllib.request.OpenerDirector | None = None


def host_of(url: str) -> str:
    """取 URL 的主机名（小写、去账号密码、去端口、去 IPv6 方括号），取不到返回空串。"""
    try:
        netloc = urllib.parse.urlsplit(str(url or "")).netloc.lower()
    except ValueError:
        return ""
    if not netloc:
        return ""
    netloc = netloc.split("@")[-1]          # 去 userinfo
    if netloc.startswith("["):              # IPv6：[::1]:8686 → ::1
        return netloc[1:].split("]")[0]
    return netloc.split(":")[0]


def is_local_url(url: str) -> bool:
    """这个地址在本机/回环吗。

    不只认 `127.0.0.1`：`localhost`、`::1`、`0.0.0.0`、`127.x.x.x` 整段回环
    都算本机。判断依据是主机名，不看端口——本地模型换端口仍是本机。
    """
    host = host_of(url)
    if not host:
        return False
    if any(h in host for h in LOCAL_HOSTS):
        return True
    # 127.0.0.0/8 整段都是回环，兜底收进来。
    if host.startswith("127."):
        return True
    return False


def direct_opener() -> urllib.request.OpenerDirector:
    """一个显式不走代理的 opener（本机端点用）。

    `ProxyHandler({})` 传空字典，等于覆盖环境变量里读到的代理列表，所有协议都直连；
    其余处理器（默认 opener 那套）照旧。
    """
    global _direct_opener
    if _direct_opener is None:
        _direct_opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}))
    return _direct_opener


def open(url: str, req: urllib.request.Request, timeout: float):
    """按目标地址选 opener 发请求。

    - 本机/回环：直连 opener，绕过代理；
    - 外部：探测到的可用代理 opener；全不通则直连（不死信死代理）。

    返回响应对象；异常照常抛出，由调用方按各自口径解释（HTTPError / URLError）。
    """
    if is_local_url(url):
        return direct_opener().open(req, timeout=timeout)
    return proxy.proxy_opener().open(req, timeout=timeout)
