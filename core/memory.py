"""跨会话记忆：把「下次还会用到的事实」存成一份 Markdown，开工时自动带上。

为什么不用向量库：条目量级是几十到几百条，关键词和分节就够定位；
一份人能读、能手改的纯文本，比黑箱索引更容易判断「是哪句记歪了」。

记什么、不记什么由 system prompt 里的规则管，这里只负责存取：
- 一条 = 日期 + 一句话，按 `## 节名` 分组
- 总量有上限，满了会在 remember 时提醒（不自动删，删不删由人定）
"""
import time
from pathlib import Path

from . import config

PATH: Path = config.ROOT / "data" / "memory.md"

MAX_ITEMS = 80          # 总条数软上限，超了只提醒、不自动删
MAX_ITEM_CHARS = 200    # 单条长度上限
DIGEST_CHARS = 4000     # 注入 system prompt 的字数预算

HEAD = """# 记忆

这里记的是「下次还会用到的事实」，不是过程。分节写，一条一句话。
由 Agent 自己维护；看着哪条不对，直接改这一行就行。
"""


def _read() -> list[tuple[str, list[tuple[str, str]]]]:
    """[(节名, [(日期, 正文), ...]), ...]。文件不在就当空的。"""
    if not PATH.exists():
        return []
    try:
        text = PATH.read_text(encoding="utf-8")
    except OSError:
        return []
    out: list[tuple[str, list[tuple[str, str]]]] = []
    cur = None
    for raw in text.splitlines():
        line = raw.rstrip()
        if line.startswith("## "):
            cur = (line[3:].strip(), [])
            out.append(cur)
            continue
        if cur is None:
            continue
        s = line.strip()
        if not s.startswith("- "):
            continue
        body = s[2:].strip()
        if not body:
            continue
        # 统一成「日期 · 正文」；老条目没带日期就补个空
        if " · " in body:
            date, _, txt = body.partition(" · ")
            if len(date) == 10 and date[4] == "-" and date[7] == "-":
                cur[1].append((date, txt.strip()))
                continue
        cur[1].append(("", body))
    return out


def _write(sections: list[tuple[str, list[tuple[str, str]]]]) -> None:
    lines = [HEAD.rstrip(), ""]
    for title, items in sections:
        lines.append(f"## {title}")
        lines.append("")
        for date, text in items:
            lines.append(f"- {date} · {text}" if date else f"- {text}")
        lines.append("")
    PATH.parent.mkdir(parents=True, exist_ok=True)
    PATH.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")


def count() -> int:
    return sum(len(items) for _, items in _read())


def remember(section: str, text: str) -> str:
    """记一条。同一节里正文完全一样的不重写，只把日期推到今天。"""
    body = " ".join((text or "").split())
    if not body:
        return "没写内容。要说清记的是什么，一句话，比如「回归脚本用 tests\\regress.ps1，54 个」。"
    if len(body) > MAX_ITEM_CHARS:
        return (f"这条太长了（{len(body)} 字，上限 {MAX_ITEM_CHARS}）。"
                "记忆只放结论，把推导和过程留在对话里。")

    title = (section or "其它").strip() or "其它"
    today = time.strftime("%Y-%m-%d")
    sections = _read()

    for name, items in sections:
        if name != title:
            continue
        for i, (_, old) in enumerate(items):
            if old == body:                      # 已经记过，只更新日期
                items[i] = (today, body)
                _write(sections)
                return f"这条已经在「{title}」里了，日期更新到今天。"
        items.append((today, body))
        _write(sections)
        n = count()
        tip = ("" if n <= MAX_ITEMS else
               f"\n注意：记忆已 {n} 条（软上限 {MAX_ITEMS}），哪天觉得啰嗦了该清一清。")
        return f"已记入「{title}」：{body}{tip}"

    sections.append((title, [(today, body)]))
    _write(sections)
    return f"已记入「{title}」：{body}"


def recall(query: str = "", section: str = "") -> str:
    sections = _read()
    if not sections:
        return "记忆还是空的。值得记的事随时可以让我存一条。"

    q = (query or "").strip().lower()
    want = (section or "").strip()
    lines = []
    for name, items in sections:
        if want and want not in name:
            continue
        rows = [(d, t) for d, t in items if not q or q in t.lower() or q in name.lower()]
        if not rows:
            continue
        lines.append(f"## {name}")
        for date, text in rows:
            lines.append(f"- {date} · {text}" if date else f"- {text}")
        lines.append("")

    if not lines:
        return (f"记忆里没有匹配「{query or section}」的条目。"
                "要么换个词，要么这条还没记过。")
    return "\n".join(lines).rstrip()


def digest(budget: int = DIGEST_CHARS) -> str:
    """给 system prompt 用的摘要。超预算时保最近的，旧的先丢。"""
    sections = _read()
    if not sections:
        return ""

    flat: list[tuple[str, str, str]] = []
    for name, items in sections:
        for date, text in items:
            flat.append((name, date, text))
    if not flat:
        return ""

    used, keep = 0, []
    for name, date, text in reversed(flat):          # 从新往旧拿
        cost = len(text) + len(name) + 24
        if used + cost > budget and keep:
            break
        keep.append((name, date, text))
        used += cost
    keep.reverse()

    grouped: dict[str, list[tuple[str, str]]] = {}
    for name, date, text in keep:
        grouped.setdefault(name, []).append((date, text))

    blocks = ["以下是跨会话记忆——之前几轮攒下的事实，用来省掉重新交代背景。",
              "它可能过时：和当前实际观察冲突时，以当前看到的为准。",
              ""]
    for name, items in grouped.items():
        blocks.append(f"### {name}")
        for date, text in items:
            blocks.append(f"- {date} · {text}" if date else f"- {text}")
        blocks.append("")

    if len(keep) < len(flat):
        blocks.append(f"（还有 {len(flat) - len(keep)} 条较早的没带上，需要时用 recall 查）")
    return "\n".join(blocks).rstrip()
