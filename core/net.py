"""通用 HTTP 请求：往外发一次，把回来的东西讲清楚。

在此之前，这个 Agent 联网只有「搜」和「读」——都是别人替它把网页变成文字。
真正干活要的是能发出去：跟本机的 ComfyUI（8188）、llama.cpp（8686）对话，
调一个公开 API 拿数据，往某个自建服务提交一条记录。

三条底线：

  1. **只走 http / https**，别的一律不认（file:// 能读本地文件，就绕过了所有沙箱）
  2. **回来的东西有上限**：读 4MB 就停，文本给模型看的只截一段——
     不设上限，一个视频流能把上下文和内存一起撑爆
  3. **二进制不进对话**：图片存成附件（模型能看），别的类型必须指定存哪儿，
     否则只报「多大、什么类型」——把乱码塞进对话，模型会当成内容去理解
"""
from __future__ import annotations

import json
import re
import ssl
import socket
import time
import urllib.error
import urllib.parse
import urllib.request

from . import attach
from .tools import registry

MAX_BODY = 4 * 1024 * 1024          # 最多读 4MB，再多就不要了
TIMEOUT_DEFAULT = 30
TIMEOUT_MAX = 300
UA = "doubao-agent-shell/1.0"

TEXT_HINTS = ("application/json", "application/xml", "application/javascript",
              "application/x-www-form-urlencoded", "+json", "+xml", "text/")
IMAGE_EXT = {
    "image/png": ".png", "image/jpeg": ".jpg", "image/jpg": ".jpg",
    "image/webp": ".webp", "image/gif": ".gif", "image/bmp": ".bmp",
}
EXT_OF_TYPE = {
    **IMAGE_EXT,
    "application/pdf": ".pdf", "application/zip": ".zip",
    "application/octet-stream": ".bin", "audio/mpeg": ".mp3",
    "audio/wav": ".wav", "video/mp4": ".mp4",
}


def _scalar(v) -> str:
    if v is None:
        return ""
    if isinstance(v, bool):
        return "true" if v else "false"
    return str(v)


def build_url(url: str, params: dict | None) -> str:
    u = str(url or "").strip()
    if not u:
        raise ValueError("得给网址，比如 http://127.0.0.1:8686/v1/models")
    p = urllib.parse.urlsplit(u)
    if p.scheme.lower() not in ("http", "https"):
        raise ValueError(
            f"只支持 http / https，这个是「{p.scheme or '没写协议'}」：{u}"
            f"（http:// 或 https:// 别漏）")
    if not p.netloc:
        raise ValueError(f"网址里没有主机名：{u}")
    if params:
        q = urllib.parse.urlencode({str(k): _scalar(v) for k, v in params.items()}, doseq=True)
        u = u + ("&" if p.query else "?") + q
    return u


def build_body(json_body=None, form: dict | None = None, data=None,
               headers: dict | None = None) -> bytes | None:
    """按优先级造请求体：json_body > form > data。Content-Type 跟着自动补。"""
    h = headers if headers is not None else {}
    if json_body is not None:
        b = json.dumps(json_body, ensure_ascii=False).encode("utf-8")
        h.setdefault("Content-Type", "application/json; charset=utf-8")
        return b
    if form:
        b = urllib.parse.urlencode({str(k): _scalar(v) for k, v in form.items()},
                                   doseq=True).encode("utf-8")
        h.setdefault("Content-Type", "application/x-www-form-urlencoded")
        return b
    if data is not None:
        if isinstance(data, (dict, list)):
            b = json.dumps(data, ensure_ascii=False).encode("utf-8")
            h.setdefault("Content-Type", "application/json; charset=utf-8")
        elif isinstance(data, bytes):
            b = data
        else:
            b = str(data).encode("utf-8")
            h.setdefault("Content-Type", "text/plain; charset=utf-8")
        return b
    return None


def is_text_type(ctype: str) -> bool:
    c = (ctype or "").lower()
    if not c:
        return False
    return any(hint in c for hint in TEXT_HINTS)


def charset_of(ctype: str) -> str:
    m = re.search(r"charset=\s*([\w\-]+)", ctype or "", re.I)
    return m.group(1).lower() if m else ""


def decode(raw: bytes, ctype: str) -> tuple[str | None, str]:
    """按 charset 解，没写就试 utf-8 / gbk。都失败才认成二进制。"""
    order = [charset_of(ctype), "utf-8", "gbk"]
    for enc in [e for e in order if e]:
        try:
            return raw.decode(enc), enc
        except (UnicodeDecodeError, LookupError):
            continue
    return None, ""


def ext_of(ctype: str) -> str:
    c = (ctype or "").split(";")[0].strip().lower()
    return EXT_OF_TYPE.get(c, "")


