"""站点笔记：按域名记住「这站的东西怎么找」，下次进站直接喂给模型。

为什么要这个：模型每回进同一个站点都得从零摸一遍——搜索框是 `#kw` 还是 `input[name=q]`、
"提交"按钮其实是箭头图标、登录弹窗会先挡住半屏。摸一次要两三步、几张截图，
下次进来又忘光，因为截图和工具结果本来就不进会话存档。

记什么、不记什么：
    ✅ selector、元素的可见文字、一句人话提示
    ❌ 页面正文、cookie、账号、任何会变的业务数据

存放在 `data/sites/<host>.json`，一个站点一个文件，坏了删掉只丢一个站。
给模型看的是几十个字的清单，不是图——比截图省两个数量级。
"""
import json
import re
import time
from pathlib import Path

MAX_PER_HOST = 20          # 一个站点最多记这么多条，超了淘汰最久没更新的
MAX_TEXT = 200             # 单条说明的长度上限，别让笔记变成小作文


def root() -> Path:
    p = Path(__file__).resolve().parent.parent / "data" / "sites"
    p.mkdir(parents=True, exist_ok=True)
    return p


INTERNAL = ("file", "about", "data", "chrome-error", "edge", "chrome", "devtools",
            "view-source", "javascript", "blob")


def norm_host(url_or_host: str) -> str:
    """把 url 或 netloc 归一成文件名能用的 host。

    `https://www.baidu.com/s?wd=x` → `www.baidu.com`
    刻意**不**把 www 合并掉：www 站和裸域有时是两套页面，合并会张冠李戴。
    """
    s = (url_or_host or "").strip().lower()
    if not s:
        return ""
    # 先认协议：本地文件和浏览器内部页没有真 host，记了也用不上
    m = re.match(r"^([a-z][a-z0-9+.-]*):", s)
    if m and m.group(1) in INTERNAL:
        return ""
    s = re.sub(r"^[a-z][a-z0-9+.-]*://", "", s)     # 去协议
    s = s.split("/")[0].split("?")[0].split("#")[0]  # 去路径查询
    s = s.split("@")[-1]                             # 去 user:pass@
    s = s.split(":")[0]                              # 去端口
    if s.startswith("["):                            # [::1]
        s = s.split("]")[0].lstrip("[")
    if not s or s in INTERNAL:
        return ""
    if not re.match(r"^[a-z0-9.\-_\[\]:]+$", s):
        return ""
    return s[:120]


def _path(host: str) -> Path:
    return root() / f"{host}.json"


def load(host: str) -> dict:
    h = norm_host(host)
    if not h:
        return {}
    p = _path(h)
    if not p.exists():
        return {}
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(d, dict):
            return {}
        d.setdefault("host", h)
        d.setdefault("notes", [])
        return d
    except Exception:                       # noqa: BLE001  坏了当没有，别让笔记卡死流程
        return {}


def _save(host: str, data: dict) -> Path:
    h = norm_host(host)
    p = _path(h)
    data["host"] = h
    data["updated"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    p.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    return p


def add(host: str, key: str, selector: str = "", tip: str = "") -> dict:
    """记一条。同 key 覆盖（同时把 hits 累加），所以改错也是这条命令。"""
    h = norm_host(host)
    key = (key or "").strip()[:60]
    if not h:
        raise ValueError("这个页面没有能记的域名（本地文件 / 浏览器内部页不记）")
    if not key:
        raise ValueError("要告诉我这是什么东西，比如「搜索框」「登录按钮」")
    sel = (selector or "").strip()[:MAX_TEXT]
    tip = (tip or "").strip()[:MAX_TEXT]
    if not sel and not tip:
        raise ValueError("selector 和 tip 至少给一个，不然这条记了也没用")

    d = load(h)
    notes = d.get("notes") or []
    old = next((n for n in notes if n.get("key") == key), None)
    if old:
        old["selector"] = sel or old.get("selector", "")
        old["tip"] = tip or old.get("tip", "")
        old["updated"] = time.strftime("%Y-%m-%dT%H:%M:%S")
        rec = old
    else:
        rec = {"key": key, "selector": sel, "tip": tip, "hits": 0,
               "updated": time.strftime("%Y-%m-%dT%H:%M:%S")}
        notes.append(rec)
    # 超量就淘汰最久没更新的：老站的边角料不该一直占位置
    if len(notes) > MAX_PER_HOST:
        notes.sort(key=lambda n: n.get("updated") or "")
        notes = notes[-MAX_PER_HOST:]
    d["notes"] = notes
    _save(h, d)
    return rec


def touch(host: str, key: str) -> None:
    """这条笔记被用上了（点中了 / 填进去了）：记一功，淘汰时它更耐活。"""
    h = norm_host(host)
    if not h:
        return
    d = load(h)
    for n in d.get("notes") or []:
        if n.get("key") == key:
            n["hits"] = int(n.get("hits") or 0) + 1
            _save(h, d)
            return


def touch_by_selector(host: str, selector: str) -> None:
    """按 selector 对齐记功：真拿这个选择器点中了，说明这条笔记是对的。

    不按 key 猜——模型点的时候用的一定是 selector，key 只是它自己起的名字。
    """
    sel = (selector or "").strip()
    h = norm_host(host)
    if not h or not sel:
        return
    d = load(h)
    hit = False
    for n in d.get("notes") or []:
        if (n.get("selector") or "").strip() == sel:
            n["hits"] = int(n.get("hits") or 0) + 1
            hit = True
    if hit:
        _save(h, d)


def notes_of(host: str) -> list:
    return list(load(host).get("notes") or [])


def render(host: str, limit: int = 8) -> str:
    """拼成给模型看的那几行。没有笔记返回空串（调用方据此不加尾巴）。"""
    ns = notes_of(host)
    if not ns:
        return ""
    ns = sorted(ns, key=lambda n: (-int(n.get("hits") or 0), n.get("key") or ""))[:limit]
    lines = []
    for n in ns:
        bit = []
        if n.get("selector"):
            bit.append(n["selector"])
        if n.get("tip"):
            bit.append(n["tip"])
        lines.append(f"· {n.get('key')} → " + " ｜ ".join(bit))
    total = len(notes_of(host))
    head = f"【这个站点你记过 {total} 条】"
    tail = "\n（笔记对不上就以页面实际为准，用 note_site 改掉它）"
    more = f"\n…还有 {total - len(ns)} 条，用 site_notes 看全" if total > len(ns) else ""
    return head + "\n" + "\n".join(lines) + more + tail


def all_hosts() -> list:
    out = []
    for p in sorted(root().glob("*.json")):
        d = load(p.stem)
        out.append({"host": d.get("host") or p.stem,
                    "count": len(d.get("notes") or []),
                    "updated": d.get("updated") or ""})
    return out


def forget(host: str, key: str = "") -> int:
    """删一条（key 空则清空整站）。返回删掉的条数。"""
    h = norm_host(host)
    if not h:
        return 0
    d = load(h)
    notes = d.get("notes") or []
    if not key:
        _save(h, dict(d, notes=[]))
        return len(notes)
    keep = [n for n in notes if n.get("key") != key]
    _save(h, dict(d, notes=keep))
    return len(notes) - len(keep)
