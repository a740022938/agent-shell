"""旧会话：让 Agent 能翻回之前的对话。

记忆（memory.md）记的是**结论**，会话记的是**过程**——上次做到哪一步、
为什么退回重来、改了哪些文件，这些只在会话里。缺了这层，
「接着上次那个活继续」就只能靠人复述一遍。

口径：
- 塞进上下文的永远是**片段**，不是整份会话。整份倒进来，一次就把窗口吃掉，
  而且真正有用的往往就那两句。
- 搜不到就说搜不到，不拿记忆里的结论冒充会话里的原话。
"""
import time

from ... import store
from ..registry import tool

ROLE_ZH = {"user": "用户", "assistant": "我", "note": "系统提示"}
MSG_CAP = 500          # 单条消息回给模型的上限
LAST_MAX = 40          # read_session 一次最多读几条


def _when(ts: float) -> str:
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(ts or 0))


@tool(
    "find_sessions",
    "按关键词翻旧会话（以前的对话），回命中片段和会话 id。"
    "用户说「接着上次」「之前那个活」「上次是怎么弄的」时先用它——"
    "跨会话记忆里只有结论，过程和细节在会话里。"
    "多个词用空格分开，要全都在同一个会话里出现才算命中。"
    "想看完整内容再用 read_session。",
    {
        "type": "object",
        "properties": {
            "query": {"type": "string",
                      "description": "关键词，多个用空格分开，如「回归 脚本」。中文不用分词，给原文里的词就行"},
            "limit": {"type": "integer",
                      "description": "最多回几个会话，默认 6"},
        },
        "required": ["query"],
    },
    group="memory",
    mode="read",
    par=True,
)
def find_sessions(query: str = "", limit: int = 6) -> str:
    q = (query or "").strip()
    if not q:
        return "给个关键词才能翻：项目名、文件名、干过的事，随便一个词都行。"

    n = max(1, min(int(limit or 6), 12))
    rows = store.search(q, limit=n)
    if not rows:
        return (f"没找到含「{q}」的会话。"
                "试试只留一个词（词越多越难命中），或者这条其实该用 recall 翻记忆。")

    words = q.lower().split()
    partial = [m for m in rows if len(m.get("matched") or []) < len(words)]
    # 结果没被 limit 截断时，才敢说「这个词一个会话都没有」——截断时说这话是骗人
    missing = []
    if len(rows) < n:
        seen = {w for m in rows for w in (m.get("matched") or [])}
        missing = [w for w in words if w not in seen]

    lines = [f"按「{q}」翻到 {len(rows)} 个会话（最近更新在前）："]
    if partial:
        lines.append("（这几个词没有同时出现在同一个会话里，下面是分别命中的，命中词多的排前面）")
    if missing:
        # 这句是给模型踩刹车的：没有它，它会一直换词重搜，把步数烧光
        lines.append(f"注意：{'、'.join(missing)} 在所有会话里都没出现过——"
                     "会话里没记过这些，别再换词硬搜了：要么去问用户，要么去文件里找。")

    for i, m in enumerate(rows, 1):
        lines.append("")
        lines.append(f"{i}) {_when(m['updated'])} · {m['count']} 条 · id {m['id']}")
        lines.append(f"   标题：{m['title']}")
        if m.get("gist"):
            lines.append(f"   结果：{m['gist']}")
        if m in partial:
            lines.append(f"   命中词：{'、'.join(m.get('matched') or [])}")
        for h in m.get("hits") or []:
            who = ROLE_ZH.get(h["role"], h["role"] or "?")
            lines.append(f"   〔{who}〕{h['text']}")
    lines.append("")
    lines.append(f"要细节就 read_session(session_id=\"{rows[0]['id']}\")，"
                 "它会回最后几条原文。")
    return "\n".join(lines)


@tool(
    "read_session",
    "读某个旧会话的最后几条原文（用户说的 + 我的答复）。"
    "id 从 find_sessions 拿，别自己编。默认回最后 10 条。",
    {
        "type": "object",
        "properties": {
            "session_id": {"type": "string",
                           "description": "会话 id，形如 20261220-042222-52fe，从 find_sessions 结果里抄"},
            "last": {"type": "integer",
                     "description": "读最后几条，默认 10，最多 40"},
        },
        "required": ["session_id"],
    },
    group="memory",
    mode="read",
    par=True,
)
def read_session(session_id: str = "", last: int = 10) -> str:
    sid = store.safe_id(session_id)
    if not sid:
        return (f"「{session_id}」不像会话 id。id 形如 20261220-042222-52fe，"
                "先用 find_sessions 找出来再抄过来。")
    try:
        s = store.load(sid)
    except FileNotFoundError:
        return f"没有 id 为 {sid} 的会话（可能已经删了）。用 find_sessions 再找一次。"
    except Exception as e:                       # noqa: BLE001
        return f"这个会话读不出来：{type(e).__name__}: {e}"

    msgs = s.messages or []
    if not msgs:
        return f"会话 {sid} 是空的，没内容可读。"

    n = max(1, min(int(last or 10), LAST_MAX))
    tail = msgs[-n:]
    head = [f"会话「{s.title or s.make_title()}」（{_when(s.updated)}，"
            f"共 {len(msgs)} 条，id {s.id}）"]
    gist = s.gist or s.auto_gist()
    if gist:
        head.append(f"结果：{gist}")
    head.append(f"—— 最后 {len(tail)} 条 ——")

    body = []
    for i, m in enumerate(tail, 1):
        who = ROLE_ZH.get(m.get("role"), m.get("role") or "?")
        txt = " ".join((m.get("content") or "").split())
        if len(txt) > MSG_CAP:
            txt = txt[:MSG_CAP].rstrip() + "…（后面截了）"
        body.append(f"[{i}] {who}：{txt or '（空）'}")

    out = "\n".join(head) + "\n" + "\n\n".join(body)
    if len(msgs) > n:
        out += f"\n\n（这个会话还有 {len(msgs) - n} 条更早的，要更早就把 last 调大）"
    return out