def request(url: str, method: str = "GET", headers: dict | None = None,
            params: dict | None = None, json_body=None, form: dict | None = None,
            data=None, timeout: float = TIMEOUT_DEFAULT, save_to: str = "",
            allow_insecure: bool = False) -> dict:
    """发一次请求，把结果整理成一个 dict（不抛异常，错也写在里面）。"""
    out = {"ok": False, "url": "", "final_url": "", "status": 0, "reason": "",
           "ctype": "", "size": 0, "elapsed": 0.0, "text": "", "encoding": "",
           "saved": "", "attach": "", "truncated": False, "error": "", "headers": {}}

    try:
        full = build_url(url, params)
    except ValueError as e:
        out["error"] = str(e)
        return out
    out["url"] = full

    hdrs = {str(k): str(v) for k, v in (headers or {}).items()}
    hdrs.setdefault("User-Agent", UA)
    try:
        body = build_body(json_body, form, data, hdrs)
    except (TypeError, ValueError) as e:
        out["error"] = f"请求体造不出来：{e}"
        return out

    m = str(method or "GET").strip().upper()
    if m not in ("GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"):
        out["error"] = f"不支持的 method：{m}"
        return out

    to = max(1.0, min(float(timeout or TIMEOUT_DEFAULT), TIMEOUT_MAX))
    ctx = ssl._create_unverified_context() if allow_insecure else None   # noqa: S323

    req = urllib.request.Request(full, data=body, method=m, headers=hdrs)
    t0 = time.time()
    # 本机/回环端点直连绕代理；外部端点走默认代理（unverified context 只对外 https 生效）。
    from . import httpopener
    try:
        if httpopener.is_local_url(full):
            resp = httpopener.direct_opener().open(req, timeout=to)   # noqa: S310
        else:
            resp = urllib.request.urlopen(req, timeout=to, context=ctx)  # noqa: S310
        raw = resp.read(MAX_BODY + 1)
        out.update(status=getattr(resp, "status", 0), reason=str(getattr(resp, "reason", "")),
                   headers={str(k): str(v) for k, v in (resp.headers or {}).items()},
                   final_url=resp.geturl() or full)
        resp.close()
    except urllib.error.HTTPError as e:
        # 4xx/5xx 也是「有答复」：错误详情几乎全在 body 里，必须读出来
        try:
            raw = e.read(MAX_BODY + 1)
        except Exception:                                # noqa: BLE001
            raw = b""
        out.update(status=int(getattr(e, "code", 0)), reason=str(getattr(e, "reason", "")),
                   headers={str(k): str(v) for k, v in (e.headers or {}).items()},
                   final_url=full)
    except urllib.error.URLError as e:
        out["elapsed"] = time.time() - t0
        reason = getattr(e, "reason", e)
        out["error"] = f"连不上：{reason}"
        return out
    except (socket.timeout, TimeoutError):
        out["elapsed"] = time.time() - t0
        out["error"] = f"等太久没回话（超过 {to:.0f} 秒）。地址对不对？服务起着没有？"
        return out
    except Exception as e:                               # noqa: BLE001
        out["elapsed"] = time.time() - t0
        out["error"] = f"{type(e).__name__}: {e}"
        return out

    out["elapsed"] = time.time() - t0
    out["size"] = len(raw)
    if len(raw) > MAX_BODY:
        raw = raw[:MAX_BODY]
        out["truncated"] = True
    ctype = out["headers"].get("Content-Type") or out["headers"].get("content-type") or ""
    out["ctype"] = ctype
    # 走到这儿说明「服务器答复了」（2xx/3xx/4xx/5xx 都算）。4xx 也是有用信息：
    # 大部分 API 把错误原因写在 body 里，比「请求失败」四个字有用得多。
    out["ok"] = True

    # ---- 二进制：图片进附件回灌，别的要给地方存
    text = None
    enc = ""
    if is_text_type(ctype):
        text, enc = decode(raw, ctype)
    elif not ctype:
        text, enc = decode(raw, ctype)                   # 没写类型就试着当文本

    if text is not None:
        out["text"], out["encoding"] = text, enc
        return out

    bare = ctype.split(";")[0].strip().lower()
    out["binary"] = True
    if str(save_to or "").strip():
        try:
            dest = registry.resolve(save_to)
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(raw)
            out["saved"] = str(dest)
        except PermissionError as e:
            out["error"] = str(e)
        except Exception as e:                           # noqa: BLE001
            out["error"] = f"存不下来：{type(e).__name__}: {e}"
        return out

    if bare in IMAGE_EXT:
        try:
            aid = attach.save_bytes(raw, IMAGE_EXT[bare])
            out["attach"] = f"[[attach:att://{aid}]]"
        except Exception as e:                           # noqa: BLE001
            out["error"] = f"图片存附件失败：{type(e).__name__}: {e}"
    return out
