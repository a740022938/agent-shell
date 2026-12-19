"""控件树：把「看得见」升级成「看得懂」。

为什么单独做一层：OCR 认的是像素，遇到计算器这种界面——数字键清清楚楚，
OCR 一个都认不出来（真机实测，放大 1/2/4/6 倍，纯数字块 0 个）。
而 Windows 的 UI 自动化能直接读到控件本身：名字叫「七」、类型是按钮、
矩形 @52,457 77x51。不用猜，也不会猜错。

**优先级**：只要目标窗口是标准控件（Win32 / UWP / WPF / WinForms / Office），
先试 `ui_tree` 看一眼控件名，能用就优先用 `ui_click` / `ui_type`。
`click_ui` 走的是程序化点击，不用鼠标去瞄、不受遮挡影响。
**但它会把窗口抬到最前面**（实测：计算器、字符映射表都是），后台任务跑起来
会顶掉你正在看的窗口，报告里会如实写这一句，不粉饰。
控件树读不到（游戏、画布、Electron 自绘）才退回截图认字那套。

填字一律走 `ui_type`：`ValuePattern` 直接把文字写进输入框，不用点、不用敲键盘，
比自己点进去再打字稳得多，中文也不会被输入法吃掉。
"""
from __future__ import annotations

from ... import uia
from ..registry import tool


@tool(
    "ui_tree",
    "看一个窗口里有哪些控件，以及它们的名字和位置。"
    "要操作一个标准软件（计算器、设置、资源管理器、Office）时先调这个，"
    "能拿到按钮的真实名字（比如「清除」「七」「等于」），比截图认字准得多。",
    {
        "type": "object",
        "properties": {
            "window": {"type": "string", "description": "窗口标题关键词，比如「计算器」"},
            "limit": {"type": "integer", "description": "最多列多少个，默认 80"},
        },
        "required": ["window"],
    },
    group="ui",
    mode="read",
)
def ui_tree(window: str, limit: int = 80) -> str:
    if not uia.available():
        return uia.status() + "。这一招用不了，改用 screen_shot 截图 + click_text 按字点。"
    items = uia.controls(window)
    if not items:
        return (f"「{window}」里没读到控件。可能窗口没开，或者是个自绘界面"
                "（游戏/画布这类），那就得靠截图认字。")
    n = max(10, min(int(limit or 80), 400))
    lines = [f"「{window}」里 {len(items)} 个可见控件"
             + (f"，先列 {n} 个：" if len(items) > n else "：")]
    for it in items[:n]:
        clickable = "" if it["invoke"] else "（不可程序化点，只能鼠标点）"
        lines.append(f"  [{it['kind']}] {it['name']}  @{it['x']},{it['y']} "
                     f"{it['w']}x{it['h']}{clickable}")
    if len(items) > n:
        lines.append(f"  …… 还有 {len(items) - n} 个，调大 limit 看全部")
    return "\n".join(lines)


@tool(
    "ui_click",
    "点一个控件，按它的名字找。不移动鼠标、不抢前台，比按坐标点稳。"
    "名字从 ui_tree 里拿。找不到就明说，不会瞎点。",
    {
        "type": "object",
        "properties": {
            "window": {"type": "string", "description": "窗口标题关键词"},
            "name": {"type": "string", "description": "控件名字，比如「清除」「七」「保存」"},
            "exact": {"type": "boolean", "description": "是否要求名字完全一样，默认否"},
        },
        "required": ["window", "name"],
    },
    group="ui",
    mode="write",
)
def ui_click(window: str, name: str, exact: bool = False) -> str:
    if not uia.available():
        return uia.status()
    ok, say, pt = uia.click(window, name, exact=bool(exact))
    if not ok:
        # 找不到时把候选一起给出来，省一轮往返
        items = uia.controls(window)
        near = [i["name"] for i in items if name and name[:1] in i["name"]][:8]
        if near:
            return f"{say}。名字接近的有：{'、'.join(near)}"
        return say
    return say + (f"，坐标 {pt}" if pt else "")


@tool(
    "ui_read",
    "读一个窗口的控件，验证操作有没有生效。"
    "比如点完「等于」要确认显示区变成「显示为 15」，就 contains 填「显示为 15」。",
    {
        "type": "object",
        "properties": {
            "window": {"type": "string", "description": "窗口标题关键词"},
            "contains": {"type": "string",
                         "description": "要找的字；不填就把所有控件名都列出来"},
        },
        "required": ["window"],
    },
    group="ui",
    mode="read",
)
def ui_read(window: str, contains: str = "") -> str:
    if not uia.available():
        return uia.status()
    items = uia.controls(window)
    if not items:
        return f"「{window}」里没读到控件。"
    want = (contains or "").strip()
    if not want:
        return "、".join(i["name"] for i in items)
    hits = [i for i in items if want in i["name"]]
    if hits:
        return (f"找到了 {len(hits)} 个："
                + "；".join(f"[{i['kind']}] {i['name']}" for i in hits))
    return (f"没有含「{want}」的控件。现在的名字："
            + "、".join(i["name"] for i in items[:12]))

@tool(
    "ui_type",
    "往输入框里填字。直接把文字写进那个框，不用点、不用敲键盘，中文也不会被输入法吃掉。"
    "name 不填就填窗口里第一个输入框。text 给空字符串就是清空。"
    "填完会读回来核对，对不上会明说。",
    {
        "type": "object",
        "properties": {
            "window": {"type": "string", "description": "窗口标题关键词"},
            "text": {"type": "string", "description": "要填的内容；给空字符串就是清空"},
            "name": {"type": "string",
                     "description": "哪个输入框（控件名或旁边标签的名字，比如「打开(O):」）；不填用第一个"},
            "replace": {"type": "boolean",
                        "description": "是否覆盖原有内容，默认是；给 false 就在光标处追加"},
        },
        "required": ["window", "text"],
    },
    group="ui",
    mode="write",
)
def ui_type(window: str, text: str, name: str = "", replace: bool = True) -> str:
    if not uia.available():
        return uia.status()
    ok, say, pt = uia.set_value(window, name, text, replace=bool(replace))
    if ok:
        return say
    # 没成的时候，把窗口里能填字的地方列出来，省一轮 ui_tree
    items = uia.scan(window)
    boxes = [i for i in items if i["kind"] in ("输入框", "数值框", "文档")]
    if boxes:
        return (say + "。这个窗口里能填字的有："
                + "；".join(f"[{i['kind']}] {i['name'] or '(没有名字)'} "
                            f"@{i['x']},{i['y']} {i['w']}x{i['h']}" for i in boxes[:8]))
    return say + "。这个窗口里一个能填字的控件都没有。"


@tool(
    "ui_value",
    "读输入框里现在写着什么。填完字核对、或者想看界面上某个框里目前的内容时用。",
    {
        "type": "object",
        "properties": {
            "window": {"type": "string", "description": "窗口标题关键词"},
            "name": {"type": "string", "description": "哪个输入框；不填读第一个"},
        },
        "required": ["window"],
    },
    group="ui",
    mode="read",
)
def ui_value(window: str, name: str = "") -> str:
    if not uia.available():
        return uia.status()
    ok, got = uia.read_value(window, name)
    if not ok:
        return got
    return "里面现在写着：" + (repr(got) if got else "（空）")
