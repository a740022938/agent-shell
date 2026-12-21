"""发 HTTP 请求的工具：把 core/net.py 的结果说成人话。

工具层不判断任何「能不能发」——那是内核的事。这里只管：
发通了写清楚状态码和正文，没发通写清楚是连不上还是等太久。
"""
from __future__ import annotations

from ... import net
from ..registry import tool

MAX_SHOW = 3000          # 正文给模型看的上限字数，剩下的说「还有多少字」


def _kb(n: int) -> str:
    if n < 1024:
        return f"{n} 字节"
    if n < 1024 * 1024:
        return f"{n / 1024:.1f} KB"
    return f"{n / 1024 / 1024:.1f} MB"


def _auth_headers(url: str, headers: dict | None) -> dict:
    """命中已登记服务商的地址时，自动带上它存的 key；显式传了 Authorization 不覆盖。

    之前踩过：打本机 8080 先吃 401 missing key，模型只能翻配置文件自己找 key。
    只对配置里登记过的 base_url 前缀生效，不会把本地 key 带到没登记的外网地址。
    """
    h = dict(headers or {})
    if any(k.lower() == "authorization" for k in h):
        return h
    try:
        from ... import config
        cfg = config.load()
    except Exception:                                # noqa: BLE001
        return h
    target = str(url or "").strip().rstrip("/")
    for p in (cfg.get("providers") or {}).values():
        p = p or {}
        base = str(p.get("base_url") or "").strip().rstrip("/")
        key = str(p.get("api_key") or "")
        if not base or not key:
            continue
        if target == base or target.startswith(base + "/"):
            h["Authorization"] = f"Bearer {key}"
            break
    return h


@tool(
    "http_request",
    "往一个网址发一次 HTTP 请求，把答复带回来。用来调本机服务（ComfyUI 8188、llama.cpp 8686 这类）、"
    "调公开 API、往自建服务提交数据。支持 GET / POST / PUT / PATCH / DELETE。"
    "只查数据用 GET；发数据用 json_body（自动带 application/json）。"
    "打配置里已登记的服务会自动带上存好的 key，不用自己翻文件找；"
    "回来的图片会直接存成附件给你看，别的二进制要给 save_to 才存得下来。",
    {
        "type": "object",
        "properties": {
            "url": {"type": "string",
                    "description": "完整网址，必须带 http:// 或 https://，"
                                   "比如 http://127.0.0.1:8686/v1/models"},
            "method": {"type": "string",
                       "enum": ["GET", "POST", "PUT", "PATCH", "DELETE"],
                       "description": "默认 GET"},
            "headers": {"type": "object", "additionalProperties": True,
                        "description": "额外的请求头，比如 {\"Authorization\": \"Bearer xxx\"}"},
            "params": {"type": "object", "additionalProperties": True,
                       "description": "拼在网址后面的查询参数，比如 {\"q\": \"天气\", \"n\": 5}"},
            "json_body": {"type": "object", "additionalProperties": True,
                          "description": "以 JSON 发出去的请求体（自动设 Content-Type）"},
            "form": {"type": "object", "additionalProperties": True,
                     "description": "以表单形式发出去（application/x-www-form-urlencoded）"},
            "data": {"type": "string",
                     "description": "以纯文本发出去的请求体（前三样都更常用）"},
            "timeout": {"type": "number",
                        "description": f"等多久算超时（秒），默认 30，最多 {net.TIMEOUT_MAX}"},
            "save_to": {"type": "string",
                        "description": "回来的是二进制（图片以外的 pdf/zip/音频…）就存到这个路径"},
            "allow_insecure": {"type": "boolean",
                               "description": "跳过 https 证书校验（自签证书的本机服务才用），默认不跳"},
        },
        "required": ["url"],
    },
    group="web",
    mode="write",
)
def http_request(url: str, method: str = "GET", headers=None, params=None,
                 json_body=None, form=None, data: str = "", timeout: float = 30,
                 save_to: str = "", allow_insecure: bool = False) -> str:
    r = net.request(url=url, method=method, headers=_auth_headers(url, headers),
                    params=params,
                    json_body=json_body, form=form, data=(data or None),
                    timeout=timeout, save_to=save_to,
                    allow_insecure=bool(allow_insecure))

    if r["error"] and not r["status"]:
        return f"{method or 'GET'} {r['url'] or url} 没发通：{r['error']}"
    if not r["ok"]:
        return f"{method or 'GET'} {r['url']} 没发通：{r['error'] or '不知道什么原因'}"

    head = (f"{method or 'GET'} → {r['status']} {r['reason']}（{r['elapsed']:.2f} 秒，"
            f"{_kb(r['size'])}{'，只读了前 4MB' if r['truncated'] else ''}）")
    if r["final_url"] and r["final_url"] != r["url"]:
        head += f"\n实际地址（跟过跳转）：{r['final_url']}"

    # ---- 二进制
    if r.get("binary"):
        kind = r["ctype"].split(";")[0].strip() or "没写类型"
        lines = [head, f"类型：{kind}"]
        if r["saved"]:
            lines.append(f"已存到：{r['saved']}")
        elif r["attach"]:
            lines.append(f"这是张图，直接看：\n{r['attach']}")
        elif r["error"]:
            lines.append(r["error"])
        else:
            lines.append("这是二进制，没往对话里塞。要留下它，给 save_to 指定一个路径。")
        return "\n".join(lines)

    # ---- 文本
    lines = [head, f"类型：{r['ctype'] or '没写'}（按 {r['encoding'] or '?'} 解）"]
    body = r["text"] or ""
    if not body.strip():
        lines.append("正文：空的")
        return "\n".join(lines)
    show = body[:MAX_SHOW]
    lines.append("正文：")
    lines.append(show)
    if len(body) > MAX_SHOW:
        lines.append(f"…… 还有 {len(body) - MAX_SHOW} 字（正文共 {len(body)} 字）")
    if "event-stream" in (r["ctype"] or "").lower():
        lines.append("（这是流式响应，只截了开头一段。真用的时候别开 stream）")
    return "\n".join(lines)
