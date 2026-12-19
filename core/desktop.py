"""桌面操作：截图、鼠标、键盘、窗口。纯 ctypes 调 Win32，不装任何库。

**为什么不装 pyautogui**：那套东西依赖多、还自带一套自己的坐标换算，出了偏移更难查。
直接用 Win32 三个 API（SetCursorPos / SendInput / GetWindowRect）反而干净，
而且能精确控制「中文怎么打」和「坐标用哪套」。

**三个必须知道的坑**（都在这儿解决或明说了）：
1. **DPI 缩放**：Windows 缩放 150% 时，逻辑坐标和物理像素差 1.5 倍，点哪都偏。
   这里全程只用**物理像素**——截图和 SetCursorPos 在同一套坐标里，不换算就不会错。
2. **管理员窗口点不了**：UIPI 拦着，低权限进程注入不了提权程序的输入。
   碰上就如实说「这个窗口是管理员的，点不了」，别假装成功。
3. **PrintWindow 抓不到 Chrome/Edge**（返回黑图，DWM 合成的原因）。所以窗口截图
   改成「先激活窗口、再按窗口矩形从全屏里裁」。代价是必须先激活——被遮住就抓不到。

**坐标系**：截图左上角就是虚拟屏幕左上角。单屏时就是 (0,0)；多屏时可能是负数原点，
所以每张截图都带上自己的偏移量，点击时自动加回去。
"""
from __future__ import annotations

import ctypes
import time
from ctypes import wintypes

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

ULONG_PTR = ctypes.c_size_t

# ---------------------------------------------------------------- 常量

INPUT_MOUSE = 0
INPUT_KEYBOARD = 1

KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004

MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_HWHEEL = 0x1000

SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79

VK = {
    "ctrl": 0x11, "control": 0x11, "alt": 0x12, "menu": 0x12, "shift": 0x10,
    "win": 0x5B, "lwin": 0x5B, "rwin": 0x5C,
    "enter": 0x0D, "return": 0x0D, "tab": 0x09, "esc": 0x1B, "escape": 0x1B,
    "space": 0x20, "backspace": 0x08, "bs": 0x08, "delete": 0x2E, "del": 0x2E,
    "insert": 0x2D, "ins": 0x2D,
    "home": 0x24, "end": 0x23, "pageup": 0x21, "pagedown": 0x22, "pgup": 0x21, "pgdn": 0x22,
    "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27,
    "capslock": 0x14, "printscreen": 0x2C, "prtsc": 0x2C, "apps": 0x5D,
}
for _i in range(1, 13):
    VK[f"f{_i}"] = 0x6F + _i            # F1=0x70 … F12=0x7B


# ---------------------------------------------------------------- 结构

class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG),
                ("mouseData", wintypes.DWORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD),
                ("dwExtraInfo", ULONG_PTR)]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", wintypes.DWORD),
                ("wParamL", wintypes.WORD), ("wParamH", wintypes.WORD)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]


class RECT(ctypes.Structure):
    _fields_ = [("left", wintypes.LONG), ("top", wintypes.LONG),
                ("right", wintypes.LONG), ("bottom", wintypes.LONG)]


user32.SendInput.argtypes = (wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int)
user32.SendInput.restype = wintypes.UINT
user32.mouse_event.argtypes = (wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
                               wintypes.DWORD, ULONG_PTR)
user32.SetCursorPos.argtypes = (ctypes.c_int, ctypes.c_int)
user32.GetCursorPos.argtypes = (ctypes.POINTER(wintypes.POINT),)
user32.GetSystemMetrics.argtypes = (ctypes.c_int,)
user32.GetSystemMetrics.restype = ctypes.c_int


# ---------------------------------------------------------------- 环境

_dpi_ready = [False]


def _ensure_dpi() -> None:
    """进程级 DPI 感知。Qt 一般已经设过了，这里兜一层，设不上就算了。"""
    if _dpi_ready[0]:
        return
    _dpi_ready[0] = True
    try:
        # PER_MONITOR_AWARE_V2 = -4；老系统没有这个 API 会抛
        user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except Exception:                             # noqa: BLE001
        try:
            ctypes.WinDLL("shcore").SetProcessDpiAwareness(2)
        except Exception:                         # noqa: BLE001
            try:
                user32.SetProcessDPIAware()
            except Exception:                     # noqa: BLE001
                pass


