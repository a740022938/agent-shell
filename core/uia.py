"""窗口控件树：把「看得见」升级成「看得懂」。

OCR 是看像素，猜这堆黑点是什么字。遇到计算器这种界面——数字键清清楚楚摆在
那儿，OCR 一个都认不出来（实测：放大 1/2/4/6 倍，纯数字块 0 个）。而 Windows
自带的 UI 自动化（UIA）读到的是控件本身：名字叫「七」、类型是按钮、矩形是
@52,457 77x51。不用猜。

两条路分工：
  UIA   标准控件（Win32 / UWP / WPF / WinForms / Office）→ 精确、毫秒级
  OCR   自绘界面（游戏、画布、Electron 里画出来的东西）→ 兜底

为什么值得单独一层：UIA 能给「程序化点击」（InvokePattern），
**不移动鼠标、不抢前台**。后台任务从此不必每次把你的窗口顶到最前面。
"""
from __future__ import annotations

import ctypes
import threading
import time

from . import desktop

_u32 = ctypes.windll.user32
_u32.GetForegroundWindow.restype = ctypes.c_void_p
_u32.GetWindowThreadProcessId.restype = ctypes.c_ulong
_k32 = ctypes.windll.kernel32

# 控件类型编号 → 人话。comtypes 直接返回数字，不翻一下没人看得懂。
_KIND = {
    50000: "按钮", 50001: "日历", 50002: "复选框", 50003: "下拉框",
    50004: "输入框", 50005: "链接", 50006: "图片", 50007: "列表项",
    50008: "列表", 50009: "菜单", 50010: "菜单栏", 50011: "菜单项",
    50012: "进度条", 50013: "单选", 50014: "滚动条", 50015: "滑块",
    50016: "数值框", 50017: "状态栏", 50018: "标签页", 50019: "标签项",
    50020: "文字", 50021: "工具栏", 50022: "提示", 50023: "树",
    50024: "树节点", 50025: "自定义", 50026: "分组", 50027: "滑柄",
    50028: "数据表", 50029: "数据项", 50030: "文档", 50031: "拆分按钮",
    50032: "窗口", 50033: "面板", 50034: "表头", 50035: "表头项",
    50036: "表格", 50037: "标题栏", 50038: "分隔线",
}

_INVOKE = 10000          # UIA_InvokePatternId
_VALUE = 10002           # UIA_ValuePatternId（填字用这个）
_INPUT_KINDS = {"输入框", "数值框", "文档"}   # 能往里填字的类型
_LISTY = {"列表", "数据表", "树", "表格"}     # 这些容器里的「输入框」是列表单元格，不是表单框
_local = threading.local()
_lock = threading.Lock()
_broken = ""             # 装了但用不了时，把原因记下来，别每次重试都卡一下


def _uia():
    """当前线程的 IUIAutomation 实例（COM 对象不能跨线程共用）。"""
    got = getattr(_local, "uia", None)
    if got is not None:
        return got
    with _lock:
        got = getattr(_local, "uia", None)
        if got is not None:
            return got
        import comtypes
        import comtypes.client

        comtypes.CoInitialize()          # 每个线程自己初始化，重复调是安全的
        comtypes.client.GetModule("UIAutomationCore.dll")
        from comtypes.gen import UIAutomationClient as UIA

        obj = comtypes.client.CreateObject(UIA.CUIAutomation, interface=UIA.IUIAutomation)
        _local.uia = (obj, UIA)
        return _local.uia


def available() -> bool:
    """能不能用（装了 comtypes 并且 COM 起得来）。"""
    global _broken
    if _broken:
        return False
    try:
        _uia()
        return True
    except Exception as e:                                # noqa: BLE001
        _broken = f"{type(e).__name__}: {e}"
        return False


def status() -> str:
    if available():
        return "控件树 就绪"
    return f"控件树 不可用（{_broken or '没装 comtypes'}）"


def _element(window: str):
    """按窗口标题关键词拿到 UIA 的窗口元素。找不到返回 None。"""
    d = desktop.find_window(window)
    if not d:
        return None
    uia, UIA = _uia()
    import ctypes

    hwnd = ctypes.wintypes.HWND(int(d["hwnd"]))
    try:
        return uia.ElementFromHandle(hwnd)
    except Exception:                                     # noqa: BLE001
        return None


