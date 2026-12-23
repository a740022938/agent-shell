"""项目档案：一张卡记「这个项目本身」的固定信息。

跟 `memory.md` 分工：
- `memory.md` 记零散的跨会话结论（用户偏好、技术决策、坑怎么绕）；
- `projects.md` 记一张结构化项目卡：路径、技术栈、启动方式、关键文件、
  已知坑、未决问题、最近改动。开工时只把当前工作目录命中的那张卡带进
  上下文，其余按需 `load_project` 查，不整仓灌。

纯文本 markdown，人能读、能手改；项目量级几个到十几个，不用向量库。
读不出文件一律当空，不抛——档案是锦上添花，不能反过来把启动搞挂。
"""
from __future__ import annotations

import re
import time
from pathlib import Path

from . import config

PATH: Path = config.ROOT / "data" / "projects.md"

# 固定字段：key ↔ 中文标签。顺序就是卡片上的排版顺序。
FIELDS: list[tuple[str, str]] = [
    ("path", "路径"),
    ("stack", "技术栈"),
    ("entry", "启动方式"),
    ("files", "关键文件"),
    ("pitfalls", "已知坑"),
    ("open_issues", "未决问题"),
    ("last_change", "最近改动"),
]
LABEL_TO_KEY: dict[str, str] = {label: key for key, label in FIELDS}

MAX_NAME_CHARS = 40
MAX_VALUE_CHARS = 300
DIGEST_CHARS = 600          # 带进 system prompt 的卡片字数预算

HEAD = """# 项目档案

这里记「这个项目本身」的固定信息：路径、技术栈、入口、关键文件、已知坑、未决问题。
跟跨会话记忆（memory.md）分工：记忆记零散结论，这里记一张卡。由 Agent 自己维护，
看着哪条不对，直接改这一行就行。
"""

_FIELD_RE = re.compile(r"^[-•·]\s*(.+?)\s*[：:]\s*(.*)$")


def _norm_path(p: str) -> str:
    """路径归一化用于比较：去尾分隔符、小写。不 resolve（路径可能不在本机）。"""
    s = (p or "").strip().replace("/", "\\")
    while s.endswith("\\"):
        s = s[:-1]
    return s.lower()


def _read() -> list[dict]:
    """[{name, fields: {key: value}, updated: date}, ...]。文件不在就当空。"""
    if not PATH.exists():
        return []
    try:
        text = PATH.read_text(encoding="utf-8")
    except OSError:
        return []

    out: list[dict] = []
    cur: dict | None = None
    for raw in text.splitlines():
        line = raw.rstrip()
        if line.startswith("## "):
            name = line[3:].strip()
            if name:
                cur = {"name": name, "fields": {}, "updated": ""}
                out.append(cur)
            continue
        if cur is None:
            continue
        m = _FIELD_RE.match(line.strip())
        if not m:
            continue
        label, value = m.group(1).strip(), m.group(2).strip()
        key = LABEL_TO_KEY.get(label)
        if key and value:
            cur["fields"][key] = value
        elif label == "更新日期" and value:
            cur["updated"] = value
    return out


def _write(cards: list[dict]) -> None:
    lines = [HEAD.rstrip(), ""]
    today = time.strftime("%Y-%m-%d")
    for card in cards:
        lines.append(f"## {card['name']}")
        lines.append("")
        for key, label in FIELDS:
            value = card["fields"].get(key)
            if value:
                lines.append(f"- {label}：{value}")
        if card.get("updated"):
            lines.append(f"- 更新日期：{card['updated']}")
        lines.append("")
    PATH.parent.mkdir(parents=True, exist_ok=True)
    PATH.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")


def _card_name(name: str, path: str) -> str:
    """项目名：给了用给的；没给从路径末尾目录取。"""
    n = " ".join((name or "").split())
    if n:
        return n[:MAX_NAME_CHARS]
    p = Path((path or "").strip())
    return (p.name or "未命名项目")[:MAX_NAME_CHARS]


def _same_card(card: dict, name: str, path: str) -> bool:
    """是不是同一张卡：名字相同，或路径互相前缀包含。"""
    if name and card["name"].strip() == name.strip():
        return True
    cp = _norm_path(card["fields"].get("path", ""))
    qp = _norm_path(path)
    if cp and qp:
        if cp == qp or cp.startswith(qp + "\\") or qp.startswith(cp + "\\"):
            return True
    return False


def save(name: str = "", path: str = "", **fields: str) -> str:
    """写一张卡，字段级合并：传了非空值才改，没传的字段保留原样。

    空字段不覆盖已有值；项目名或路径都空就拒绝。
    """
    clean: dict[str, str] = {}
    for key, _label in FIELDS:
        v = " ".join((fields.get(key) or "").split())
        if v:
            clean[key] = v[:MAX_VALUE_CHARS]
    if path:
        clean["path"] = " ".join(path.split())[:MAX_VALUE_CHARS]

    if not clean and not name:
        return "没写任何内容。要记哪个项目、哪一项信息，至少给个项目名或路径。"

    cards = _read()
    today = time.strftime("%Y-%m-%d")
    target = None
    for card in cards:
        if _same_card(card, name, clean.get("path", "")):
            target = card
            break

    if target is None:
        pname = _card_name(name, clean.get("path", ""))
        target = {"name": pname, "fields": {}, "updated": today}
        cards.append(target)
    else:
        # 名字给了就用新名字；没给保留旧名。
        if name and name.strip():
            target["name"] = _card_name(name, "")
        target["updated"] = today

    for key, value in clean.items():
        target["fields"][key] = value

    _write(cards)
    return f"已记入项目卡「{target['name']}」。"