def virtual_screen() -> tuple[int, int, int, int]:
    """整块虚拟桌面的 (x, y, 宽, 高)，物理像素。"""
    _ensure_dpi()
    return (user32.GetSystemMetrics(SM_XVIRTUALSCREEN),
            user32.GetSystemMetrics(SM_YVIRTUALSCREEN),
            user32.GetSystemMetrics(SM_CXVIRTUALSCREEN),
            user32.GetSystemMetrics(SM_CYVIRTUALSCREEN))


def cursor_pos() -> tuple[int, int]:
    pt = wintypes.POINT()
    user32.GetCursorPos(ctypes.byref(pt))
    return pt.x, pt.y


# ---------------------------------------------------------------- 截图

def grab(rect=None):
    """截虚拟桌面（或其中一块）。返回 (PIL.Image, 原点偏移 x, y)。

    rect 是屏幕物理坐标 (x, y, w, h)；不给就整块。
    """
    _ensure_dpi()
    from PIL import ImageGrab

    vx, vy, vw, vh = virtual_screen()
    if rect is None:
        box = (vx, vy, vx + vw, vy + vh)
    else:
        x, y, w, h = rect
        box = (x, y, x + w, y + h)
    im = ImageGrab.grab(bbox=box, all_screens=True)
    return im, box[0], box[1]


# ---------------------------------------------------------------- 鼠标

def move(x: int, y: int) -> bool:
    _ensure_dpi()
    return bool(user32.SetCursorPos(int(x), int(y)))


def _click_once(button: str = "left") -> None:
    down, up = {
        "left": (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP),
        "right": (MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP),
        "middle": (MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP),
    }.get((button or "left").lower(), (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP))
    user32.mouse_event(down, 0, 0, 0, 0)
    time.sleep(0.02)
    user32.mouse_event(up, 0, 0, 0, 0)


def click(x: int, y: int, button: str = "left", times: int = 1,
          pause: float = 0.05) -> bool:
    if not move(x, y):
        return False
    time.sleep(0.03)
    for i in range(max(1, int(times))):
        _click_once(button)
        if i + 1 < times:
            time.sleep(pause)
    return True


def drag(x1: int, y1: int, x2: int, y2: int, button: str = "left",
         steps: int = 12, hold: float = 0.08) -> bool:
    """按住拖到目标再松开。分几步走，很多程序要连续的移动事件才认。"""
    if not move(x1, y1):
        return False
    time.sleep(hold)
    down = MOUSEEVENTF_RIGHTDOWN if (button or "left").lower() == "right" else MOUSEEVENTF_LEFTDOWN
    up = MOUSEEVENTF_RIGHTUP if (button or "left").lower() == "right" else MOUSEEVENTF_LEFTUP
    user32.mouse_event(down, 0, 0, 0, 0)
    time.sleep(hold)
    steps = max(2, int(steps))
    for i in range(1, steps + 1):
        nx = int(x1 + (x2 - x1) * i / steps)
        ny = int(y1 + (y2 - y1) * i / steps)
        user32.SetCursorPos(nx, ny)
        time.sleep(0.012)
    time.sleep(hold)
    user32.mouse_event(up, 0, 0, 0, 0)
    return True


def scroll(x: int, y: int, notches: int, horizontal: bool = False) -> bool:
    """notches 正数向上/向左，负数向下/向右。一格 = 120。"""
    if not move(x, y):
        return False
    time.sleep(0.02)
    delta = int(notches) * 120
    flag = MOUSEEVENTF_HWHEEL if horizontal else MOUSEEVENTF_WHEEL
    user32.mouse_event(flag, 0, 0, delta & 0xFFFFFFFF, 0)
    return True


# ---------------------------------------------------------------- 键盘