def scan(window: str, limit: int = 400) -> list[dict]:
    """窗口里所有可见控件，**包括没名字的**。

    为什么要有这一版：输入框经常没有名字（记事本的编辑区、对话框里的文本框），
    只收有名字的就会把「要填字的那个」漏掉——真机踩过，光看名字找输入框，
    字符映射表里一个都找不到。所以这里全收，名字空的留空，由调用方决定怎么用。
    """
    win = _element(window)
    if win is None:
        return []
    uia, UIA = _uia()
    try:
        allc = win.FindAll(UIA.TreeScope_Descendants, uia.CreateTrueCondition())
    except Exception:                                     # noqa: BLE001
        return []

    out = []
    for i in range(min(allc.Length, limit)):
        try:
            e = allc.GetElement(i)
            name = (e.CurrentName or "").strip()
            r = e.CurrentBoundingRectangle
            w, h = r.right - r.left, r.bottom - r.top
            if w <= 0 or h <= 0:
                continue                    # 不可见/不在屏上的，点了也没用
            kind = int(e.CurrentControlType)
            out.append({
                "kind": _KIND.get(kind, f"控件{kind}"),
                "name": name,
                "x": int(r.left), "y": int(r.top),
                "w": int(w), "h": int(h),
                "invoke": _can_invoke(e, UIA),
                "named": bool(name),
            })
        except Exception:                                 # noqa: BLE001
            continue
    return out


def controls(window: str, limit: int = 400) -> list[dict]:
    """这个窗口里所有**有名字**的控件：类型、名字、屏幕矩形、能不能程序化点。

    只留有名的是为了给人/模型看：一串「输入框 @100,200」没有意义。
    要拿没名字的（比如填字要用），走 scan()。
    """
    return [it for it in scan(window, limit) if it["named"]]


def _can_invoke(el, UIA) -> bool:
    try:
        return el.GetCurrentPattern(_INVOKE) is not None
    except Exception:                                     # noqa: BLE001
        return False


def _pick(items: list[dict], want: str, exact: bool = False,
          reverse: bool = False) -> dict | None:
    """从控件清单里挑一个。纯函数，不碰系统，所以能单独测。

    exact=False 时先全等、再「名字更长且含这个词」。
    reverse=True 才做反向（控件名是要找的一部分），那招只给「按文字点」用——
    拿来点控件很危险：说要「七十七」，它会去点「七」，而且报成功。
    """
    want = str(want or "").strip()
    if not want or not items:
        return None

    if exact:
        for it in items:
            if it["name"] == want:
                return it
        return None

    for it in items:                                      # 先找完全同名
        if it["name"] == want:
            return it
    hits = [it for it in items if want in it["name"]]
    if hits:                                              # 再找「名字更长、含这个词」
        return min(hits, key=lambda t: (len(t["name"]), -(t["w"] * t["h"])))
    if reverse:
        hits = [it for it in items if it["name"] in want]
        if hits:
            return max(hits, key=lambda t: (len(t["name"]), t["w"] * t["h"]))
    return None


def find(window: str, name: str, exact: bool = False, reverse: bool = False) -> dict | None:
    """按控件名字找一个。挑的规矩见 _pick。"""
    return _pick(controls(window), name, exact=exact, reverse=reverse)


def _fg_hwnd() -> int:
    """现在谁在前台。"""
    try:
        h = _u32.GetForegroundWindow()
        return int(h) if h else 0
    except Exception:                                     # noqa: BLE001
        return 0


def _put_back(hwnd: int) -> bool:
    """把前台还回给原来那个窗口。

    SetForegroundWindow 有「前台锁」：调用进程自己不在前台时，系统直接拒绝
    （真机踩过——还回去失败，报告里就老实写「还没还回去」）。
    标准解法是把自己和当前前台线程临时接在一起（AttachThreadInput），
    这时系统认为"是同一个线程在请求"，锁就放行了；办完立刻拆开。
    """
    if not hwnd:
        return False
    cur = _fg_hwnd()
    if cur == hwnd:
        return True

    t_cur = t_me = 0
    attached = False
    try:
        t_cur = _u32.GetWindowThreadProcessId(ctypes.c_void_p(cur), None) if cur else 0
        t_me = _k32.GetCurrentThreadId()
        if t_cur and t_cur != t_me:
            attached = bool(_u32.AttachThreadInput(t_cur, t_me, True))
        _u32.BringWindowToTop(ctypes.c_void_p(hwnd))
        _u32.SetForegroundWindow(ctypes.c_void_p(hwnd))
    except Exception:                                     # noqa: BLE001
        pass
    finally:
        if attached:
            try:
                _u32.AttachThreadInput(t_cur, t_me, False)
            except Exception:                             # noqa: BLE001
                pass

    for _ in range(5):                    # 切换是异步的，等一下再判，别急着报失败
        if _fg_hwnd() == hwnd:
            return True
        time.sleep(0.06)
    return False


