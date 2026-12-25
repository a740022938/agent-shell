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

# 测试可以把它指到临时目录（跟 flows.DIR / jobs.FILE 一个套路）。
# 不指的话，测试里随手存的一张图就落进用户真正的附件库——按内容哈希命名，
# 看着像"同一张"所以不显眼，但每次都多几张没人引用的孤儿，最后占的还是用户磁盘。
DIR: Path | None = None


def root() -> Path:
    from . import config
    p = Path(DIR) if DIR else config.data_dir() / "attachments"
    p.mkdir(parents=True, exist_ok=True)
    return p


def is_image(path: str) -> bool:
    return Path(str(path)).suffix.lower() in MIME


# 认粘贴进来的本地文件路径：先吃带引号的整体，再吃不带引号到空白为止。
# 只认图片后缀、且文件真实存在；认不出的（目录、别的类型）原样留在正文。
_PATH_RE = re.compile(r'"[A-Za-z]:\\[^"]*"|[A-Za-z]:\\[^\s"]+')


def extract_attached(text: str) -> tuple[str, list[str]]:
    """把文本里的本地图片路径抽成附件。返回 (剩余正文, 附件 id 列表)。

    三种传文件习惯里，拖入和截图粘贴已经直接进附件条；这条补的是
    「复制文件地址再粘贴」——地址落在输入框文字里，不抽出来的话模型
    只会看到一串路径字符串，看不到图。
    """
    if not text:
        return text, []
    atts: list[str] = []

    def _pick(m: re.Match) -> str:
        raw = m.group(0).strip().strip('"').strip("'")
        if is_image(raw) and Path(raw).is_file():
            try:
                atts.append(save_file(raw))
                return ""          # 抽走，不留进正文
            except OSError:
                return m.group(0)
        return m.group(0)

    out = _PATH_RE.sub(_pick, text)
    out = "\n".join(line.rstrip() for line in out.splitlines()).strip()
    return out, atts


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


def name_of(att_id: str) -> str:
    """附件文件名（界面卡标题用）；找不到返回空串。"""
    p = path_of(att_id)
    return p.name if p else ""


def size_of(att_id: str) -> int:
    """附件字节数；找不到返回 0。"""
    p = path_of(att_id)
    try:
        return p.stat().st_size if p and p.is_file() else 0
    except OSError:
        return 0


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


# ---------- 回收：删掉会话以后，没人认领的图 ----------
#
# 附件是「同内容同 id」的仓库，删会话只删 json、不动图——所以仓库只会涨。
# 实测：一个会话用完，附件目录 1659 张 / 546 MB，其中九成以上没有任何会话在引用。
#
# 两个原则，都是为了「错删一张不可恢复」这件事让路：
#   1. **宽进严出**：判引用不只看 `att://<id>`，任何 16 位十六进制串都算「有人提过」。
#      因为会话里存的是裸 id（`m["images"] = [id, ...]`），只认前缀会把正在用的图判死。
#      后果是多留几张（占点地方），而不是删掉人家还要用的。
#   2. **新东西先不动**：mtime 在 `min_age_hours` 以内的不碰。图刚存下、会话还没落盘，
#      这一刻它就是「没人引用」的，但再等一秒就不是了。
#
# 扫的是 data 下的文本（会话 json / 记忆 md / 流程 / 日志），图片目录和浏览器档不扫。

_HEX_ID = re.compile(r"(?<![0-9a-f])[0-9a-f]{16}(?![0-9a-f])")
_TEXT_SUFFIX = {".json", ".jsonl", ".md", ".txt", ".log"}
_SCAN_SKIP = {"attachments", "browser-profile", "browser", "cache",
              "downloads", "backups", "regbackups", "tmp", "runs"}
_MAX_TEXT = 8 * 1024 * 1024      # 单个文本超过这个就不扫了，免得拿日志磨时间


def referenced(scan_root=None) -> set:
    """把 data 下所有文本里出现过的 16 位 id 收成一个集合。"""
    base = Path(scan_root) if scan_root else root().parent
    if not base.is_dir():
        return set()
    ids = set()
    for p in base.rglob("*"):
        try:
            if not p.is_file() or p.suffix.lower() not in _TEXT_SUFFIX:
                continue
            rel = p.relative_to(base)
        except (OSError, ValueError):
            continue
        if any(part in _SCAN_SKIP for part in rel.parts[:-1]):
            continue
        try:
            if p.stat().st_size > _MAX_TEXT:
                continue
            text = p.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        ids.update(_HEX_ID.findall(text))
    return ids


def _att_files(root_dir=None) -> list:
    d = Path(root_dir) if root_dir else root()
    if not d.is_dir():
        return []
    return [p for p in d.iterdir()
            if p.is_file() and p.suffix.lower() in MIME]


def inventory(root_dir=None, scan_root=None, min_age_hours: float = 24) -> dict:
    """只读盘点：总共几张多大、其中几张没人认领。

    `files` 是准备删的那批（给 sweep 用，别拿去乱删）。
    `young` 是「没人认领、但还没到宽限期」的那批——它们不算孤儿不敢删，
    可也**不是「在用」**。界面得把这两件事分开说，不然就是拿宽限期当挡箭牌。
    """
    import time
    files = _att_files(root_dir)
    ids = referenced(scan_root)
    now = time.time()
    dead = []
    young = 0
    total_bytes = orphan_bytes = young_bytes = 0
    for p in files:
        try:
            st = p.stat()
        except OSError:
            continue
        total_bytes += st.st_size
        if p.stem in ids:
            continue
        if now - st.st_mtime < min_age_hours * 3600:
            young += 1
            young_bytes += st.st_size
            continue
        dead.append(p)
        orphan_bytes += st.st_size
    return {
        "total": len(files),
        "total_bytes": total_bytes,
        "orphans": len(dead),
        "orphan_bytes": orphan_bytes,
        "young": young,
        "young_bytes": young_bytes,
        "files": dead,
    }


def sweep(root_dir=None, scan_root=None, min_age_hours: float = 24,
          dry_run: bool = True) -> dict:
    """清掉没人认领的图。默认只算不删（dry_run=True）。

    界面必须让人先看见「几张 / 多大」再按确认，所以这里不提供「悄悄清」的默认值。
    """
    info = inventory(root_dir=root_dir, scan_root=scan_root,
                     min_age_hours=min_age_hours)
    removed = 0
    if not dry_run:
        for p in info["files"]:
            try:
                p.unlink()
                removed += 1
            except OSError:
                continue
        # 缓存里可能正躺着刚删那张的 base64，一起丢掉
        _uri_cache.clear()
    info["removed"] = removed
    return info
