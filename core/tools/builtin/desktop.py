"""桌面操作工具：看屏幕、动鼠标、敲键盘、找窗口。

这是「认界面」那一层——前两层是认路（找文件）和认格式（读文件）。
有了这三个，模型才能操作那些没有接口的程序：记事本、资源管理器、微信、游戏启动器。

**给模型的用法（也写进描述了，因为它不看文档）**：
    先 list_windows 看有什么窗口 → focus_window 激活 → screen_shot 看画面
    → 按图上的坐标 click / type_text → 再 screen_shot 确认结果。
一次只走一步，每步都回头看一眼。
"""
from __future__ import annotations

import io
import time

from ... import attach, desktop, flows
from .. import registry
from ..registry import tool

# 最近一次截图的原点（虚拟桌面上的坐标）。多屏时图上坐标要加这个偏移才能落到真屏幕。
# 单屏时它就是 (0,0)，所以模型报图上的坐标永远是对的。
_origin = {"x": 0, "y": 0}


def _abs(x, y) -> tuple[int, int]:
    return int(_origin["x"]) + int(x), int(_origin["y"]) + int(y)


def flow_note(do: str, **kw) -> None:
    """记一步动作，供「干完顺手存成流程」用。记账本身出事绝不影响正事。"""
    try:
        flows.note(do=do, **kw)
    except Exception:                             # noqa: BLE001
        pass


@tool(
    "list_windows",
    "列出当前屏幕上开着的窗口（标题、程序名、位置大小、哪个在前台）。"
    "要操作某个程序，先调它拿到窗口，再 focus_window 激活。最小化的窗口不在列表里。",
    {
        "type": "object",
        "properties": {
            "limit": {"type": "integer", "description": "最多列几个，默认 40"},
        },
    },
    group="desktop",
    mode="read",
)
def list_windows(limit: int = 40) -> str:
    try:
        items = desktop.windows(limit=max(1, min(int(limit or 40), 200)))
    except Exception as e:                        # noqa: BLE001
        return f"列窗口失败：{type(e).__name__}: {e}"
    if not items:
        return "现在桌面上没有可见的窗口（可能都最小化了）。"
    lines = [f"[共 {len(items)} 个窗口]"]
    for d in items:
        x, y, w, h = d["rect"]
        tag = " ← 前台" if d["front"] else ""
        lines.append(f"- {d['title']}  ({d['proc']})  {w}×{h} @({x},{y})  hwnd={d['hwnd']}{tag}")
    return "\n".join(lines)


@tool(
    "focus_window",
    "把某个窗口切到前台（标题写一部分就行，比如「记事本」「Chrome」）。"
    "点按钮、打字之前一般要先激活它，否则输入会落到别的窗口上。",
    {
        "type": "object",
        "properties": {
            "title": {"type": "string", "description": "窗口标题里的关键词，或窗口 hwnd 数字"},
        },
        "required": ["title"],
    },
    group="desktop",
    mode="write",
)
def focus_window(title: str) -> str:
    d = desktop.find_window(title)
    if not d:
        now = desktop.windows(limit=15)
        names = "、".join(w["title"][:20] for w in now) or "（没有）"
        return f"没找到标题含「{title}」的窗口。现在开着的是：{names}"
    ok = desktop.focus(d["hwnd"])
    if not ok:
        return (f"找到了「{d['title']}」，但系统不让抢前台（可能被别的程序锁住了）。"
                "可以让你手动点一下这个窗口，或者我改用点击任务栏的方式试试。")
    flow_note("focus", window=d["title"])
    return f"已经切到前台：「{d['title']}」({d['proc']})"


