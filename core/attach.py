"""图片附件仓库：消息里只存 id，发请求前才读成 base64。

为什么不把 base64 直接塞进消息：一张截图几 MB，编成 base64 进 json 再翻三倍，
几轮对话就能把会话文件撑到几十 MB——存档、复制、上下文估算全被拖垮。
所以消息里只写 att://<id>，真文件躺在 data/attachments/<id>.<ext>，
只在 client.stream() 准备发请求的那一刻就地展开成 data URI。

这样还有一个好处：估算 token 时看到的永远是那个短短的 att://xxxx，
图片按固定值计价（见 context.IMAGE_TOKENS），不会因为换了张高清图就爆预算。
"""
import base64
import hashlib
import re
from pathlib import Path

PREFIX = "att://"

MIME = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".bmp": "image/bmp",
}

_ID_RE = re.compile(r"^[0-9a-f]{16}$")
_uri_cache = {}          # id → "data:image/png;base64,..."，省得每轮重编码同一张


def root() -> Path:
    from . import config
    p = config.data_dir() / "attachments"
    p.mkdir(parents=True, exist_ok=True)
    return p


def is_image(path: str) -> bool:
    return Path(str(path)).suffix.lower() in MIME


def save_bytes(data: bytes, ext: str = ".png") -> str:
    """存一张图，返回 id（同内容同 id，自动去重）。"""
    ext = ext.lower() if ext else ".png"
    if ext not in MIME:
        ext = ".png"
    h = hashlib.sha1(data).hexdigest()[:16]
    p = root() / f"{h}{ext}"
    if not p.exists():
        p.write_bytes(data)
    return h


def save_file(path: str) -> str:
    p = Path(path)
    return save_bytes(p.read_bytes(), p.suffix)


def path_of(att_id: str) -> Path | None:
    if not att_id or not _ID_RE.match(str(att_id)):
        return None
    hit = sorted(root().glob(f"{att_id}.*"))
    return hit[0] if hit else None


def data_uri(att_id: str) -> str | None:
    """组 data URI。文件不在了返回 None（别让一个丢掉的附件卡死整轮对话）。"""
    att_id = str(att_id or "")
    if att_id in _uri_cache:
        return _uri_cache[att_id]
    p = path_of(att_id)
    if p is None:
        return None
    mime = MIME.get(p.suffix.lower(), "image/png")
    uri = f"data:{mime};base64," + base64.b64encode(p.read_bytes()).decode()
    _uri_cache[att_id] = uri
    return uri


def local_path(att_id: str) -> str:
    """给界面用的真实路径（点开看大图）。找不到返回空串。"""
    p = path_of(att_id)
    return str(p) if p else ""


def _expand_part(part):
    if not isinstance(part, dict) or part.get("type") != "image_url":
        return part
    url = ((part.get("image_url") or {}).get("url") or "")
    if not url.startswith(PREFIX):
        return part
    uri = data_uri(url[len(PREFIX):])
    if not uri:
        return {"type": "text", "text": "[这张图已经找不到了]"}
    return {"type": "image_url", "image_url": {"url": uri}}


def expand(messages: list) -> list:
    """把 att:// 就地换成 data URI。返回新的 list，不改调用方的对象。"""
    out = []
    for m in messages:
        content = m.get("content")
        if isinstance(content, list):
            m = dict(m, content=[_expand_part(p) for p in content])
        out.append(m)
    return out


def count(messages: list) -> int:
    n = 0
    for m in messages:
        content = m.get("content")
        if isinstance(content, list):
            n += sum(1 for p in content
                     if isinstance(p, dict)
                     and ((p.get("image_url") or {}).get("url") or "").startswith(PREFIX))
    return n
