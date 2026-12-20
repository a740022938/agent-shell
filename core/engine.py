"""推理端点：界面不该知道是谁在监听那个 URL。

只认两件事：

  1. **一个端点 = base_url + model**，说的是 OpenAI 兼容协议（`/v1/chat/completions`）。
     真正的稳定接口是这个协议，不是 llama.cpp —— vLLM、SGLang、Ollama、LM Studio、
     llama.cpp 全讲这一套。所以代码依赖协议，不依赖框架。
  2. **这个端点归不归本机管** = `providers.<name>.managed`。
     归本机管的才允许界面启停；远端的只连、不启、不杀。

于是 UI 永远不需要问「是不是 llama」。换框架 = 往 providers 里加一条配置，
界面一行不改。**这是整套东西里唯一一个真正重要的边界。**

为什么不是一个 Engine 抽象基类：现在只有一个实现。造一层基类 + 注册表，
等于为了"以后不被绑住"先把自己绑在基类上。等真有第二个 launcher 再加，
那时也知道该抽什么方法。
"""
from __future__ import annotations

import socket
import urllib.error
import urllib.request
from urllib.parse import urlsplit


# ---------- 端点是什么 ----------

def _entry(cfg: dict, name: str = "") -> dict:
    name = name or (cfg.get("provider") or "local")
    return dict((cfg.get("providers") or {}).get(name) or {})


def managed(cfg: dict, name: str = "") -> bool:
    """这个端点归不归本机管。

    规矩：`managed` 字段说了算；没写就按名字猜——叫 local 的算本机，
    其余一律当远端。远端只连不启，绝不替它杀进程。
    """
    e = _entry(cfg, name)
    if "managed" in e:
        return bool(e["managed"])
    return (name or (cfg.get("provider") or "local")) == "local"


def engine_name(cfg: dict, name: str = "") -> str:
    """用哪个 launcher 启停它。默认 llama，历史配置都不用改。"""
    return str(_entry(cfg, name).get("engine") or "llama")


def managed_names(cfg: dict) -> list[str]:
    return [n for n in ((cfg.get("providers") or {}) or {}) if managed(cfg, n)]


LOCAL_HOSTS = ("127.0.0.1", "localhost", "::1", "0.0.0.0")


def is_local_url(base_url: str) -> bool:
    """这个地址在本机吗。和界面那句判定同一条口径，别让两边各说一套。"""
    b = str(base_url or "").lower()
    return any(h in b for h in LOCAL_HOSTS)


def external_names(cfg: dict) -> list[str]:
    """不归本机管、但地址在本机的端点：能切过去用，不能替它启停。

    典型是外部自己拉起的服务（Strata 的 8080、LM Studio、vLLM）。
    它和 `managed` 不是一回事：managed 管「谁能动进程」，
    这里管「界面上要不要让它出现在切换菜单里」。
    """
    provs = cfg.get("providers") or {}
    return [n for n in provs
            if not managed(cfg, n) and is_local_url((provs[n] or {}).get("base_url") or "")]


# ---------- 档位 ----------

def profiles(cfg: dict) -> dict:
    """{服务商名: {档位名: 参数}}，只列归本机管的。

    参数形状由 launcher 自己定，界面不解释，只拿来显示名字和备注。
    """
    return {n: _profiles_of(cfg, n) for n in managed_names(cfg)}


def flat_profiles(cfg: dict, provider: str = "") -> dict:
    """{档位名: 参数}。只有一个本机服务商时用这个，界面不需要多层菜单。"""
    name = provider or (managed_names(cfg) or [""])[0]
    return dict(_profiles_of(cfg, name)) if name else {}


def _profiles_of(cfg: dict, name: str) -> dict:
    # 档位就是配置里的一个 dict，读它不需要认识任何框架。
    return dict((_entry(cfg, name).get("profiles") or {}))


# ---------- 它还活着吗 ----------

def _origin(base_url: str) -> str:
    """削到 scheme://host:port，`/v1` 那些后缀不要。"""
    s = urlsplit(str(base_url or ""))
    if not s.scheme or not s.netloc:
        return ""
    return f"{s.scheme}://{s.netloc}"