@tool(
    "screen_shot",
    "截屏给模型看。默认截整个屏幕；给 window 就只截那个窗口（会先把它激活）。"
    "图上带尺寸，**图上任意一点的坐标就是你要传给 click 的坐标**，工具会自己换算到屏幕。"
    "每做完一步操作都该再截一张，确认结果对不对。",
    {
        "type": "object",
        "properties": {
            "window": {
                "type": "string",
                "description": "只截这个窗口（标题关键词或 hwnd）。不填就截整个屏幕。",
            },
        },
    },
    group="desktop",
    mode="read",
)
def screen_shot(window: str = "") -> str:
    vx, vy, vw, vh = desktop.virtual_screen()
    rect = None
    label = ""
    if (window or "").strip():
        d = desktop.find_window(window)
        if not d:
            return f"没找到标题含「{window}」的窗口，先用 list_windows 看看有什么。"
        if not desktop.focus(d["hwnd"]):
            return (f"找到「{d['title']}」但激活不了（前台被锁）。"
                    "要么你先手动点一下它，要么不给 window 我截全屏看看。")
        time.sleep(0.25)                       # 等它画完，不然截到半截
        x, y, w, h = desktop._rect(d["hwnd"])
        # 窗口可能有一半在屏幕外，裁到虚拟桌面里，否则截出来是黑的
        x1, y1 = max(x, vx), max(y, vy)
        x2, y2 = min(x + w, vx + vw), min(y + h, vy + vh)
        if x2 - x1 < 40 or y2 - y1 < 30:
            return f"「{d['title']}」现在基本在屏幕外（{w}×{h} @({x},{y})），截不到。"
        rect = (x1, y1, x2 - x1, y2 - y1)
        label = f"窗口「{d['title']}」"

    try:
        im, ox, oy = desktop.grab(rect)
    except Exception as e:                        # noqa: BLE001
        return f"截图失败：{type(e).__name__}: {e}"

    _origin["x"], _origin["y"] = ox, oy
    buf = io.BytesIO()
    im.save(buf, "PNG")
    try:
        aid = attach.save_bytes(buf.getvalue(), ".png")
    except Exception as e:                        # noqa: BLE001
        return f"截图存附件失败：{type(e).__name__}: {e}"

    w, h = im.size
    head = (f"[{label or '全屏'}截图 {w}×{h}] "
            f"图上的坐标直接用：点图上 (100,200)，就传 x=100 y=200。")
    if ox or oy:
        head += f"（这块区域在屏幕上的原点是 ({ox},{oy})，换算我来做）"
    return head + f"\n[[attach:att://{aid}]]"


@tool(
    "read_clipboard",
    "读剪贴板里的文字。要拿某个程序里选中的内容，先让它 ctrl+a / ctrl+c，再调这个——"
    "比截图认字准得多，字是原样的。",
    {"type": "object", "properties": {}},
    group="desktop",
    mode="read",
)
def read_clipboard() -> str:
    try:
        text = desktop.clipboard_get()
    except Exception as e:                        # noqa: BLE001
        return f"读剪贴板失败：{type(e).__name__}: {e}"
    if not text:
        return "剪贴板里现在没有文字（可能是空的，或者装的是图片/文件）。"
    if len(text) > 20000:
        return f"[剪贴板 {len(text)} 字，下面是前 20000 字]\n{text[:20000]}"
    return f"[剪贴板 {len(text)} 字]\n{text}"


@tool(
    "write_clipboard",
    "把文字放进剪贴板（会覆盖原来的内容），之后在目标窗口按 ctrl+v 就粘进去了。"
    "要输入长文本、或者怕逐字打字被输入法干扰时，用这条比 key_input 稳。",
    {
        "type": "object",
        "properties": {"text": {"type": "string", "description": "要放进剪贴板的文字"}},
        "required": ["text"],
    },
    group="desktop",
    mode="write",
)
def write_clipboard(text: str) -> str:
    try:
        ok = desktop.clipboard_set(text)
    except Exception as e:                        # noqa: BLE001
        return f"写剪贴板失败：{type(e).__name__}: {e}"
    if not ok:
        return "写不进去——剪贴板被别的程序占着，过一会儿再试。"
    flow_note("clip_write", text=text)
    return f"已放进剪贴板（{len(text or '')} 字）。到目标窗口按 ctrl+v 就能粘贴。"


