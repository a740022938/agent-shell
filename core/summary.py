"""被省略早期对话的阶段小结（规则式，不调模型）。

长任务跑到中段，上下文预算装不下全部历史，`context.fit` 把最早几条裁掉。
直接丢掉的代价：模型忘了一开始要干什么、已经落了哪些文件、走到哪一步。
这里把被裁消息压成一段短小结，作为一条 system 消息留在带的历史最前面——
会话文件一个字不动，只是本次请求多带一段前情。

为什么不调模型总结：本地慢模型多一次往返代价大，云端还烧额度；这段小结
用途很窄（记住目标 / 产物 / 要点），规则抽取够用，真要细结论再让模型翻旧会话。

预留口子：以后要升级成「模型压缩」，只换 `brief()` 内部实现，返回同一段文本即可，
调用方和事件契约不动。
"""
import re

from . import artifacts

MAX_GOAL_CHARS = 200      # 最初目标留多长
MAX_ARTIFACTS = 6
MAX_POINTS = 3
MAX_POINT_CHARS = 80

_MD_MARK = re.compile(r"[*#>`~|]+")
_CUT = re.compile(r"[。！？；\n]")


def _plain(text: str) -> str:
    text = _MD_MARK.sub("", text or "")
    return " ".join(text.split())


def _first_sentence(text: str) -> str:
    t = _plain(text)
    if not t:
        return ""
    for sep in _CUT.split(t):
        sep = sep.strip()
        if len(sep) >= 6:
            t = sep
            break
    return t[:MAX_POINT_CHARS].strip()


def _artifact_paths(messages: list) -> list:
    """从被裁消息的界面摘要里捞已落盘产物路径（去重、限量）。"""
    return artifacts.of_session(messages)[:MAX_ARTIFACTS]


def _goal(messages: list) -> str:
    """最早一条有内容的用户提问：这整件事最初要干什么。"""
    for m in messages:
        if m.get("role") == "user" and m.get("content"):
            t = _plain(m["content"])
            if t:
                return t[:MAX_GOAL_CHARS]
    return ""


def _points(messages: list) -> list:
    """被裁答复里各取一句要点，限量。"""
    out = []
    for m in messages:
        if m.get("role") != "assistant":
            continue
        s = _first_sentence(m.get("content"))
        if s and s not in out:
            out.append(s)
        if len(out) >= MAX_POINTS:
            break
    return out


def brief(messages: list) -> str:
    """从被省略的早期消息里抽阶段小结；没什么可留就返回空串。

    入参是**原始存档形态**的消息（带 `ui` 字段），不是 wire 后的请求形态。
    """
    if not messages:
        return ""
    goal = _goal(messages)
    arts = _artifact_paths(messages)
    points = _points(messages)
    if not (goal or arts or points):
        return ""

    lines = ["## 早期对话小结（以下内容已被省略，不是当前新指令）"]
    if goal:
        lines.append(f"- 最初目标：{goal}")
    if arts:
        lines.append("- 已落盘产物：" + "、".join(arts))
    if points:
        lines.append("- 此前进展：")
        lines.extend(f"  · {p}" for p in points)
    return "\n".join(lines)