# 字段整块裁的保底优先级：先保这几项，其余字段超预算时先整块剔掉。
# FIELDS 排版顺序不变，这里只决定裁剪时谁先被砍。
KEEP_FIRST: tuple[str, ...] = ("path", "stack", "entry")
# 超预算时先被整块剔掉的次要字段（在 KEEP_FIRST 之外）。
DROP_FIRST: tuple[str, ...] = ("open_issues", "pitfalls", "last_change", "files")


def _format_card(card: dict, fields: list[tuple[str, str]] | None = None) -> str:
    lines = [f"## {card['name']}"]
    order = fields or FIELDS
    for key, label in order:
        value = card["fields"].get(key)
        if value:
            lines.append(f"- {label}：{value}")
    if card.get("updated"):
        lines.append(f"- 更新日期：{card['updated']}")
    return "\n".join(lines)


def _match(query: str, path: str) -> list[dict]:
    """按名字子串或路径前缀找卡。"""
    q = (query or "").strip().lower()
    qp = _norm_path(path)
    hits: list[dict] = []
    for card in _read():
        cp = _norm_path(card["fields"].get("path", ""))
        name_hit = bool(q) and q in card["name"].lower()
        path_hit = bool(qp) and (cp == qp or cp.startswith(qp + "\\") or qp.startswith(cp + "\\"))
        if name_hit or path_hit:
            hits.append(card)
    return hits


def load(query: str = "", path: str = "") -> str:
    """查一张项目卡。名字子串或路径前缀都行；命中多张列候选，不替人猜。"""
    if not query and not path:
        rows = list_rows()
        if not rows:
            return "项目档案还是空的。碰到值得记的项目，用 save_project 存一张卡。"
        return "现有项目：" + "、".join(r["name"] for r in rows)

    hits = _match(query, path)
    if not hits:
        return (f"档案里没有匹配「{query or path}」的项目卡。"
                "要么换个名字/路径，要么这个项目还没存过。")
    if len(hits) == 1:
        return _format_card(hits[0])

    lines = [f"命中 {len(hits)} 个项目，不敢替你猜是哪一个："]
    for i, card in enumerate(hits[:8], 1):
        p = card["fields"].get("path", "")
        lines.append(f"  {i}. {card['name']}" + (f"（{p}）" if p else ""))
    if len(hits) > 8:
        lines.append(f"  …还有 {len(hits) - 8} 个")
    return "\n".join(lines)


def list_rows() -> list[dict]:
    """列所有项目：{name, path, gist}。"""
    out = []
    for card in _read():
        gist = card["fields"].get("last_change") or card["fields"].get("stack") or ""
        out.append({
            "name": card["name"],
            "path": card["fields"].get("path", ""),
            "gist": gist[:60],
        })
    return out


def match_for(work_dir: str) -> dict | None:
    """当前工作目录命中哪张卡：路径前缀互相包含。没命中回 None。"""
    wd = _norm_path(work_dir or "")
    if not wd:
        return None
    for card in _read():
        cp = _norm_path(card["fields"].get("path", ""))
        if cp and (cp == wd or cp.startswith(wd + "\\") or wd.startswith(cp + "\\")):
            return card
    return None


def _fit_card(card: dict, budget: int) -> str:
    """按字段整块裁，不拦腰切断字段名/值。

    先把次要字段整块剔掉，再看核心字段是否还装得下；核心字段也超预算时，
    才退回整卡尾部截断带省略号（兜底，保开头的路径/栈/入口）。
    """
    body = _format_card(card)
    if len(body) <= budget:
        return body

    # 逐步剔次要字段，按 DROP_FIRST 顺序一个一个整块剔，直到整块装得下。
    kept = [key for key, _label in FIELDS]
    for drop in DROP_FIRST:
        if len(body) <= budget:
            break
        kept = [k for k in kept if k != drop]
        sub = [(k, lab) for k, lab in FIELDS if k in kept]
        body = _format_card(card, sub)

    if len(body) <= budget:
        return body

    # 兜底：连核心字段都超预算，才尾部截断（保开头结论性信息）。
    return body[:budget].rstrip() + "…"


def digest_for(work_dir: str, budget: int = DIGEST_CHARS) -> str:
    """开工带进 system prompt 的那张卡；没命中返回空串。"""
    card = match_for(work_dir)
    if not card:
        return ""
    body = _fit_card(card, budget)
    return ("## 当前项目档案（和当前实际看到的冲突时，以当前看到的为准）\n"
            + body)