def _probe(url: str, timeout: float) -> tuple[str, int, str]:
    """一次 GET，回答四选一：ok / loading / missing / down / error。"""
    try:
        req = urllib.request.Request(url, headers={"Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            if r.status == 200:
                return ("ok", 200, "")
            return ("error", r.status, f"{url} {r.status}")
    except urllib.error.HTTPError as e:
        if e.code in (404, 405):
            return ("missing", e.code, "")      # 这个后端没这个端点，让上层试下一个
        if e.code == 503:
            return ("loading", 503, "正在加载模型")
        return ("error", e.code, f"{url} {e.code}")
    except (urllib.error.URLError, socket.timeout, TimeoutError, OSError):
        return ("down", 0, "")


def health(base_url: str, timeout: float = 2.0) -> dict:
    """探一个端点现在什么状态，不认框架。

    返回 {"state": "ok"|"loading"|"down"|"error", "detail": str, "code": int}

    先打 `/health` —— llama.cpp 加载中返 503、就绪返 200，vLLM 也认这个。
    有些后端没这个端点（404/405），退一步打 `/v1/models`：那是 OpenAI 协议必有的。
    两个都不通才算 down —— **只有真连不上，才说"没起"**，别把配置错误说成没启动。
    """
    origin = _origin(base_url)
    if not origin:
        return {"state": "down", "detail": "base_url 没填", "code": 0}

    st, code, detail = _probe(f"{origin}/health", timeout)
    if st in ("ok", "loading", "error", "down"):
        if st == "down":
            return {"state": "down", "detail": "连不上", "code": 0}
        return {"state": st, "detail": detail, "code": code}

    # st == "missing"：这个后端没 /health，换 /v1/models 再问一次
    base = str(base_url).rstrip("/")
    for url in (f"{base}/models", f"{origin}/v1/models"):
        st2, code2, detail2 = _probe(url, timeout)
        if st2 == "ok":
            return {"state": "ok", "detail": "", "code": code2}
        if st2 == "error":
            return {"state": "error", "detail": detail2, "code": code2}
    return {"state": "down", "detail": "连不上", "code": 0}


# ---------- 启停（只有归本机管的才走这里） ----------

def switch(cfg: dict, name: str = "", on_progress=None) -> dict:
    """启/换档。远端端点一律拒绝——远端不是我们的进程，碰它是越界。"""
    name = name or (cfg.get("provider") or "local")
    if not managed(cfg, name):
        return {"ok": False, "detail": f"{name} 是远端端点，本机不管它启停"}
    eng = engine_name(cfg, name)
    if eng == "llama" and name != "local":
        # 只标了 managed 没写 engine 的端点：默认的 llama launcher 只认
        # providers.local 那一份档位，拿别的名字去起会读错配置。
        # 宁可报错让人补一句 engine，也别自作主张起一个错的。
        return {"ok": False,
                "detail": f"{name} 标了归本机管，但没写用哪个引擎（engine 字段）"}
    if eng != "llama":
        return {"ok": False, "detail": f"没有叫 {eng} 的引擎实现"}
    from core import llamasrv        # 延迟导入：只有真要启停时才需要它
    return llamasrv.switch(cfg, name, on_progress=on_progress)


def stop(cfg: dict) -> dict:
    """停掉所有归本机管的引擎。"""
    for name in managed_names(cfg):
        if engine_name(cfg, name) == "llama":
            from core import llamasrv
            return llamasrv.stop(cfg)
    return {"ok": False, "detail": "没有归本机管的引擎"}


def status(cfg: dict, deep: bool = True) -> dict:
    """本机引擎的进程视角（跑着没、哪一档、端口）。只有 launcher 知道这些。"""
    for name in managed_names(cfg):
        if engine_name(cfg, name) == "llama":
            from core import llamasrv
            return llamasrv.status(cfg, deep=deep)
    return {"procs": [], "profile": "", "port": 0}
