"""会话存取：data/sessions/<会话id>.json，一个会话一个文件。

写坏一个文件不会连累其他会话；删会话就是删文件。

除了「读写一个会话」，这里还管跨会话的两件事：
    找   search()  按关键词翻遍所有旧会话，回命中片段
    列   recent()  最近动过哪几个，给 system prompt 里的「最近会话」用

为什么不建索引：几十个 JSON、合计几十 KB，全量扫一次几毫秒；
而索引得跟着每次保存维护，一旦落后，搜出来的和实际存的对不上——
这类 bug 最难查。等哪天会话上千了再说。
"""
import json
import re
import time
from pathlib import Path

from . import config, secret
from .session import Session, gist_of

SUBDIR = "sessions"
# id 会被拼进路径，先验再用：只认自家生成的样子（时间戳 + 随机尾巴）
SID_OK = re.compile(r"^[0-9A-Za-z][0-9A-Za-z\-]*$")
SNIP_PAD = 36          # 命中片段前后各留多少字
MSG_CAP = 400          # 单条消息最多贡献这么多字


def _dir() -> Path:
    return config.data_dir(SUBDIR)


def safe_id(sid: str) -> str:
    """合规就原样返回，不合规返回空串。"""
    sid = (sid or "").strip()
    return sid if SID_OK.match(sid) else ""


def path_of(sid: str) -> Path:
    return _dir() / f"{sid}.json"


def _gist(d: dict) -> str:
    """摘要以正文为准：每次读都从消息现算。

    文件里存的 `gist` 只是**给人看的快照**（打开 JSON 能一眼看到这轮干了什么），
    不作为读取来源——摘要的规则一改（比如这次洗掉 markdown 记号），
    存下来的旧摘要就成了脏数据，还得等每条会话被重新保存才更新。
    现算的代价是扫一遍消息、遇到最后一条答复就停，几十个会话也就几毫秒。
    """
    return gist_of(d.get("messages") or []) or (d.get("gist") or "").strip()


def list_meta(limit: int = 200) -> list:
    """按最近更新倒序：[{id, title, gist, updated, count}]，跳过读不了的文件。"""
    out = []
    for p in _dir().glob("*.json"):
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            continue
        out.append({
            "id": d.get("id") or p.stem,
            "title": d.get("title") or "未命名",
            "gist": _gist(d),
            "updated": d.get("updated") or d.get("created") or 0,
            "count": len(d.get("messages") or []),
        })
    out.sort(key=lambda x: x["updated"], reverse=True)
    return out[:limit]


def recent(n: int = 3, exclude: str = "") -> list:
    """最近动过的几个会话，去掉当前这个（不然模型会以为自己就是上一条活）。"""
    metas = [m for m in list_meta(limit=n + 4) if m.get("id") != exclude]
    return metas[:n]


def _snip(text: str, word: str, pad: int = SNIP_PAD) -> str:
    """命中点前后各留一点。整条塞回去，几条就把上下文吃光了。"""
    t = " ".join((text or "").split())
    if not t:
        return ""
    i = t.lower().find((word or "").lower())
    if i < 0:
        return t[:MSG_CAP]
    a, b = max(0, i - pad), min(len(t), i + len(word) + pad)
    return ("…" if a else "") + t[a:b] + ("…" if b < len(t) else "")


def search(query: str = "", limit: int = 6, per: int = 2) -> list:
    """按关键词翻旧会话，返回 [{id, title, gist, updated, count, matched, hits}]。

    多词**先严后宽**，不是死板的 AND：全都命中的排前面；一个都没全中也不会空手而归。
    实测本地 35B 第一句就会堆三四个词（「list_tools 元工具 提交 测试」），
    严格 AND 直接回「没找到」，它只好换个词再来一遍——白烧两步。
    `matched` 记着这个会话命中了哪几个词，上层据此提示「没有全中」。
    """
    words = [w for w in (query or "").lower().split() if w]
    if not words:
        return []

    rows = []
    for p in _dir().glob("*.json"):
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            continue
        gist = _gist(d)
        head_low = ((d.get("title") or "") + " " + gist).lower()

        matched, hits = [], []
        for w in words:
            found = w in head_low
            for m in d.get("messages") or []:
                txt = m.get("content") or ""
                if w not in txt.lower():
                    continue
                found = True
                if len(hits) < per:
                    hits.append({"role": m.get("role") or "",
                                 "text": _snip(txt, w), "word": w})
                break                      # 一个词只取第一条，别让同一个词刷满名额
            if found:
                matched.append(w)
        if not matched:
            continue

        rows.append({
            "id": d.get("id") or p.stem,
            "title": d.get("title") or "未命名",
            "gist": gist,
            "updated": d.get("updated") or d.get("created") or 0,
            "count": len(d.get("messages") or []),
            "matched": matched,
            "hits": hits,
        })

    # 全中的一组在前；组内按命中词数、再按最近更新。同分时时间说了算。
    rows.sort(key=lambda r: (len(r["matched"]) == len(words),
                             len(r["matched"]), r["updated"]), reverse=True)
    return rows[:limit]


def load(sid: str) -> Session:
    d = json.loads(path_of(sid).read_text(encoding="utf-8"))
    return Session.from_dict(d)


def save(s: Session) -> Path:
    s.updated = time.time()
    if not s.title:
        s.title = s.make_title()
    # 摘要每次落盘都重算：它得跟着最后一句答复走，不能是存进去那天的旧结论
    s.gist = s.auto_gist()
    p = path_of(s.id)
    # 落盘前把密钥抹掉：会话文件会被翻出来、拷走、贴给别人看，
    # 里面一句「读一下我的配置」就能把整串 key 带进去。抹了照样读得懂在说什么。
    data = secret.scrub_deep(s.to_dict(), secret.known(config.load()))
    p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return p


def delete(sid: str) -> None:
    try:
        path_of(sid).unlink()
    except FileNotFoundError:
        pass
