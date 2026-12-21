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

from ... import attach, desktop, flows, uia
from .. import registry
from ..registry import tool

# 最近一次截图的原点（虚拟桌面上的坐标）和放大倍数。
# 多屏时图上坐标要加这个偏移才能落到真屏幕；用 region 截小块时会放大 2 倍，
# 图上坐标是放大的，除回去才对得上。两件事都在这儿，模型只管报图上的坐标。
_origin = {"x": 0, "y": 0, "k": 1}


def _abs(x, y) -> tuple[int, int]:
    k = float(_origin.get("k") or 1)
    return (int(_origin["x"] + round(float(x) / k)),
            int(_origin["y"] + round(float(y) / k)))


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
    "字太多太小看不清时给 region 只截一块（会自动放大两倍）；"
    "想知道「哪行字在哪儿」就设 ocr=true，会在图后面附一份「文字 @(坐标)」清单。"
    "每做完一步操作都该再截一张，确认结果对不对。",
    {
        "type": "object",
        "properties": {
            "window": {
                "type": "string",
                "description": "只截这个窗口（标题关键词或 hwnd）。不填就截整个屏幕。",
            },
            "region": {
                "type": "string",
                "description": "只截一块，格式「x,y,w,h」（屏幕坐标）。字小看不清就用它，"
                               "截出来会放大两倍。和 window 同时给时以 region 为准。",
            },
            "ocr": {
                "type": "boolean",
                "description": "true 时顺带把图上的字认出来，附成「文字 @(x,y)」清单——"
                               "坐标和图上的坐标同一套，可以直接喂 click。慢 0.3~0.6 秒。",
            },
        },
    },
    group="desktop",
    mode="read",
)
def screen_shot(window: str = "", region: str = "", ocr: bool = False) -> str:
    vx, vy, vw, vh = desktop.virtual_screen()
    rect = None
    label = ""
    if (region or "").strip():
        try:
            rect, note = _parse_region(region, (vx, vy, vw, vh))
        except ValueError as e:
            return str(e)
        label = f"区域 {note} "
    elif (window or "").strip():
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
    _origin["k"] = 1
    zoom = ""
    if (region or "").strip():
        # 小字放大两倍：整屏截图里 10 像素的字，模型和 OCR 都吃力
        from PIL import Image as _Image
        w0, h0 = im.size
        if w0 * 2 <= 6000 and h0 * 2 <= 6000:
            im = im.resize((w0 * 2, h0 * 2), _Image.LANCZOS)
            _origin["k"] = 2
            zoom = "已放大 2 倍，上面报的是图上的坐标，除回去我来做"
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
    if zoom:
        head += f"（{zoom}）"
    out = head + f"\n[[attach:att://{aid}]]"
    if ocr:
        out += _ocr_lines_for(im, int(_origin["k"]))
    return out


def _parse_region(spec: str, vscreen):
    """「x,y,w,h」→ ((x,y,w,h), 一句说明)。写错就抛 ValueError 带人话。"""
    raw = str(spec or "").replace("，", ",").replace(" ", ",")
    nums = []
    for piece in raw.split(","):
        piece = piece.strip()
        if not piece:
            continue
        try:
            nums.append(int(float(piece)))
        except ValueError:
            raise ValueError(f"区域要写成「x,y,w,h」四个数字，比如「100,200,800,600」。"
                             f"收到的是「{spec}」")
    if len(nums) != 4:
        raise ValueError(f"区域要四个数字（x,y,宽,高），收到 {len(nums)} 个：「{spec}」")
    x, y, w, h = nums
    if w <= 8 or h <= 8:
        raise ValueError(f"区域太小了（{w}×{h}），至少 8×8 才截得到东西")
    vx, vy, vw, vh = vscreen
    x1, y1 = max(x, vx), max(y, vy)
    x2, y2 = min(x + w, vx + vw), min(y + h, vy + vh)
    if x2 - x1 < 8 or y2 - y1 < 8:
        raise ValueError(f"区域 ({x},{y},{w},{h}) 完全在屏幕外（屏幕 {vw}×{vh} @({vx},{vy})）")
    return (x1, y1, x2 - x1, y2 - y1), f"({x1},{y1}) {x2 - x1}×{y2 - y1}"


