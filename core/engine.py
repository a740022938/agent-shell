"""推理端点：界面不该知道是谁在监听那个 URL。

只认一件事：**一个端点 = base_url + model**，说的是 OpenAI 兼容协议
（`/v1/chat/completions`）。真正的稳定接口是这个协议，不是 llama.cpp ——
vLLM、SGLang、Ollama、LM Studio、llama.cpp 全讲这一套。所以代码依赖协议，
不依赖框架。换框架 = 往 providers 里加一条配置，界面一行不改。

**这里只连，不起，也不杀。** 引擎生命周期（谁把 llama-server 拉起来、换档、
停旧起新）不归这个程序管：那是插头（MCP）的事，或者你自己桌面上那些启动器。
这一层剩下的只有两件事——探活（`health`）和分组（谁算本机端点）。第八十四刀
以前这里还有 `switch/stop/status/profiles`，全是托管引擎用的，一起拆了。

`managed` 这个字段名留着（历史遗留，配置里已经写了），但它现在**不再表示
"界面能动它的进程"**，只剩两个用处：思考开关的参数形状（llama.cpp 认
chat_template_kwargs，别往它发 thinking）、以及菜单分组（本机这一家不列进
「其他本机端点」）。真按协议该走哪条路，还得看服务端认什么。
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
    """这一家是不是「本机自己拉起的那一个」（历史字段名，别再当"能动进程"读）。

    规矩没变：`managed` 字段说了算；没写就按名字猜——叫 local 的算本机，
    其余一律当远端。现在只用它决定两件小事：思考开关发什么参数、菜单里怎么分组。
    """
    e = _entry(cfg, name)
    if "managed" in e:
        return bool(e["managed"])
    return (name or (cfg.get("provider") or "local")) == "local"


LOCAL_HOSTS = ("127.0.0.1", "localhost", "::1", "0.0.0.0")


def is_local_url(base_url: str) -> bool:
    """这个地址在本机吗。和界面那句判定同一条口径，别让两边各说一套。"""
    b = str(base_url or "").lower()
    return any(h in b for h in LOCAL_HOSTS)


def external_names(cfg: dict) -> list[str]:
    """不归本机这一家、但地址在本机的端点：能切过去用。

    典型是外部自己拉起的服务（Strata 的 8080、LM Studio、vLLM）。
    它和 `managed` 不是一回事：managed 管「这是不是本机那一家」，
    这里管「界面上要不要让它出现在切换菜单里」。
    """
    provs = cfg.get("providers") or {}
    return [n for n in provs
            if not managed(cfg, n) and is_local_url((provs[n] or {}).get("base_url") or "")]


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
        # 本机端点直连绕代理，避免回环请求被外部代理劫持回 503。
        from . import httpopener
        with httpopener.open(url, req, timeout) as r:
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