def _vk_for(token: str):
    """'ctrl' / 'a' / 'f5' → 虚拟键码。不认识返回 None。"""
    t = (token or "").strip().lower()
    if not t:
        return None
    if t in VK:
        return VK[t]
    if len(t) == 1:
        r = user32.VkKeyScanW(ord(t))
        if r == -1:
            return None
        return r & 0xFF
    return None


def _send(inputs) -> int:
    if not inputs:
        return 0
    arr = (INPUT * len(inputs))(*inputs)
    return user32.SendInput(len(inputs), arr, ctypes.sizeof(INPUT))


def type_text(text: str) -> tuple[int, int]:
    """打字。走 KEYEVENTF_UNICODE，不经过输入法，中文也能直接落进输入框。

    返回 (发出的事件数, 应该发出的事件数)。\n 换成回车键。
    """
    inputs = []
    for ch in text or "":
        if ch == "\n":
            inputs.append(_vk_input(VK["enter"], up=False))
            inputs.append(_vk_input(VK["enter"], up=True))
            continue
        if ch == "\t":
            inputs.append(_vk_input(VK["tab"], up=False))
            inputs.append(_vk_input(VK["tab"], up=True))
            continue
        code = ord(ch)
        inputs.append(_uni_input(code, up=False))
        inputs.append(_uni_input(code, up=True))
    # 一次发太多，有些程序会丢键；分批
    total, sent = len(inputs), 0
    for i in range(0, total, 64):
        chunk = inputs[i:i + 64]
        sent += _send(chunk)
        time.sleep(0.008)
    return sent, total


def _uni_input(code: int, up: bool) -> INPUT:
    inp = INPUT(type=INPUT_KEYBOARD)
    inp.ki = KEYBDINPUT(wVk=0, wScan=code,
                        dwFlags=KEYEVENTF_UNICODE | (KEYEVENTF_KEYUP if up else 0),
                        time=0, dwExtraInfo=0)
    return inp


def _vk_input(vk: int, up: bool) -> INPUT:
    inp = INPUT(type=INPUT_KEYBOARD)
    inp.ki = KEYBDINPUT(wVk=vk, wScan=0,
                        dwFlags=KEYEVENTF_KEYUP if up else 0,
                        time=0, dwExtraInfo=0)
    return inp


def press(combo: str) -> tuple[bool, str]:
    """按组合键：'ctrl+s'、'alt+tab'、'enter'、'ctrl+shift+esc'。

    修饰键单独按下、隔十几毫秒再按主键——一次性把四个事件塞进去，
    有些程序会漏掉修饰键，结果 ctrl+c 变成 c。慢这几毫秒值得。
    """
    parts = [p for p in str(combo or "").replace(" ", "").split("+") if p]
    if not parts:
        return False, "没给按键"
    codes = []
    for p in parts:
        vk = _vk_for(p)
        if vk is None:
            return False, f"不认识的键：{p}（可用：ctrl/alt/shift/win/enter/tab/esc/space/方向键/F1-F12/单个字母数字）"
        codes.append(vk)

    sent = 0
    for vk in codes[:-1]:                    # 修饰键：依次落下
        sent += _send([_vk_input(vk, up=False)])
        time.sleep(0.015)
    sent += _send([_vk_input(codes[-1], up=False)])
    time.sleep(0.03)
    sent += _send([_vk_input(codes[-1], up=True)])
    time.sleep(0.015)
    for vk in reversed(codes[:-1]):          # 逆序松开
        sent += _send([_vk_input(vk, up=True)])
        time.sleep(0.015)
    return sent == 2 * len(codes), "".join(parts)


# ---------------------------------------------------------------- 窗口

class WINDOWINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("rcWindow", RECT), ("rcClient", RECT),
                ("dwStyle", wintypes.DWORD), ("dwExStyle", wintypes.DWORD),
                ("dwWindowStatus", wintypes.DWORD), ("cxWindowBorders", wintypes.UINT),
                ("cyWindowBorders", wintypes.UINT), ("atomWindowType", wintypes.ATOM),
                ("wCreatorVersion", wintypes.WORD)]


_ProcName = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)


