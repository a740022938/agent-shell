"""动手即回图：desk_step（点 / 打 / 等 / 只看，每次自动回一张标了红圈的图）。

怎么核才不算自欺：**开一个真窗口真点它**。这台机器的 venv 是沙箱里那套 Python，
**没有 Tcl**（tkinter 起不来，报 init.tcl 找不到），所以用 ctypes 直接 CreateWindowEx：
一个 STATIC 顶窗 + 一个 EDIT 子窗。点顶窗看它有没有被点到前台，打字后从 EDIT 里
WM_GETTEXT 读回来——真落进去了才算过。全程只在自己这个窗口里动。
"""
import ctypes
import sys
import time
from ctypes import wintypes
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import config, tools  # noqa: E402
from core.tools import registry  # noqa: E402
from core.tools.builtin import desktop as dt  # noqa: E402

checks = []
hit = {"n": 0}


def check(name, ok, detail=""):
    checks.append(bool(ok))
    print(("  OK  " if ok else "  FAIL") + f" {name}" + (f" — {detail}" if detail else ""))


def call(name, args):
    try:
        return registry.call(name, args)
    except Exception as e:                    # noqa: BLE001
        return f"{type(e).__name__}: {e}"


def main():
    cfg = config.load()
    cfg["access"] = "full"
    tools.configure(cfg)
    tools.load_all()

    u = ctypes.windll.user32
    u.CreateWindowExW.restype = wintypes.HWND
    u.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR,
                                  wintypes.DWORD, ctypes.c_int, ctypes.c_int,
                                  ctypes.c_int, ctypes.c_int, wintypes.HWND, wintypes.HMENU,
                                  wintypes.HINSTANCE, wintypes.LPVOID]
    u.SendMessageW.restype = ctypes.c_ssize_t
    WS_OVERLAPPEDWINDOW, WS_VISIBLE = 0x00CF0000, 0x10000000
    WS_CHILD, WS_BORDER, WS_TABSTOP = 0x40000000, 0x00800000, 0x00010000
    WM_GETTEXT, WM_GETTEXTLENGTH = 0x000D, 0x000E

    sw = u.GetSystemMetrics(0)
    sh = u.GetSystemMetrics(1)
    w, h = 380, 200
    ox, oy = (sw - w) // 2 - 300, (sh - h) // 2          # 放偏左，别压着用户窗口正中
    win = u.CreateWindowExW(0, "STATIC", "desk测试窗", WS_OVERLAPPEDWINDOW | WS_VISIBLE,
                            ox, oy, w, h, None, None, None, None)
    box = u.CreateWindowExW(0, "EDIT", "", WS_CHILD | WS_VISIBLE | WS_BORDER | WS_TABSTOP,
                            20, 130, 320, 30, win, None, None, None)
    if not win or not box:
        print("建不出测试窗口（CreateWindowEx 失败），这项跳过")
        return 0

    def pump(sec=0.3):
        """抽消息，不然窗口不画、不响应。"""
        msg = wintypes.MSG()
        t0 = time.time()
        while time.time() - t0 < sec:
            while u.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):
                u.TranslateMessage(ctypes.byref(msg))
                u.DispatchMessageW(ctypes.byref(msg))
            time.sleep(0.02)

    def box_text() -> str:
        n = u.SendMessageW(box, WM_GETTEXTLENGTH, 0, 0)
        buf = ctypes.create_unicode_buffer(int(n) + 8)
        u.SendMessageW(box, WM_GETTEXT, len(buf), ctypes.byref(buf))   # 不给 argtypes，byref 才能过
        return buf.value

    hit = {"n": 0}

    try:
        pump(0.5)

        # ---- 1. 只看不动 ----
        print("1. shot / wait")
        r = call("desk_step", {"action": "shot", "wait": 0.1})
        print("  ", r.splitlines()[0])
        check("只看出图，并说清图上尺寸", "新图" in r and "[[attach:" in r, r.splitlines()[0])
        check("只看不出坐标圈（不是「看了 (0,0)」）", "(0,0)" not in r.splitlines()[0], r.splitlines()[0])
        check("回执带当前前台窗口", "前台" in r.splitlines()[0], r.splitlines()[0])

        t0 = time.time()
        r = call("desk_step", {"action": "wait", "wait": 1.0})
        spent = time.time() - t0
        check("wait 真等了", spent >= 1.0, f"{spent:.2f}s")
        check("wait 也回一张图", "[[attach:" in r and "等了" in r, r.splitlines()[0])

        # ---- 2. 真点一个窗口 ----
        print("2. 真点")
        call("desk_step", {"action": "shot", "wait": 0.1})   # 复位坐标原点
        bx, by = ox + 190, oy + 40                            # 窗内空白处（不是输入框）
        r = call("desk_step", {"action": "click", "x": bx, "y": by, "wait": 0.3})
        print("  ", r.splitlines()[0])
        pump(0.3)
        front = dt._front_title()
        check("点在自己窗口上，它被点到前台", "desk测试窗" in front, front)
        check("回执写了「点了」和坐标", "点了" in r and f"({bx},{by})" in r, r.splitlines()[0])
        check("回图带红圈标记（图上画了）", "[[attach:" in r, r.splitlines()[0])

        # 图上真有没有红圈：自己算一遍标记，确认那个像素变红了
        im, ox2, oy2 = __import__("core.desktop", fromlist=["x"]).grab(None)
        marked = dt._mark(im.copy(), bx, by, ox2, oy2, "点了")
        mx = marked.convert("RGB").getpixel((bx - ox2 + 18, by - oy2))
        check("标记真画上去了（圈上像素变红）", mx[0] > 180 and mx[1] < 90, mx)

        # ---- 3. 打字 ----
        print("3. 打字")
        call("focus_window", {"title": "desk测试窗"})
        u.SetFocus(box)
        pump(0.3)
        r = call("desk_step", {"action": "type", "text": "你好abc123", "wait": 0.3})
        pump(0.3)
        check("字真落进了输入框", box_text() == "你好abc123", box_text())
        check("回执说了打了几个字", "打了" in r and "8 个字" in r, r.splitlines()[0])

        # ---- 3b. 打完字，回执自己带证据 ----
        # 真机条件是「另一个进程的窗口一边收字一边抽消息」，所以这里必须开条线程调，
        # 主线程一边抽消息——不然字还压在队列里没进控件，读回来当然是空的（假失败）。
        print("3b. 回执自带输入框内容")
        import threading

        u.SendMessageW(box, 0x000C, 0, "")                     # 先清空输入框
        u.SetFocus(box)
        pump(0.2)
        empty = dt._typed_back("desk测试窗", expect="写了这么多")
        check("空输入框不糊弄：直说没进去 + 给出路",
              "一个字都没进去" in empty and "focus_window" in empty, empty)
        got = {}

        def typing():
            got["r"] = call("desk_step", {"action": "type", "text": "证据在回执里", "wait": 0.3})

        th = threading.Thread(target=typing)
        th.start()
        while th.is_alive():
            pump(0.02)
        th.join()
        r = got["r"]
        check("字真落进去了", box_text() == "证据在回执里", box_text())
        check("回执里直接写着输入框现在的内容",
              "输入框里现在是：「证据在回执里」" in r, r.splitlines()[0])
        check("读回的内容排在附图行前面（图还是最后）",
              r.index("输入框里现在是") < r.index("[[attach:"), r.splitlines()[0])

        # ---- 4. 键盘与拖拽的路由 ----
        print("4. 其它动作")
        r = call("desk_step", {"action": "key", "keys": "ctrl+a", "wait": 0.2})
        check("按键走通了", "按了 ctrl+a" in r, r.splitlines()[0])
        r = call("desk_step", {"action": "scroll", "x": bx, "y": by, "n": -2, "wait": 0.2})
        check("滚轮走通了", "滚了" in r, r.splitlines()[0])
        r = call("desk_step", {"action": "spawn"})
        check("不认识的动作列出可用的", "不认识" in r and "click" in r, r[:80])
        r = call("desk_step", {"action": "click", "x": -50, "y": -50})
        check("坐标跑出屏幕时点都不点", "跑出屏幕" in r, r[:90])

        # ---- 5. 按字点也回图 ----
        print("5. click_text 回图")
        from core import see
        real = see.locate
        cx, cy = ox + 190, oy + 40
        see.locate = lambda want, window="", exact=False: {
            "error": "", "hits": [{"cx": cx, "cy": cy, "text": want}], "title": "", "text": ""}
        try:
            r = call("click_text", {"text": "按我", "wait": 0.2})
            print("  ", r.splitlines()[0])
            check("按字点完也回一张图", "[[attach:" in r and "新图" in r, r.splitlines()[0])
            check("图上一行写了点的什么字", "点了「按我」" in r, r.splitlines()[0])
            check("回执说了前台是谁", "前台" in r.splitlines()[0], r.splitlines()[0])
            r2 = call("click_text", {"text": "按我", "dry_run": True})
            check("dry_run 只找不点、也不出图", "[[attach:" not in r2 and "没点" in r2, r2[:60])
            call("focus_window", {"title": "desk测试窗"})   # 被别的窗口压住时遮挡检查会拦（那是对的），先切前台
            pump(0.3)
            # 给了 window 时的裁切与命名，直接验 _step_back 本身：豆包这个窗口会抢前台，走完整链路不稳
            r3 = dt._step_back("点了「按我」", cx, cy, "desk测试窗", "")
            check("给了 window 就只截那个窗口", "「desk测试窗」新图" in r3 and "1920" not in r3,
                  r3.splitlines()[0])
        finally:
            see.locate = real

        # ---- 6. 登记 ----
        print("6. 登记")
        check("工具数是 62", len(registry.REGISTRY) == 62, len(registry.REGISTRY))
        from core.toolnames import ZH
        check("中文名叫动手", ZH.get("desk_step") == "动手", ZH.get("desk_step"))
        t = registry.REGISTRY["desk_step"]
        check("归桌面组、执行类", t.group == "desktop" and t.mode == "exec", (t.group, t.mode))
        from core.agent import Agent
        check("截图不算产物（不进产物卡）", "desk_step" not in Agent.ARTIFACT_ARGS,
              list(Agent.ARTIFACT_ARGS))
        check("坐标原点被记住（下一张图接着用）", dt._origin.get("k") == 1, dt._origin)
    finally:
        try:
            u.DestroyWindow(win)
        except Exception:                     # noqa: BLE001
            pass

    ok = all(checks)
    print(f"\n动手回图测试 {sum(checks)}/{len(checks)}:", "通过" if ok else "失败")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