def _ocr_lines_for(im, scale: int) -> str:
    """图上的字 → 「文字 @(x,y)」清单。

    **坐标不除缩放**：这里给的就是图上坐标，和模型点图报的坐标同一套；
    缩放和原点都由 mouse_act 的 _abs 统一换算。这里再除一遍就是除两次，点会偏到左上角。
    """
    from ... import see
    try:
        boxes = see.from_image(im)
    except Exception as e:                        # noqa: BLE001
        return f"\n（认字失败：{type(e).__name__}: {e}）"
    if not boxes:
        return "\n（这张图里没认出字——纯画面。可以调小 region 再试，或者直接看图）"
    txt = see.as_text(boxes)
    if not txt:
        return "\n（这张图里没认出字——纯画面）"
    return f"\n图上的字（坐标可直接给 mouse_act）：\n{txt}"


@tool(
    "click_text",
    "按画面上的一段字直接点，不用坐标——窗口改版、分辨率变了、字挪了位置都还能点到。"
    "控件树读不到的界面（游戏、画布、Electron 自绘、网页里的按钮）就靠它。"
    "默认**不激活窗口、不打扰你**；点之前会先确认那个位置没被别的窗口压住。"
    "**点完会自动回一张新图**（红圈标出刚落点的位置），所以不用再补 screen_shot。"
    "找不到会告诉你画面上现在有哪些字，照着改口再试。",
    {
        "type": "object",
        "properties": {
            "text": {"type": "string", "description": "要点的字。可以是整行的一部分，比如行是「保存(S)」，给「保存」就行"},
            "window": {"type": "string", "description": "在哪个窗口里找（标题关键词）。不填就在整个屏幕上找"},
            "index": {"type": "integer", "description": "找到好几处时点第几个（从 0 数）。默认 0"},
            "button": {
                "type": "string",
                "enum": ["left", "right", "double"],
                "description": "left 单击（默认）/ right 右键 / double 双击",
            },
            "exact": {"type": "boolean", "description": "true 时要求整行字完全一样，不做「包含」匹配"},
            "dry_run": {"type": "boolean", "description": "true 时只找不点，先看看找得准不准"},
            "wait": {"type": "number", "description": "点完等多少秒再截图，默认 0.8；界面慢就给 2~3"},
        },
        "required": ["text"],
    },
    group="desktop",
    mode="write",
)
def click_text(text: str, window: str = "", index: int = 0, button: str = "left",
               exact: bool = False, dry_run: bool = False, wait: float = 0.8) -> str:
    from ... import see
    want = str(text or "").strip()
    if not want:
        return "要给 text——画面上那段字是什么。"
    got = see.locate(want, window=window, exact=exact)
    if got["error"]:
        return got["error"]
    hits = got["hits"]
    if not hits:
        head = f"画面里没找到「{want}」。"
        listing = got.get("text") or ""      # 第一次 locate 已经认过字，别为报错再截一次
        if listing:
            lines = listing.splitlines()
            return (head + "现在画面上有这些字（挑一个准确的给我）：\n"
                    + "\n".join(lines[:15]) + ("\n…" if len(lines) > 15 else ""))
        return (head + "而且这张图里一个字都没认出来——可能是纯图形界面，"
                "或者字太小。用 screen_shot 的 region 截小一点、放大再看。")

    idx = int(index or 0)
    if idx < 0 or idx >= len(hits):
        return (f"「{want}」找到 {len(hits)} 处，index 只能是 0~{len(hits) - 1}。"
                "它们分别在：" + "、".join(f"({h['cx']},{h['cy']})" for h in hits[:6]))
    hit = hits[idx]
    ax, ay = hit["cx"], hit["cy"]
    where = f"「{got['title']}」里" if got["title"] else "屏幕上"

    # 遮挡检查：按窗口矩形截的图，被挡住的地方截到的是挡它的那个窗口。
    # 所以「字在图里」不等于「点下去能点到它」——这一条不查，就会点在别的程序上。
    if (window or "").strip():
        d = desktop.find_window(window)
        if d:
            at = desktop.window_at(ax, ay)
            if at and at != d["hwnd"]:
                who = desktop.title_of(at) or f"hwnd {at}"
                return (f"「{want}」在 {where} ({ax},{ay})，但那个位置现在被「{who}」挡住了，"
                        "点下去会点到它上面。先 focus_window 把目标切到前台，或者把它挪开再试。")

    if dry_run:
        return (f"找到了：{where} ({ax},{ay})，文字「{hit['text']}」"
                f"（共 {len(hits)} 处，这是第 {idx + 1} 处）。dry_run 没点。")

    try:
        before = _front_title()                   # 动手前记一下前台，回执里好说"前台变了没"
        if button == "double":
            ok = desktop.click(ax, ay, times=2)
        elif button == "right":
            ok = desktop.click(ax, ay, button="right")
        else:
            ok = desktop.click(ax, ay)
    except Exception as e:                        # noqa: BLE001
        return f"点击失败：{type(e).__name__}: {e}"
    if not ok:
        return (f"系统没接受这次点击（{ax},{ay}）。目标要是「以管理员身份运行」的，"
                "普通权限注入不进去。")
    if (window or "").strip():
        # 记成流程步骤（和 flows 的 click_text 动作同名），干完顺手存流程就能直接回放
        flow_note("click_text", window=window, text=want)
    more = f"（共 {len(hits)} 处，点的第 {idx + 1} 处）" if len(hits) > 1 else ""
    # 点完就回图：按字点也一样要「一眼看见点成什么样」，不然模型还得补一张 screen_shot
    time.sleep(max(0.0, min(15.0, float(wait if wait is not None else 0.8))))
    back = _step_back(f"点了「{hit['text'][:10]}」", ax, ay, window, before)
    return back + (f"\n{more}" if more else "")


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