def _fg_note(before: int, restore: bool) -> str:
    """点完之后前台发生了什么，写进报告。不粉饰。

    实测：还回去这件事在连续操作里成功率很低（Windows 前台锁 + 过度切换会被限流），
    所以默认不试（restore=False），只如实说「被抬到最前了」。
    真要试的时候打开 restore，成了就写「已还回去」。
    """
    if not before:
        return ""
    time.sleep(0.15)                    # 窗口切换是异步的，等一下才看得到真结果
    now = _fg_hwnd()
    if now == before:
        return ""
    if not _u32.IsWindow(ctypes.c_void_p(before)):
        return "（原来那个窗口已经关掉了）"
    if restore and _put_back(before):
        return "（前台已还回去）"
    return "（窗口被抬到最前）"


def _element_for(win, it: dict, uia, UIA):
    """把清单里的那一项找回到真正的 UIA 元素上（叫同一名字的可能有好几个，
    取矩形最近的那个）。

    这里不能要求矩形「完全相等」：CurrentBoundingRectangle 是浮点，int 之后
    常有 1 像素出入，一钉死就找不到，白白退化成鼠标操作（真机踩过：字符映射表
    的「复制(C)」明明有 InvokePattern，却走了鼠标，还顺手把前台抢了）。
    """
    try:
        allc = win.FindAll(UIA.TreeScope_Descendants, uia.CreateTrueCondition())
    except Exception:                                     # noqa: BLE001
        return None
    best = None
    for i in range(allc.Length):
        try:
            e = allc.GetElement(i)
            if (e.CurrentName or "").strip() != it["name"]:
                continue
            r = e.CurrentBoundingRectangle
            d = abs(int(r.left) - it["x"]) + abs(int(r.top) - it["y"])
            if best is None or d < best[0]:
                best = (d, e)
        except Exception:                                 # noqa: BLE001
            continue
    if best is not None and best[0] <= 6:                 # 离太远说明是另一个同名控件
        return best[1]
    return None


def click(window: str, name: str, exact: bool = False, restore: bool = False):
    """点一个控件。优先程序化点击，退回去点矩形中心。

    restore=True 时，点完如果前台被换掉了，就还回原来那个窗口——
    **实测：InvokePattern 并不保证不动前台**。计算器（UWP）被点就把自己提到
    最前面，真机 50 次长跑里前台 271/272 次停在计算器上。后台任务把人正在用的
    窗口顶开，比点得准更让人难受，所以点完要还回去。

    返回 (是否成功, 一句说明, 屏幕坐标或 None)。
    """
    win = _element(window)
    if win is None:
        return False, f"找不到窗口「{window}」", None
    uia, UIA = _uia()
    before = _fg_hwnd()          # 总是记下来，好判断前台有没有被动过

    it = find(window, name, exact=exact)
    if it is None:
        return False, f"「{window}」里没有叫「{name}」的控件", None

    cx, cy = it["x"] + it["w"] // 2, it["y"] + it["h"] // 2

    el = _element_for(win, it, uia, UIA)

    if el is not None:
        try:
            pat = el.GetCurrentPattern(_INVOKE)
            if pat is not None:
                # 有的实现（Win32 经典按钮）返回的已经是指针本身，再 QueryInterface
                # 会报 E_NOINTERFACE；所以先直接调，不行再转接口。
                try:
                    pat.Invoke()
                except Exception:                         # noqa: BLE001
                    pat.QueryInterface(UIA.IUIAutomationInvokePattern).Invoke()
                return (True, f"「{it['name']}」({it['kind']}) 程序化点击"
                        + _fg_note(before, restore), (cx, cy))
        except Exception:                                 # noqa: BLE001
            pass                                          # 不支持就往下走鼠标

    if not desktop.focus(desktop.find_window(window)["hwnd"]):
        return False, f"「{window}」激活不了，没法用鼠标点", (cx, cy)
    if not desktop.click(cx, cy):
        return False, f"「{it['name']}」@({cx},{cy}) 系统没接受这次点击", (cx, cy)
    return (True, f"「{it['name']}」({it['kind']}) 鼠标点击 @({cx},{cy})"
            + _fg_note(before, restore), (cx, cy))