def _proc_name(hwnd: int) -> str:
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    if not pid.value:
        return ""
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    h = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(512)
        size = wintypes.DWORD(len(buf))
        if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            return buf.value.rsplit("\\", 1)[-1]
        return ""
    finally:
        kernel32.CloseHandle(h)


def _title(hwnd: int) -> str:
    n = user32.GetWindowTextLengthW(hwnd)
    if n <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(n + 1)
    user32.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value


def _rect(hwnd: int) -> tuple[int, int, int, int]:
    r = RECT()
    if not user32.GetWindowRect(hwnd, ctypes.byref(r)):
        return 0, 0, 0, 0
    return r.left, r.top, r.right - r.left, r.bottom - r.top


_SKIP_TITLES = {"Program Manager", "Windows Input Experience", "MSCTFIME UI",
                "Default IME", "NVIDIA GeForce Overlay",
                # 输入法候选窗的宿主：铺满全屏、没有内容，列出来只会误导模型
                "Microsoft Text Input Application"}


def windows(limit: int = 60) -> list[dict]:
    """可见、有标题、有面积的顶层窗口。前台的在最前面。"""
    found: list[dict] = []
    fg = user32.GetForegroundWindow()

    def cb(hwnd, _lparam):
        if not user32.IsWindowVisible(hwnd):
            return True
        title = _title(hwnd).strip()
        if not title or title in _SKIP_TITLES:
            return True
        x, y, w, h = _rect(hwnd)
        if w < 80 or h < 40:
            return True
        if user32.IsIconic(hwnd):
            return True                      # 最小化的看不见，别列出来误导模型
        found.append({"hwnd": int(hwnd), "title": title, "proc": _proc_name(hwnd),
                      "rect": [x, y, w, h], "front": int(hwnd) == int(fg)})
        return len(found) < limit

    user32.EnumWindows(_ProcName(cb), 0)
    found.sort(key=lambda d: (not d["front"], d["rect"][1], d["rect"][0]))
    return found


def find_window(needle, exact: bool = False):
    """按标题子串（或 hwnd 数字）找窗口。返回命中那一条或 None。"""
    items = windows(limit=200)
    s = str(needle or "").strip()
    if not s:
        return None
    if s.isdigit():
        for d in items:
            if d["hwnd"] == int(s):
                return d
        return None
    low = s.lower()
    if exact:
        for d in items:
            if d["title"].lower() == low:
                return d
    for d in items:
        if low in d["title"].lower():
            return d
    return None


def focus(hwnd: int) -> bool:
    """抢前台。SetForegroundWindow 单独用经常被系统拒（前台锁），
    所以先恢复、再 AttachThreadInput 绕过限制。"""
    hwnd = int(hwnd)
    if not user32.IsWindow(hwnd):
        return False
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, 9)           # SW_RESTORE
    fg = user32.GetForegroundWindow()
    if fg == hwnd:
        return True
    tid_fg = user32.GetWindowThreadProcessId(fg, None) if fg else 0
    tid_me = kernel32.GetCurrentThreadId()
    attached = False
    try:
        if tid_fg and tid_fg != tid_me:
            attached = bool(user32.AttachThreadInput(tid_me, tid_fg, True))
        user32.BringWindowToTop(hwnd)
        user32.SetForegroundWindow(hwnd)
        time.sleep(0.12)
        return int(user32.GetForegroundWindow()) == hwnd
    finally:
        if attached:
            user32.AttachThreadInput(tid_me, tid_fg, False)


# ---------------------------------------------------------------- 剪贴板

CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002

# 这几个 API 的返回值和入参都是指针，不声明清楚会被截成 32 位——
# 表现是「剪贴板明明是空的」，实际是拿到 0 地址。踩过一次。
user32.GetClipboardData.argtypes = (wintypes.UINT,)
user32.GetClipboardData.restype = ctypes.c_void_p
user32.SetClipboardData.argtypes = (wintypes.UINT, ctypes.c_void_p)
user32.SetClipboardData.restype = ctypes.c_void_p
kernel32.GlobalAlloc.argtypes = (wintypes.UINT, ctypes.c_size_t)
kernel32.GlobalAlloc.restype = ctypes.c_void_p
kernel32.GlobalLock.argtypes = (ctypes.c_void_p,)
kernel32.GlobalLock.restype = ctypes.c_void_p
kernel32.GlobalUnlock.argtypes = (ctypes.c_void_p,)
kernel32.GlobalFree.argtypes = (ctypes.c_void_p,)


