"""会话存取：data/sessions/<会话id>.json，一个会话一个文件。

写坏一个文件不会连累其他会话；删会话就是删文件。
"""
import json
import time
from pathlib import Path

from . import config
from .session import Session

SUBDIR = "sessions"


def _dir() -> Path:
    return config.data_dir(SUBDIR)


def path_of(sid: str) -> Path:
    return _dir() / f"{sid}.json"


def list_meta(limit: int = 200) -> list:
    """按最近更新倒序：[{id, title, updated, count}]，跳过读不了的文件。"""
    out = []
    for p in _dir().glob("*.json"):
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            continue
        out.append({
            "id": d.get("id") or p.stem,
            "title": d.get("title") or "未命名",
            "updated": d.get("updated") or d.get("created") or 0,
            "count": len(d.get("messages") or []),
        })
    out.sort(key=lambda x: x["updated"], reverse=True)
    return out[:limit]


def load(sid: str) -> Session:
    d = json.loads(path_of(sid).read_text(encoding="utf-8"))
    return Session.from_dict(d)


def save(s: Session) -> Path:
    s.updated = time.time()
    if not s.title:
        s.title = s.make_title()
    p = path_of(s.id)
    p.write_text(json.dumps(s.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
    return p


def delete(sid: str) -> None:
    try:
        path_of(sid).unlink()
    except FileNotFoundError:
        pass