def _value_pat(el, UIA):
    """拿到 ValuePattern 的**真接口**。

    GetCurrentPattern 经常只回一个 IUnknown 指针，直接 .CurrentValue 会
    AttributeError（真机踩过：字符映射表的输入框，指针在手却没方法）。
    所以统一 QueryInterface 转一次；转不动就用原对象碰运气。
    """
    try:
        raw = el.GetCurrentPattern(_VALUE)
    except Exception:                                     # noqa: BLE001
        return None
    if raw is None:
        return None
    try:
        return raw.QueryInterface(UIA.IUIAutomationValuePattern)
    except Exception:                                     # noqa: BLE001
        return raw


def _plain(s: str) -> str:
    """比较文本用的规范形：换行统一成 \\n、去掉首尾空白。

    Win32 的单行输入框读回来尾部带一个 \\r，不归一化就会把「填成功」判成「对不上」。
    """
    return str(s or "").replace("\r\n", "\n").replace("\r", "\n").strip()


def read_value(window: str, name: str = "") -> tuple[bool, str]:
    """读输入框里现在写着什么。返回 (是否读到, 内容或原因)。

    读不出来（没有 ValuePattern）就老实说，不拿空字符串冒充「里面是空的」。
    """
    win = _element(window)
    if win is None:
        return False, f"找不到窗口「{window}」"
    u, UIA = _uia()
    it = input_target(window, name)
    if it is None:
        return False, f"「{window}」里没找到能填字的输入框"
    el = _element_for(win, it, u, UIA)
    if el is None:
        return False, f"「{it['name'] or '输入框'}」定位不到元素"
    pat = _value_pat(el, UIA)
    if pat is None:
        return False, f"「{it['name'] or '输入框'}」没有 ValuePattern，读不出内容"
    try:
        return True, str(pat.CurrentValue or "")
    except Exception as e:                                # noqa: BLE001
        return False, f"读的时候出错：{type(e).__name__}: {e}"


def input_target(window: str, name: str = "") -> dict | None:
    """真窗口版：扫一遍控件，再按 _pick_input 的规矩挑出该填字的那个。"""
    return _pick_input(scan(window), name)


def _form_boxes(items: list[dict]) -> list[dict]:
    """挑出「像表单输入框」的那些，把列表/表格里的单元格剔掉。纯函数。

    真机踩过：另存为对话框把文件列表的每一格都报成「输入框」——13 行 × 4 列，
    一共 52 个，全是「名称/修改日期/类型/大小」。不给名字就取第一个，
    等于往文件列表里写字，一个字都填不进去，还白折腾一轮。

    表单框是列表**外面**的：文件名框 @318,911 1031x19，列表矩形到 y=897 为止。
    所以规矩是「落在列表/数据表/树矩形里的输入框一律不算表单框」。
    """
    boxes = [i for i in (items or []) if i.get("kind") in _INPUT_KINDS]
    pens = [i for i in (items or []) if i.get("kind") in _LISTY]
    if not pens or not boxes:
        return boxes

    def inside(b: dict, c: dict) -> bool:
        pad = 2                          # 列表和它自己单元格的边界常差一两像素
        return (b["x"] >= c["x"] - pad and b["y"] >= c["y"] - pad
                and b["x"] + b["w"] <= c["x"] + c["w"] + pad
                and b["y"] + b["h"] <= c["y"] + c["h"] + pad)

    keep = [b for b in boxes if not any(inside(b, c) for c in pens)]
    # 不留「全被剔掉就退回全部」的兜底：那看起来稳，实际是让「只有列表的窗口」
    # 去往列表里写字——要么填不进去白折腾，要么真改掉了某个单元格的数据。
    # 宁可返回空、让人看到「没找到能填字的输入框」，也不假装还有得填。
    return keep