# ---------------------------------------------------------------- 动手即回图

_STEP_ACTS = ("click", "double", "right", "move", "drag", "scroll",
              "type", "key", "wait", "shot")


_BADGE_FONT = {"f": None}


def _font():
    """铭牌要写中文，PIL 自带的点阵字体画中文是方块，得挂系统字体。"""
    if _BADGE_FONT["f"] is None:
        _BADGE_FONT["f"] = False
        try:
            from PIL import ImageFont
            for name in ("msyh.ttc", "msyhl.ttc", "simhei.ttf", "simsun.ttc", "seguisym.ttf"):
                try:
                    _BADGE_FONT["f"] = ImageFont.truetype(f"C:/Windows/Fonts/{name}", 16)
                    break
                except Exception:                 # noqa: BLE001
                    continue
        except Exception:                         # noqa: BLE001
            pass
    return _BADGE_FONT["f"] or None


def _mark(im, ax, ay, ox, oy, badge: str):
    """在截图上标出「刚刚动了哪儿」，左上角写一行说明。

    为什么要画：Windows 的截图**不含鼠标指针**，模型拿到新图根本看不出自己点在哪、
    有没有点偏。红圈 + 十字是它唯一的参照；左上角那行字是第二重保险（图缩过、圈被裁掉时还认得出）。
    """
    try:
        from PIL import ImageDraw
        im = im.convert("RGB")
        d = ImageDraw.Draw(im)
        gx, gy = int(ax - ox), int(ay - oy)
        r = 18
        d.ellipse([gx - r, gy - r, gx + r, gy + r], outline=(255, 40, 40), width=3)
        d.line([gx - r - 10, gy, gx + r + 10, gy], fill=(255, 40, 40), width=2)
        d.line([gx, gy - r - 10, gx, gy + r + 10], fill=(255, 40, 40), width=2)
        font = _font()
        try:
            tw = d.textlength(badge, font=font) if font else d.textlength(badge)
            w = int(tw) + 12
        except Exception:                         # noqa: BLE001
            w = (16 * len(badge) if font else 7 * len(badge)) + 10
        d.rectangle([0, 0, w, 22], fill=(0, 0, 0))
        d.text((5, 2), badge, fill=(255, 255, 255), font=font)
        return im
    except Exception:                             # noqa: BLE001  画不上也得把图给出去
        return im


def _front_title() -> str:
    try:
        for w in desktop.windows(limit=80):
            if w.get("front"):
                return w.get("title") or ""
    except Exception:                             # noqa: BLE001
        pass
    return ""