def clipboard_get(retries: int = 5) -> str:
    """读剪贴板里的文字。别的程序正占着剪贴板时重试几次。"""
    for i in range(max(1, retries)):
        if user32.OpenClipboard(None):
            try:
                h = user32.GetClipboardData(CF_UNICODETEXT)
                if not h:
                    return ""
                ptr = kernel32.GlobalLock(h)
                if not ptr:
                    return ""
                try:
                    return ctypes.wstring_at(ptr)
                finally:
                    kernel32.GlobalUnlock(h)
            finally:
                user32.CloseClipboard()
        time.sleep(0.05 * (i + 1))
    raise OSError("剪贴板被别的程序占着，读不了")


def clipboard_set(text: str) -> bool:
    """把文字放进剪贴板（会覆盖原来的内容）。"""
    data = ctypes.create_unicode_buffer(str(text or ""))
    for i in range(5):
        if user32.OpenClipboard(None):
            try:
                user32.EmptyClipboard()
                h = kernel32.GlobalAlloc(GMEM_MOVEABLE, ctypes.sizeof(data))
                if not h:
                    return False
                ptr = kernel32.GlobalLock(h)
                if not ptr:
                    kernel32.GlobalFree(h)
                    return False
                try:
                    ctypes.memmove(ptr, data, ctypes.sizeof(data))
                finally:
                    kernel32.GlobalUnlock(h)
                if user32.SetClipboardData(CF_UNICODETEXT, h):
                    return True
                kernel32.GlobalFree(h)
                return False
            finally:
                user32.CloseClipboard()
        time.sleep(0.05 * (i + 1))
    return False


def is_admin_window(hwnd: int) -> bool:
    """猜这个窗口是不是提权的（提权窗口我们注入不进输入）。"""
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(int(hwnd), ctypes.byref(pid))
    if not pid.value:
        return False
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    h = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
    if not h:
        return True                          # 打不开进程 = 权限更高，按管理员算
    try:
        return False
    finally:
        kernel32.CloseHandle(h)


# ------------------------------------------------------------ 反查窗口

# 反查要记「这一点落在哪个窗口上」，指针返回值必须声明，否则 64 位上又是 0
user32.WindowFromPoint.argtypes = (wintypes.POINT,)
user32.WindowFromPoint.restype = wintypes.HWND
user32.GetAncestor.argtypes = (wintypes.HWND, wintypes.UINT)
user32.GetAncestor.restype = wintypes.HWND

GA_ROOT = 2


def window_at(x: int, y: int) -> int:
    """屏幕坐标 (x,y) 下面是哪个**顶层**窗口。

    点在按钮上时 WindowFromPoint 返回的是按钮那个子控件，所以往上走到顶层，
    这样「点在这儿」才能和「哪个窗口」对上。
    """
    h = user32.WindowFromPoint(wintypes.POINT(int(x), int(y)))
    if not h:
        return 0
    root = user32.GetAncestor(h, GA_ROOT)
    return int(root or h)


def title_of(hwnd: int) -> str:
    return (_title(int(hwnd)) or "").strip()


def move_window(hwnd: int, x: int, y: int, w: int = 0, h: int = 0) -> bool:
    """把窗口挪到 (x,y)，给了 w/h 就顺便改大小。流程图的就是「挪了还能点准」。"""
    SWP_NOSIZE, SWP_NOZORDER, SWP_SHOWWINDOW = 0x0001, 0x0004, 0x0040
    flags = SWP_NOZORDER | SWP_SHOWWINDOW
    if not (w or h):
        flags |= SWP_NOSIZE
    return bool(user32.SetWindowPos(int(hwnd), 0, int(x), int(y),
                                    int(w), int(h), flags))


rect_of = _rect                               # 给外部用的别名（tools/flows 都在调）
