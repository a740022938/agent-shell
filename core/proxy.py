"""代理自动探测：平时不开就直连，开了再认是本机 Clash 还是手机共享。

**为什么要有这一层**

早期把代理地址写死在仓库 git 配置 / 环境变量里，换网（手机没共享、Clash 没开）
后那个地址就是死的；标准库 `urllib` 盲信它，外部请求要么卡在连接、要么被远端
代理在它自己的回环上找我们的本机服务，回 503。这里不写死任何地址，每次按需
探测当前真正可达的代理：

  - 平时不开代理：所有候选都探不通 → 空代理表 → 直连；
  - 开了本机 Clash / v2ray：自动扫本机常见监听端口，活的那个就用；
  - 开了手机 Shadowrocket 局域网共享：只认已经填到环境变量 / Windows 系统
    代理里的那个局域网地址（不扫网段——手机下次会换 IP，扫段慢又吵），同样探活，
    活才用、死就跳过。

候选优先级（去重保序）：
  1. 环境变量 `HTTP_PROXY / HTTPS_PROXY / ALL_PROXY`（含小写）；
  2. Windows 系统代理注册表 `ProxyServer`（仅 `ProxyEnable=1` 时读）；
  3. 本机常见代理端口 `127.0.0.1:7897/7890/10809/10808/1080/2080/8889`。

只做 TCP 短连探活（1.2s），不发 HTTP 请求，快、也不污染对端。结果进程内缓存
一个 TTL，环境变量快照变了强制重探。纯标准库，不引 httpx / requests。
"""
from __future__ import annotations

import os
import socket
import sys
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

# 本机常见代理监听端口（Clash / Clash Verge / v2ray / 其它）。只探 TCP 可达。
LOCAL_PROXY_PORTS = (7897, 7890, 10809, 10808, 1080, 2080, 8889)

# 探测结果缓存有效期：这段时间内复用，不为每个请求扫一遍端口。
_TTL_SECONDS = 60.0
# 单端口探活超时（秒）。局域网 / 本机都快，留短一点，别为死代理干等。
_PROBE_TIMEOUT = 1.2

# 环境变量 → 代理表键（urllib ProxyHandler 的 http / https）。
_ENV_MAP = (
    ("HTTP_PROXY", ("http",)),
    ("http_proxy", ("http",)),
    ("HTTPS_PROXY", ("https",)),
    ("https_proxy", ("https",)),
    ("ALL_PROXY", ("http", "https")),
    ("all_proxy", ("http", "https")),
)

_cache: dict = {"ts": 0.0, "proxies": {}, "snap": ""}
_opener_cache: tuple[dict, urllib.request.OpenerDirector] | None = None


def _split(url: str) -> tuple[str, str, int] | None:
    """拆出 (scheme, host, port)；非 http/https、解析不出主机就返回 None。"""
    url = (url or "").strip()
    if not url:
        return None
    if "://" not in url:
        url = "http://" + url
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return None
    host = parts.hostname
    if not host:
        return None
    if parts.scheme not in ("http", "https"):
        # socks5 这类 urllib 的 ProxyHandler 吃不下，不塞进 http opener。
        return None
    port = parts.port or (443 if parts.scheme == "https" else 80)
    return parts.scheme, host, port


def _alive(host: str, port: int) -> bool:
    """TCP 短连探活：端口有人应答就算活，不发 HTTP 请求。"""
    try:
        with socket.create_connection((host, port), timeout=_PROBE_TIMEOUT):
            return True
    except OSError:
        return False


def _system_proxy_url() -> str | None:
    """读 Windows 系统代理；开关没开 / 非 Windows / 读不到都返回 None。"""
    if sys.platform != "win32":
        return None
    try:
        import winreg
        key = winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Internet Settings")
        try:
            enable, _ = winreg.QueryValueEx(key, "ProxyEnable")
            if not enable:
                return None
            server, _ = winreg.QueryValueEx(key, "ProxyServer")
        finally:
            winreg.CloseKey(key)
    except OSError:
        return None
    server = (server or "").strip()
    if not server:
        return None
    # 可能是 `host:port`、`http://host:port`，或 `http=..;https=..` 分号段；取第一段、剥前缀。
    first = server.replace(",", ";").split(";")[0].strip()
    for prefix in ("http=", "https=", "socks="):
        if first.lower().startswith(prefix):
            first = first[len(prefix):]
    return first or None