def _focus_text(hint: str = "") -> str:
    """读「当前焦点控件」里的字——最直接的那种读法。

    为什么不用 UIA：经典 EDIT 控件（记事本、另存为对话框、老程序）UIA 的
    ValuePattern 常常读回空串，看着像「没填进去」，反而误导模型。
    用 GetGUIThreadInfo 拿到焦点窗口，再 WM_GETTEXT 直接问它，这一手在
    真机上才靠得住。读不出来就回空串，不硬编。
    """
    try:
        import ctypes
        from ctypes import wintypes

        class GUITHREADINFO(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.DWORD), ("flags", wintypes.DWORD),
                        ("hwndActive", wintypes.HWND), ("hwndFocus", wintypes.HWND),
                        ("hwndCapture", wintypes.HWND), ("hwndMenuOwner", wintypes.HWND),
                        ("hwndMoveSize", wintypes.HWND), ("hwndCaret", wintypes.HWND),
                        ("rcCaret", desktop.RECT)]

        u = ctypes.windll.user32
        u.GetWindowThreadProcessId.restype = wintypes.DWORD
        # 认哪个窗口：先按给的名字找，找不到再用前台窗口。
        # 不能只看前台——模型刚 focus 完、界面还没真正换过来时，前台可能还是终端。
        target = 0
        if (hint or "").strip():
            d = desktop.find_window(hint)
            if d:
                target = int(d["hwnd"])
        if not target:
            target = int(u.GetForegroundWindow() or 0)
        if not target:
            return ""
        tid = u.GetWindowThreadProcessId(target, None)
        gti = GUITHREADINFO()
        gti.cbSize = ctypes.sizeof(gti)
        if not u.GetGUIThreadInfo(tid, ctypes.byref(gti)):
            return ""
        h = int(gti.hwndFocus or 0)
        if not h:
            return ""
        u.SendMessageW.restype = ctypes.c_ssize_t
        n = int(u.SendMessageW(h, 0x000E, 0, 0))            # WM_GETTEXTLENGTH
        if n <= 0:
            return ""
        buf = ctypes.create_unicode_buffer(n + 8)
        u.SendMessageW(h, 0x000D, len(buf), ctypes.byref(buf))   # WM_GETTEXT
        return buf.value or ""
    except Exception:                             # noqa: BLE001
        return ""


def _typed_back(window: str, expect: str = "") -> str:
    """打完字把输入框读回来——回执自己就是证据，模型不必再自己验一遍。

    真机实测：desk_step 打完字，模型不信任回执，接着连开 ui_tree / ui_read /
    read_clipboard 三样来核对，一刀活花成五六刀。图的回执解决了"点在哪"，
    这个解决"字进没进"——只要一个 ui_value 的量。
    """
    import os
    if os.environ.get("DESK_BACK", "1") == "0":   # 只给真机对照用：关掉读回看模型会不会又去自证
        return ""
    try:
        direct = _focus_text(window)              # 焦点控件最准，先问它
        if direct:
            text = direct if len(direct) <= 120 else direct[:120] + "…"
            return f" · 输入框里现在是：「{text}」"
        win = (window or "").strip() or _front_title()
        if not win:
            return ""
        got, detail = uia.read_value(win)
        if not got:
            return f" · 读不回输入框内容（{detail[:40]}）"
        if expect and not (detail or "").strip():
            # 真机复核里撞到的坑：回执只写「」等于判了"没打进去"却不给下一步，
            # 模型就开始原地重打（有一轮打了 6 遍、20 步）。空的时候就直说原因与出路。
            return (" · 输入框是空的——一个字都没进去。多半前台不是这个窗口："
                    "先 list_windows / focus_window 认准窗口再打")
        text = detail if len(detail) <= 120 else detail[:120] + "…"
        return f" · 输入框里现在是：「{text}」"
    except Exception:                             # noqa: BLE001  读不回来不影响动手
        return ""


