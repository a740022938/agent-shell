"""把 web_search 的文本输出拆回结构化条目，给界面画卡片用。

工具那边输出的形状是固定的（`tools/builtin/web.py` 里一行一行拼出来的）：

    1. 标题
       https://地址
       摘要
       （来源：bing）
    2. 标题
       ...

模型看到的是这段文本（它只要读得懂就行），界面要的是条目。
与其让模型再吐一遍 JSON——小模型一定会吐歪——不如就地拆：
格式是我们自己定的，稳。

认不出就回空列表，调用方继续按纯文本显示，不会更糟。
"""
import re

_HEAD = re.compile(r"^(\d+)[.、]\s*(.*)$")
_SRC = re.compile(r"^[（(]来源[：:]\s*(.*?)[)）]$")


def parse(text: str) -> list:
    """→ [{'title','url','snippet','engine'}]；没有带地址的条目就回 []。"""
    hits = []
    cur = None

    for raw in (text or "").splitlines():
        line = raw.rstrip()
        if not line.strip():
            continue

        # 条目头必须顶格："1. 标题"。缩进的行是上一条的内容。
        m = _HEAD.match(line) if not line[:1].isspace() else None
        if m:
            if cur:
                hits.append(cur)
            cur = {"title": m.group(2).strip(), "url": "",
                   "snippet": "", "engine": ""}
            continue

        if cur is None:
            continue                       # 正文还没开始，跳过前言

        body = line.strip()
        low = body.lower()
        if low.startswith("http://") or low.startswith("https://"):
            if not cur["url"]:
                cur["url"] = body
            continue

        sm = _SRC.match(body)
        if sm:
            cur["engine"] = sm.group(1).strip()
            continue

        if cur["url"]:
            cur["snippet"] = (cur["snippet"] + " " + body).strip() if cur["snippet"] else body
        # 地址之前的行当标题补充，不单独留

    if cur:
        hits.append(cur)

    return [h for h in hits if h["url"]]