def _pick_input(items: list[dict], name: str = "") -> dict | None:
    """从控件清单里挑「该往哪儿填字」。纯函数，不碰系统，所以能单独测。

    按这个顺序：
      1. 名字本身就是某个输入框的名字 → 就是它
      2. 名字是标签 → 找它**右边同一个水平带**里最近的那个输入框
      3. 还是不行 → 找标签**正下方**最近的输入框
      4. 最后才退到「输入框名字里含这个词」
    不给名字就用表单框（列表单元格不算）；有好几个时取最宽的那个。
    """
    inputs = _form_boxes(items)
    if not inputs:
        return None

    want = str(name or "").strip()
    if not want:
        # 主输入框通常一字排开占满整行，比旁边的小搜索框宽得多
        return max(inputs, key=lambda i: i["w"]) if len(inputs) > 1 else inputs[0]

    for it in inputs:                       # 1. 名字就是输入框的名字
        if it["name"] == want:
            return it

    lab = _pick([i for i in items if i.get("named", bool(i.get("name")))], want)
    if lab is not None:
        right = [i for i in inputs    # 2. 标签在左，输入框在右
                 if i["x"] >= lab["x"] + lab["w"] - 6
                 and abs((i["y"] + i["h"] / 2) - (lab["y"] + lab["h"] / 2))
                 <= max(lab["h"], i["h"])]
        if right:
            return min(right, key=lambda i: i["x"])
        below = [i for i in inputs    # 3. 标签在上，输入框在下
                 if i["y"] >= lab["y"] + lab["h"] - 6]
        if below:
            return min(below, key=lambda i: i["y"])

    for it in inputs:                       # 4. 输入框名字里含这个词
        if want in it["name"]:
            return it
    return None


def set_value(window: str, name: str, text: str, replace: bool = True):
    """往输入框里填字。优先 ValuePattern（不点、不敲键盘），不行再真敲。

    replace=True 走键盘时先 Ctrl+A 全选覆盖；False 就在光标处追加。

    返回 (是否成功, 一句说明, 屏幕坐标或 None)。
    """
    win = _element(window)
    if win is None:
        return False, f"找不到窗口「{window}」", None
    uia, UIA = _uia()
    before = _fg_hwnd()

    it = input_target(window, name)
    if it is None:
        why = f"要找的是「{name}」" if str(name or "").strip() else "也没给名字"
        return False, f"「{window}」里没找到能填字的输入框（{why}）", None

    label = it["name"] or "输入框"
    cx, cy = it["x"] + it["w"] // 2, it["y"] + it["h"] // 2
    el = _element_for(win, it, uia, UIA)

    if el is not None:
        try:
            pat = _value_pat(el, UIA)
            if pat is not None:
                try:
                    ro = bool(pat.CurrentIsReadOnly)
                except Exception:                     # noqa: BLE001
                    ro = False
                if ro:
                    return False, f"「{label}」是只读的，填不进去", (cx, cy)
                pat.SetValue(text)
                # 填完读一遍：有些控件收下了但不刷新，得看真值
                got = ""
                try:
                    got = str(pat.CurrentValue or "")
                except Exception:                     # noqa: BLE001
                    got = ""
                if got and _plain(got) != _plain(text):
                    return (False,
                            f"填进去读回来是「{got[:40]}」，跟要写的「{text[:40]}」对不上",
                            (cx, cy))
                what = f"填了「{text[:24]}」" if text else "清空了"
                return (True, f"往「{label}」{what}（程序化填字、没动键盘）"
                        + _fg_note(before, False), (cx, cy))
        except Exception:                             # noqa: BLE001
            pass                                      # 不支持 ValuePattern 就真敲

    hw = desktop.find_window(window)
    if not hw or not desktop.focus(hw["hwnd"]):
        return False, f"「{window}」激活不了，没法点进去打字", (cx, cy)
    time.sleep(0.12)
    if not desktop.click(cx, cy):
        return False, f"点不进输入框 @({cx},{cy})", (cx, cy)
    time.sleep(0.12)
    if replace:
        desktop.press("ctrl+a")
    if not text:
        return (True, f"清空了「{label}」（键盘全选，没再输入）"
                + _fg_note(before, False), (cx, cy))
    n, bad = desktop.type_text(text)
    if bad:
        return False, f"敲了 {n} 个字符，有 {bad} 个没敲进去", (cx, cy)
    return (True, f"往「{label}」敲了「{text[:24]}」（{n} 个字符，走键盘）"
            + _fg_note(before, False), (cx, cy))