def _step_back(head: str, ax, ay, window: str, before: str) -> str:
    """动手之后：截一张、标一圈、附上去。回执一行 + 一张图。"""
    vx, vy, vw, vh = desktop.virtual_screen()
    rect, label = None, ""
    if (window or "").strip():
        d = desktop.find_window(window)
        if d:
            x, y, w, h = desktop._rect(d["hwnd"])
            x1, y1 = max(x, vx), max(y, vy)
            x2, y2 = min(x + w, vx + vw), min(y + h, vy + vh)
            if x2 - x1 >= 40 and y2 - y1 >= 30:
                rect = (x1, y1, x2 - x1, y2 - y1)
                label = f"「{d['title']}」"
    try:
        im, ox, oy = desktop.grab(rect)
    except Exception as e:                        # noqa: BLE001
        return f"{head}，但接着截图失败：{type(e).__name__}: {e}"

    # 记住这张图的原点：模型下次报的「图上坐标」要靠它换回屏幕坐标
    _origin["x"], _origin["y"], _origin["k"] = ox, oy, 1

    badge = head if ax is None else f"{head} ({ax},{ay})"
    if ax is not None:
        im = _mark(im, ax, ay, ox, oy, badge)

    buf = io.BytesIO()
    im.save(buf, "PNG")
    try:
        aid = attach.save_bytes(buf.getvalue(), ".png")
    except Exception as e:                        # noqa: BLE001
        return f"{head}，但图存不下来：{type(e).__name__}: {e}"

    now = _front_title()
    tail = f" · 前台：{now or '（无）'}" if now else ""
    if before and now and before != now:
        tail += f"（从「{before[:24]}」变成了前台）"
    if before:
        try:
            left = [w["title"] for w in desktop.windows(limit=80)]
            if not any(before[:20] in (t or "") for t in left):
                tail += f"（「{before[:24]}」这个窗口不见了——可能点了关闭/最小化）"
        except Exception:                         # noqa: BLE001
            pass
    w, h = im.size
    return (f"[动手 {label}新图 {w}×{h}] 刚才：{badge}{tail}\n"
            f"[[attach:att://{aid}]]\n"
            "图上坐标照这个尺寸报（我记着原点，会自己换算）。看着这张决定下一步；"
            "要等界面慢慢反应就给 wait。")