def _env_snapshot() -> str:
    """环境代理变量快照；变了就说明用户开过/关过代理，强制重探。"""
    return "\n".join(
        f"{k}={os.environ.get(k, '')}" for k, _ in _ENV_MAP
    )


def _collect() -> dict[str, list[str]]:
    """收集候选代理，按 http / https 归类，各自去重保序。"""
    by_key: dict[str, list[str]] = {"http": [], "https": []}

    def add(url: str, keys: tuple[str, ...]) -> None:
        if not _split(url):
            return
        for k in keys:
            if url not in by_key[k]:
                by_key[k].append(url)

    for name, keys in _ENV_MAP:
        value = os.environ.get(name)
        if value:
            add(value, keys)

    system = _system_proxy_url()
    if system:
        add(system, ("http", "https"))

    for port in LOCAL_PROXY_PORTS:
        add(f"http://127.0.0.1:{port}", ("http", "https"))

    return by_key


def detect(force: bool = False) -> dict[str, str]:
    """返回当前可达的代理表（`{"http": url, "https": url}`）；都不通返回空 dict（直连）。

    探测结果带 TTL 缓存；环境变量快照变了自动失效。`force=True` 跳过缓存重探。
    """
    snap = _env_snapshot()
    cached = _cache
    if (not force and cached["proxies"] is not None and snap == cached["snap"]
            and time.time() - cached["ts"] < _TTL_SECONDS):
        return cached["proxies"]

    by_key = _collect()

    # 并发探活所有候选端点：串行逐个等超时，无代理时会把 N 个死端口的
    # 超时累加起来（7×1.2s≈8s），拖进每次起子进程的环境准备；并发后总耗时
    # 只约等于单端口超时。
    endpoints: list[tuple[str, str, int]] = []
    seen: set[str] = set()
    for cands in by_key.values():
        for url in cands:
            sp = _split(url)
            if not sp:
                continue
            _, host, port = sp
            tag = f"{host}:{port}"
            if tag not in seen:
                seen.add(tag)
                endpoints.append((tag, host, port))

    endpoint_alive: dict[str, bool] = {}
    if endpoints:
        with ThreadPoolExecutor(max_workers=min(len(endpoints), 8)) as pool:
            for tag, alive in pool.map(
                    lambda item: (item[0], _alive(item[1], item[2])), endpoints):
                endpoint_alive[tag] = alive

    def alive(url: str) -> bool:
        sp = _split(url)
        if not sp:
            return False
        return endpoint_alive.get(f"{sp[1]}:{sp[2]}", False)

    proxies: dict[str, str] = {}
    for key, cands in by_key.items():
        for url in cands:
            if alive(url):
                proxies[key] = url
                break

    # 一个代理端点通常同时代理 http/https；只给了其中一个时，跨键兜底。
    if "https" not in proxies and "http" in proxies:
        proxies["https"] = proxies["http"]
    if "http" not in proxies and "https" in proxies:
        proxies["http"] = proxies["https"]

    _cache.update(ts=time.time(), proxies=proxies, snap=snap)
    return proxies


def proxy_opener(ssl_context=None) -> urllib.request.OpenerDirector:
    """按当前探测结果建 opener：有可用代理走代理，没有则显式直连。

    `ssl_context` 传入时挂到 HTTPSHandler（调用方需要关证书校验时用）。
    opener 跟探测结果绑定缓存；代理或上下文要求变了才重建。
    """
    global _opener_cache
    proxies = detect()
    cache_key = (proxies, ssl_context is not None)
    if _opener_cache is not None and _opener_cache[0] == cache_key:
        return _opener_cache[1]
    handlers: list = [urllib.request.ProxyHandler(proxies)]
    if ssl_context is not None:
        handlers.append(urllib.request.HTTPSHandler(context=ssl_context))
    opener = urllib.request.build_opener(*handlers)
    _opener_cache = (cache_key, opener)
    return opener
