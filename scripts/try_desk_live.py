"""真机验证：给模型一个屏上真窗口，让它用 `desk_step` 接管——一步一动、每步回图。

样本现造：ctypes 开一个「desk实机窗」（venv 里没有 Tcl，tkinter 起不来），
窗口中间一个白底输入框。要求它把一句中文打进那个框里。

判据五条，全硬：
  1. 真调了 `desk_step`（而不是全程 mouse_act + screen_shot 来回猜）；
  2. 用的是「一步一动」——desk_step 的动作里有 click / type，不是只 shot；
  3. 字真落进了输入框（WM_GETTEXT 读回来逐字比）；
  4. 步数收得住（≤ 12 次工具调用，别一步一截图地磨）；
  5. 回答里报了结果，不是空话。

窗口要活在消息循环里才吃得到键盘，所以模型跑在子线程、主线程抽消息。
"""
import ctypes
import sys
import threading
import time
from ctypes import wintypes
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import config, events, tools  # noqa: E402
from core.agent import Agent  # noqa: E402
from core.session import Session  # noqa: E402

checks = []
WANT = "壳子自检 OK"


def chk(name, ok, detail=""):
    checks.append(bool(ok))
    print(("  ok  " if ok else "  NG  ") + name + (f"   [{detail}]" if detail else ""))


def main():
    cfg = config.load()
    tools.configure(cfg)
    tools.load_builtin()

    u = ctypes.windll.user32
    u.CreateWindowExW.restype = wintypes.HWND
    u.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR,
                                  wintypes.DWORD, ctypes.c_int, ctypes.c_int,
                                  ctypes.c_int, ctypes.c_int, wintypes.HWND, wintypes.HMENU,
                                  wintypes.HINSTANCE, wintypes.LPVOID]
    u.SendMessageW.restype = ctypes.c_ssize_t
    WS_OVERLAPPEDWINDOW, WS_VISIBLE = 0x00CF0000, 0x10000000
    WS_CHILD, WS_BORDER, WS_TABSTOP = 0x40000000, 0x00800000, 0x00010000
    WM_GETTEXT, WM_GETTEXTLENGTH, WM_SETFOCUS = 0x000D, 0x000E, 0x0007

    w, h = 520, 260
    ox, oy = 260, 320
    win = u.CreateWindowExW(0, "STATIC", "desk实机窗", WS_OVERLAPPEDWINDOW | WS_VISIBLE,
                            ox, oy, w, h, None, None, None, None)
    box = u.CreateWindowExW(0, "EDIT", "", WS_CHILD | WS_VISIBLE | WS_BORDER | WS_TABSTOP,
                            30, 110, 450, 34, win, None, None, None)
    u.SetWindowTextW(win, "desk实机窗")
    u.SetFocus(box)
    print(f"窗口：{win} 输入框：{box} 位置 ({ox},{oy}) {w}×{h}")

    def box_text() -> str:
        n = u.SendMessageW(box, WM_GETTEXTLENGTH, 0, 0)
        buf = ctypes.create_unicode_buffer(int(n) + 8)
        u.SendMessageW(box, WM_GETTEXT, len(buf), ctypes.byref(buf))
        return buf.value

    calls, raw, answer, notes = [], [], [], []

    def emit(ev):
        t = ev.get("type")
        if t == events.TOOL_CALL:
            calls.append(ev.get("name"))
            raw.append(str(ev.get("args") or ""))
        elif t == events.DELTA:
            answer.append(ev.get("text") or "")
        elif t == events.NOTE:
            notes.append(ev.get("text") or "")
        elif t == events.ERROR:
            print("  模型报错:", ev.get("message"))

    task = (f"屏幕上有个窗口叫「desk实机窗」，窗口里有一个白色输入框。"
            f"用 desk_step 把这句话打进那个输入框：{WANT}。"
            f"打完后把输入框里的内容念给我听。")
    sess = Session()
    sess.messages.append({"role": "user", "content": task})

    print("\n— 交给真实模型 —")
    res = {}

    def run():
        t0 = time.time()
        try:
            Agent(cfg, emit, sess).run()
        finally:
            res["cost"] = time.time() - t0

    th = threading.Thread(target=run, daemon=True)
    th.start()
    msg = wintypes.MSG()
    deadline = time.time() + 300
    while th.is_alive() and time.time() < deadline:
        while u.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):
            u.TranslateMessage(ctypes.byref(msg))
            u.DispatchMessageW(ctypes.byref(msg))
        time.sleep(0.02)
    th.join(timeout=10)

    cost = res.get("cost", 0.0)
    text = "".join(answer)
    got = box_text()
    print(f"  用时 {cost:.1f}s，调了 {len(calls)} 次：{calls}")
    print(f"  输入框里现在是：{got!r}")
    print("— 它说 —")
    for ln in text.strip().splitlines()[:10]:
        print("  " + ln)

    chk("用了 desk_step", "desk_step" in calls, calls)
    step_args = [raw[i] for i, n in enumerate(calls) if n == "desk_step"]
    chk("真动了手（有 click / type，不是只看）",
        any(("click" in a or "type" in a) for a in step_args), step_args[:3])
    chk("字真落进了输入框", got.strip() == WANT, got)
    chk("步数收得住（≤ 12 次）", len(calls) <= 12, len(calls))
    chk("回答念了结果", WANT.split()[0] in text, text[:100])
    chk("没有报错崩掉", not any("✗" in n for n in notes), notes[:2])

    print(f"\n真机接管电脑 {sum(checks)}/{len(checks)}:",
          "通过" if all(checks) else "失败", f"· {cost:.1f}s")
    try:
        u.DestroyWindow(win)
    except Exception:                        # noqa: BLE001
        pass
    return 0 if all(checks) else 1


if __name__ == "__main__":
    sys.exit(main())