@tool(
    "desk_step",
    "**动手 + 立刻回图**（接管电脑就用它）：做一步——点 / 双击 / 右键 / 移动 / 拖 / 滚 / "
    "打字 / 按键 / 等一会儿 / 只看——然后自动截一张新图附给你，图上用**红圈 + 十字**标出刚才动的位置，"
    "左上角写着动作和坐标。所以不用再单独调 screen_shot：一步一图。"
    "坐标仍用「最近一张截图上的坐标」；type / key 之前先 focus_window 把目标切到前台。"
    "回执还会告诉你前台窗口有没有变、刚才那个窗口还在不在（点了关闭按钮它会说）。",
    {
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "enum": list(_STEP_ACTS),
                "description": "click 单击 / double 双击 / right 右键 / move 移动 / "
                               "drag 拖（给 x2,y2）/ scroll 滚（给 n）/ type 打字（给 text）/ "
                               "key 按键（给 keys）/ wait 等一会儿（给 wait 秒）/ shot 只看不动",
            },
            "x": {"type": "integer", "description": "图上横坐标（shot / wait / type / key 可省）"},
            "y": {"type": "integer", "description": "图上纵坐标"},
            "x2": {"type": "integer", "description": "drag 的终点横坐标"},
            "y2": {"type": "integer", "description": "drag 的终点纵坐标"},
            "n": {"type": "integer", "description": "scroll 滚几格，正数向上"},
            "text": {"type": "string", "description": "action=type 时要输入的文字（中文也行，不过输入法）"},
            "keys": {"type": "string", "description": "action=key 时的组合键，如 ctrl+s / alt+tab / enter"},
            "wait": {"type": "number", "description": "动手后等多少秒再截图，默认 0.8；界面慢就给 2~3"},
            "window": {"type": "string", "description": "只截这个窗口（标题关键词），不填截全屏"},
        },
        "required": ["action"],
    },
    group="desktop",
    mode="exec",
)
def desk_step(action: str, x: int = 0, y: int = 0, x2: int = 0, y2: int = 0, n: int = 0,
              text: str = "", keys: str = "", wait: float = 0.8, window: str = "") -> str:
    a = (action or "").strip().lower()
    if a not in _STEP_ACTS:
        return f"不认识的动作「{action}」。可用：{' / '.join(_STEP_ACTS)}"

    vx, vy, vw, vh = desktop.virtual_screen()
    ax, ay = _abs(x, y)
    before = _front_title()
    pause = max(0.0, min(15.0, float(wait if wait is not None else 0.8)))

    try:
        if a == "shot":
            done, ax, ay = "看了", None, None
        elif a == "wait":
            sec = max(0.0, min(30.0, float(wait or 1.0)))
            time.sleep(sec)
            return _step_back(f"等了 {sec:.1f} 秒", None, None, window, "")
        elif a == "type":
            if not text:
                return "action=type 但没给 text。"
            sent, total = desktop.type_text(text)
            if sent == 0:
                return ("一个字都没打进去——可能没有前台窗口，或者前台是管理员的。"
                        "先 focus_window 再试。")
            done = f"打了 {len(text)} 个字" + ("（有丢键）" if sent < total else "")
            ax = ay = None
            flow_note("type", text=text)
        elif a == "key":
            ok, detail = desktop.press(keys)
            if not ok:
                return f"按键没成：{detail}"
            done = f"按了 {keys}"
            ax = ay = None
            flow_note("key", keys=keys)
        else:
            if not (vx <= ax < vx + vw and vy <= ay < vy + vh):
                return (f"坐标 ({x},{y}) 换算到屏幕是 ({ax},{ay})，跑出屏幕了"
                        f"（屏幕 {vw}×{vh} @({vx},{vy})）。先截一张看看要点的东西在哪儿。")
            if a == "move":
                ok = desktop.move(ax, ay)
            elif a == "drag":
                bx, by = _abs(x2, y2)
                ok = desktop.drag(ax, ay, bx, by)
            elif a == "scroll":
                ok = desktop.scroll(ax, ay, int(n or 0) or -1)
            else:
                ok = desktop.click(ax, ay, button=("right" if a == "right" else "left"),
                                   times=2 if a == "double" else 1)
            if not ok:
                return (f"系统没接受这次{a}（{ax},{ay}）。目标要是「以管理员身份运行」的，"
                        "普通权限注入不进去。")
            done = {"click": "点了", "double": "双击了", "right": "右键了", "move": "移到了",
                    "drag": "拖到了", "scroll": f"滚了 {int(n or 0) or -1} 格"}.get(a, a)
            if a == "drag":
                flow_note(a, x=ax, y=ay, x2=bx, y2=by)
            elif a == "scroll":
                flow_note(a, x=ax, y=ay, n=int(n or 0) or -1)
            else:
                flow_note(a, x=ax, y=ay)
    except Exception as e:                        # noqa: BLE001
        return f"操作失败：{type(e).__name__}: {e}"

    time.sleep(pause)
    back = ""
    if a in ("type", "key"):
        back = _typed_back(window, expect=text if a == "type" else "")
    # 真机复核里最贵的一类浪费：字其实没进（多半前台不是它），回执说了"空的"，
    # 模型就原地重打六七遍。所以这里自己补一手：补前台 + ctrl+a 清掉可能的半截字 + 重打一次，
    # 然后再读回。只补一次、只在"读得明明白白是空的"时补，读不回（got=False）不猜。
    if a == "type" and text and "一个字都没进去" in back:
        win2 = (window or "").strip() or _front_title()
        fixed = False
        try:
            d = desktop.find_window(win2) if win2 else None
            if d:
                fixed = bool(desktop.focus(int(d["hwnd"])))
                time.sleep(0.2)
        except Exception:                     # noqa: BLE001
            fixed = False
        try:
            desktop.press("ctrl+a")           # 先全选：万一上一手其实打进去了，重打是替换不是叠加
            time.sleep(0.05)
            desktop.type_text(text)
            time.sleep(max(pause, 0.4))
            back = (" · 前台没认准，已替你补前台并重打一次（先 ctrl+a 清过，不会重复）"
                    if fixed else
                    " · 没认准前台，已重打一次（先 ctrl+a 清过，不会重复）")
            back += _typed_back(window, expect=text)
        except Exception as e:                # noqa: BLE001
            back += f"（自愈重打也失败了：{type(e).__name__}）"
    out = _step_back(done, ax, ay, window, before)
    if back:
        if "\n[[attach:" in out:
            out = out.replace("\n[[attach:", back + "\n[[attach:", 1)
        else:                              # 截图没成、没有附图行，就接在回执后面
            out = f"{out}{back}"
    return out
