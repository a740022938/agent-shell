"""待定沉淀候选账：前几轮收口攒下、还没定要不要进长期记忆的项。

跟 `memory.md` / `projects.md` 分工：
- `memory.md` 是已经拍板记下的长期事实；
- 这里是壳侧从每轮结论里规则化摆出来的**待定候选**，开工时带进上下文，
  由模型判断仍成立就用 remember 落进 `memory.md`，过程性、临时输出忽略。

防脏优先于兜底：壳只摆候选，落不落长期记忆仍由模型 remember 一手定；
remember 成功后，这里把说同一件事的候选勾掉（对不上号的不强删，靠限量淘汰兜底）。

纯文本 markdown，人能读、能手改；量级十几条，不用向量库。
读不出文件一律当空，不抛——候选账是锦上添花，不能反过来把启动搞挂。
"""
from __future__ import annotations

import os
import re
import time
from pathlib import Path

from . import config, memory

# 测试期间（回归脚本设了 AGENT_LOG_DIR）候选账一起改道，不然跑一趟回归，
# 真机 data\pending.md 里攒一串 mock 会话的假候选。
_ENV_DIR = (os.environ.get("AGENT_LOG_DIR") or "").strip()
_STATE = Path(_ENV_DIR) if _ENV_DIR else None
PATH: Path = (_STATE / "pending.md") if _STATE else (config.ROOT / "data" / "pending.md")

MAX_ITEMS = 10          # 账里最多留几条，超出砍最旧
DIGEST_CHARS = 600      # 带进 system prompt 的字数预算
MIN_CHARS = 12          # 太短的不比相似度，整条被长条包住容易误判

HEAD = """# 待定沉淀候选

前几轮收口攒下、还没定要不要进长期记忆的项。开工时带上：仍成立就用 remember
落进长期记忆；过程性、临时输出忽略。记进长期记忆后，这条会自动勾掉。
"""

_ITEM_RE = re.compile(r"^[-•·]\s*(.*)$")
_DATE_PREFIX = " · "


def _read() -> list[dict]:
    """[{date, sid, text}, ...]。文件不在就当空的。"""
    if not PATH.exists():
        return []
    try:
        text = PATH.read_text(encoding="utf-8")
    except OSError:
        return []
    out: list[dict] = []
    for raw in text.splitlines():
        m = _ITEM_RE.match(raw.strip())
        if not m:
            continue
        body = m.group(1).strip()
        if not body:
            continue
        date, sid, txt = "", "", body
        # 形如「2026-12-24 · [会话 xxxx] 正文」
        if " · " in body:
            left, _, rest = body.partition(" · ")
            if len(left) == 10 and left[4] == "-" and left[7] == "-":
                date, body = left, rest
                if body.startswith("[") and "]" in body:
                    sid, _, body = body.partition("]")
                    sid = sid[1:].strip().removeprefix("会话").strip()
                    body = body.strip()
        out.append({"date": date, "sid": sid, "text": body})
    return out


def _write(items: list[dict]) -> None:
    lines = [HEAD.rstrip(), ""]
    for it in items:
        head = f"- {it['date']}{_DATE_PREFIX}" if it.get("date") else "- "
        if it.get("sid"):
            head += f"[会话 {it['sid']}] "
        lines.append(head + it["text"])
    PATH.parent.mkdir(parents=True, exist_ok=True)
    PATH.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")


def add(items: list[str], sid: str = "") -> int:
    """收口入账：追加本轮候选，完全重复的跳过，超出上限砍最旧。返回新增条数。"""
    fresh = [" ".join((t or "").split()) for t in (items or [])]
    fresh = [t for t in fresh if t]
    if not fresh:
        return 0
    try:
        items_all = _read()
        existing = {i["text"] for i in items_all}
        today = time.strftime("%Y-%m-%d")
        added = 0
        for t in fresh:
            if t in existing:
                continue
            items_all.append({"date": today, "sid": sid, "text": t})
            existing.add(t)
            added += 1
        if len(items_all) > MAX_ITEMS:
            items_all = items_all[-MAX_ITEMS:]
        _write(items_all)
        return added
    except OSError:
        return 0


def _similar(a: str, b: str) -> float:
    """两条候选/记忆是不是说同一件事；取二元组重叠与包含率的较大值。"""
    return max(memory.similarity(a, b), memory.containment(a, b))


def consume(text: str) -> int:
    """记进长期记忆后，勾掉账里说同一件事的候选。返回勾掉条数。

    防脏：太短的不比（容易整条被包住误删）；阈值定高，对不上号的留给限量淘汰，
    不在这里硬删。
    """
    body = " ".join((text or "").split())
    if len(body) < MIN_CHARS:
        return 0
    try:
        items_all = _read()
        kept, dropped = [], 0
        for it in items_all:
            t = it["text"]
            if (len(t) >= MIN_CHARS and len(body) >= MIN_CHARS
                    and _similar(body, t) >= 0.80):
                dropped += 1
                continue
            kept.append(it)
        if dropped:
            _write(kept)
        return dropped
    except OSError:
        return 0


def digest(budget: int = DIGEST_CHARS) -> str:
    """开工带进 system prompt 的一段；账空返回空串。"""
    try:
        items = _read()
    except OSError:
        return ""
    if not items:
        return ""

    # 从新往旧拿，超预算先丢旧的；单条截断护长度。
    used, keep = 0, []
    for it in reversed(items):
        cost = len(it["text"]) + 24
        if used + cost > budget and keep:
            break
        keep.append(it)
        used += cost
    keep.reverse()

    lines = ["## 待定沉淀候选（前几轮攒下、还没定要不要进长期记忆）"]
    for it in keep:
        lines.append("- " + it["text"][:memory.MAX_ITEM_CHARS])
    lines.append("仍成立就用 remember 记进长期记忆；临时输出、过程性内容忽略，不必逐条回应。")
    return "\n".join(lines)
