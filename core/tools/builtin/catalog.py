"""工具目录：让模型一问就知道自己手上有什么工具。

**为什么要这个**：让它自己 `grep` 源码拼一份目录，实测花了 14 次 `run_shell`，
交出来的数字还是四处打架（标题 62、browser「14 个」、底下列了 15 条、真实 16 个），
还整个漏掉 `downloads`。更要命的是源码里根本没有 MCP 运行时注入的那批——它得
另去翻 `mcp/browser_server.py` 才凑得上。问内核头上就是准的，而且是当下的准：
用户在设置页关掉两个，这里立刻反映出来，不会像落成 txt 那样当场开始过期。

**中文名从哪来**：借 `core/toolnames.py` 那张界面表。这样做是故意的——模型说出口
的中文名和你在设置页看到的一致，两边对得上账。
"""
from ... import toolnames
from .. import registry
from ..registry import tool

BRIEF = 26          # 每行描述的字数上限：全量列出来也不能把上下文吃穿


def _brief(text: str, zh: str = "", limit: int = BRIEF) -> str:
    """一句话描述。擦掉 markdown 记号——工具卡片是纯文本，星号会原样露出来。

    两种情况不占地方：描述为空；描述跟中文名一个意思（`key_input` 的中文名是
    「敲键盘」，描述也是「敲键盘」，并列写两遍纯属浪费上下文）。
    """
    s = (text or "").replace("**", "").replace("`", "")
    s = " ".join(s.split())
    if not s:
        return ""
    if zh and s.startswith(zh.replace(" ", "")):
        return ""
    first = s.split("。")[0]
    if len(first) <= limit:          # 第一句装得下就给整句，半句读着难受
        return first
    cut = s[:limit]
    # 别切在字中间：退到最近的标点处，退得太狠就算了
    for mark in ("，", "；", "、", "（", " "):
        i = cut.rfind(mark)
        if i >= limit * 0.6:
            cut = cut[:i]
            break
    return cut + "…"


def _gname(g: str) -> str:
    """给模型看的组标题：本地组只要中文（英文名同一行已经写过了），
    MCP 组带上服务商——那是它跟别的组真正的区别。"""
    if g.startswith("mcp:"):
        return toolnames.group(g)
    return toolnames.GROUPS.get(g, g)


def _state(t) -> tuple:
    """(能拿到吗, 拿不到的原因)。

    照抄设置页那个判断：`blocked_reason()` 第一条就把「你关的」算成理由，
    不加区分地收下来，会把「自己关的」说成「没权限」——这是两件事。
    注意这里返回的第一个值是「真的能用」，不是「没被禁用」：权限挡住的
    也是拿不到，只是原因不同。
    """
    if t.name in registry.DISABLED:
        return False, ""
    why = t.blocked_reason() or ""
    return (not why), why


@tool(
    "list_tools",
    "列出你手上所有工具：中文名、干什么、开着还是关着、属于哪一组。"
    "想确认「有没有某个工具」「一共多少个」时先问它，别去翻源码——"
    "源码里没有 MCP 运行时注入的那批，数出来是错的。",
    {
        "type": "object",
        "properties": {
            "group": {
                "type": "string",
                "description": "只看某一组，比如 fs / shell / mcp:browser；不填就是全部",
            },
            "keyword": {
                "type": "string",
                "description": "按中英文名字筛，比如「截屏」「grep」。只认名字，不翻描述",
            },
        },
    },
    group="meta",
)
def list_tools(group: str = "", keyword: str = "") -> str:
    kw = (keyword or "").strip().lower()
    picked = []
    for name, t in registry.REGISTRY.items():
        if group and t.group != group:
            continue
        if kw:
            # 只认名字，不翻描述。翻描述看着聪明，实际会误导：`read_clipboard`
            # 的描述里提过「截图」，搜「截图」就把它顶出来，模型还以为它是截图工具。
            zh = toolnames.zh(name, t.description)
            hay = f"{name.lower()} {zh.lower()}"
            if kw not in hay:
                continue
        picked.append(name)

    if not picked:
        return (f"没有符合条件的工具（group={group!r} keyword={keyword!r}）。"
                f"不带参数再问一次就是全部。")

    # 按组归拢，MCP 的排后面——本地工具是主力，外部的是加菜
    order: dict = {}
    for name in picked:
        order.setdefault(registry.REGISTRY[name].group, []).append(name)

    # 三档分开数：「能用」「你关的」「权限挡的」。混成一个「关」会误导——
    # 只读档下二十多个写类工具全显示成「关」，用户会以为是自己关的。
    def tally(names):
        ok = sum(1 for n in names if _state(registry.REGISTRY[n]) == (True, ""))
        shut = sum(1 for n in names
                   if not _state(registry.REGISTRY[n])[0]
                   and not _state(registry.REGISTRY[n])[1])
        return ok, shut, len(names) - ok - shut

    ok_n, shut_n, held_n = tally(picked)
    head = f"共 {len(picked)} 个工具 · 能用 {ok_n}"
    if shut_n:
        head += f" · 关 {shut_n}"
    if held_n:
        head += f" · 挡住 {held_n}"
    if group or kw:
        head += "（筛选后）"
    body = [head]

    # 分组概览：内核按真实注册表把每组数量列全，模型汇报时照这一行分组，
    # 别自己把尾部小组并进「其余」，否则 disk / demo 这类小组容易被漏掉。
    grouped = sorted(order, key=lambda x: (x.startswith("mcp:"), x))
    brief = "、".join(f"{_gname(g)} {len(order[g])}" for g in grouped)
    body.append(f"分组：{brief}")

    blocked = 0
    for g in grouped:
        items = sorted(order[g])
        g_ok = sum(1 for n in items if _state(registry.REGISTRY[n]) == (True, ""))
        body.append("")
        body.append(f"【{_gname(g)}】{len(items)} 个 · 能用 {g_ok}")
        for name in items:
            t = registry.REGISTRY[name]
            ok, why = _state(t)
            zh = toolnames.zh(name, t.description)
            head = f"{name}（{zh}）" if zh else name
            desc = _brief(t.description, zh)
            row = f"  {head}  {desc}" if desc else f"  {head}"
            if not ok:
                if why:
                    blocked += 1
                    row += "  [用不了]"
                else:
                    row += "  [关]"
            body.append(row)

    if blocked:
        body.append("")
        body.append(f"注：[关] 是你在设置里关掉的，[用不了] 是权限不够或危险工具没放行——"
                    f"这一类模型调了也会被拦。")
    return "\n".join(body)