@tool(
    "mouse_act",
    "动鼠标。action：click 单击 / double 双击 / right 右键 / middle 中键 / "
    "move 移动 / drag 拖拽（要给 x2,y2）/ scroll 滚轮（给 n，正数向上负数向下）。"
    "坐标用 screen_shot 那张图上的坐标，不要自己算屏幕位置。",
    {
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "enum": ["click", "double", "right", "middle", "move", "drag", "scroll"],
                "description": "要做哪个动作",
            },
            "x": {"type": "integer", "description": "横坐标（图上的）"},
            "y": {"type": "integer", "description": "纵坐标（图上的）"},
            "x2": {"type": "integer", "description": "drag 的终点横坐标"},
            "y2": {"type": "integer", "description": "drag 的终点纵坐标"},
            "n": {"type": "integer", "description": "scroll 滚多少格，正数向上"},
        },
        "required": ["action", "x", "y"],
    },
    group="desktop",
    mode="exec",
)
def mouse_act(action: str, x: int, y: int, x2: int = 0, y2: int = 0,
              n: int = 0) -> str:
    a = (action or "").strip().lower()
    ax, ay = _abs(x, y)
    vx, vy, vw, vh = desktop.virtual_screen()
    if not (vx <= ax < vx + vw and vy <= ay < vy + vh):
        return (f"坐标 ({x},{y}) 换算到屏幕是 ({ax},{ay})，跑出屏幕范围了"
                f"（屏幕是 {vw}×{vh} @({vx},{vy})）。重新截图看看要点的东西在哪儿。")
    try:
        if a == "move":
            ok = desktop.move(ax, ay)
        elif a in ("click", "double", "right", "middle"):
            times = 2 if a == "double" else 1
            btn = {"right": "right", "middle": "middle"}.get(a, "left")
            ok = desktop.click(ax, ay, button=btn, times=times)
        elif a == "drag":
            bx, by = _abs(x2, y2)
            ok = desktop.drag(ax, ay, bx, by)
        elif a == "scroll":
            ok = desktop.scroll(ax, ay, int(n or 0) or -1)
        else:
            return f"不认识的动作「{action}」，可用：click / double / right / middle / move / drag / scroll"
    except Exception as e:                        # noqa: BLE001
        return f"操作失败：{type(e).__name__}: {e}"
    if not ok:
        return (f"系统没接受这次{action}（坐标 {ax},{ay}）。"
                "如果目标窗口是「以管理员身份运行」的，普通权限注入不进去，得让程序本身也提权。")

    if a == "drag":
        flow_note(a, x=ax, y=ay, x2=bx, y2=by)
    elif a == "scroll":
        flow_note(a, x=ax, y=ay, n=int(n or 0) or -1)
    else:
        flow_note(a, x=ax, y=ay)
    back = {"click": "点了", "double": "双击了", "right": "右键了", "middle": "中键点了",
            "move": "移到了", "drag": "拖到了", "scroll": f"滚动 {n} 格在"}.get(a, a)
    hint = "" if a in ("move", "scroll") else "。下一步可以用 screen_shot 看看反应对不对"
    return f"已{back} ({ax},{ay}){hint}"


@tool(
    "key_input",
    "敲键盘。action=type 输入一段文字（中文也行，不经过输入法）；"
    "action=key 按组合键（如 ctrl+s、alt+tab、enter、ctrl+shift+esc）。"
    "先把目标窗口用 focus_window 切到前台，否则字会落到别的窗口里。",
    {
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": ["type", "key"], "description": "type 打字 / key 按键"},
            "text": {"type": "string", "description": "action=type 时要输入的文字"},
            "keys": {"type": "string", "description": "action=key 时的按键组合，如 ctrl+s"},
        },
        "required": ["action"],
    },
    group="desktop",
    mode="exec",
)
def key_input(action: str, text: str = "", keys: str = "") -> str:
    a = (action or "").strip().lower()
    try:
        if a == "type":
            if not text:
                return "action=type 但没给 text。"
            sent, total = desktop.type_text(text)
            if sent == 0:
                return ("一个字都没打进去——可能是没有前台窗口可接收，"
                        "或者当前窗口是管理员的。先 focus_window 再试。")
            if sent < total:
                return f"打了 {sent}/{total} 个事件，可能丢键了，截个图确认一下内容对不对。"
            flow_note("type", text=text)
            return f"已输入 {len(text)} 个字符。可以 screen_shot 确认一下。"
        if a == "key":
            ok, detail = desktop.press(keys)
            if not ok:
                return f"按键没成：{detail}"
            flow_note("key", keys=keys)
            return f"已按 {keys}"
        return f"不认识的 action「{action}」，用 type 或 key。"
    except Exception as e:                        # noqa: BLE001
        return f"键盘操作失败：{type(e).__name__}: {e}"
