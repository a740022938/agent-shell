"""真机验证：模型「按字点」之后不再补一张 screen_shot。

屏上现造一个窗口，内容就是三个字「点这里」。要求它点一下，然后说点成没成。

这刀要证的只有一件事：**click_text 自己回图，模型就不会再补 screen_shot**。
判据五条，全硬：
  1. 用了 click_text；
  2. click_text **之后**没有再调 screen_shot（没有就是收住了，有就是白改）；
  3. 光标真停在我们那个窗口里（点到了，不是嘴上说点了）；
  4. 我们那个窗口被点成了前台；
  5. 回答说了结果，不是空话。

窗口要活在消息循环里才画得出来，所以模型跑子线程、主线程抽消息。
"""
import ctypes
import sys
import threading
import time
from ctypes import wintypes
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import config, desktop, events, tools  # noqa: E402
from core.agent import Agent  # noqa: E402
from core.session import Session  # noqa: E402

checks = []
WORD = "点这里"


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
    WS_OVERLAPPEDWINDOW, WS_VISIBLE = 0x00CF0000, 0x10000000
    w, h, ox, oy = 420, 180, 200, 380
    win = u.CreateWindowExW(0, "STATIC", WORD, WS_OVERLAPPEDWINDOW | WS_VISIBLE,
                            ox, oy, w, h, None, None, None, None)
    print(f"窗口：{win}「{WORD}」@({ox},{oy}) {w}×{h}")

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

    task = (f"屏幕上有个窗口，上面写着「{WORD}」。用按字点的方式点它一下，"
            f"然后告诉我点到了没有、光标最后停在哪。")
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
    cx, cy = desktop.cursor_pos()
    front = ""
    for it in desktop.windows(limit=80):
        if it.get("front"):
            front = it.get("title") or ""
    print(f"  用时 {cost:.1f}s，调了 {len(calls)} 次：{calls}")
    print(f"  光标停在 ({cx},{cy})，前台：{front}")
    print("— 它说 —")
    for ln in text.strip().splitlines()[:8]:
        print("  " + ln)

    after = []
    if "click_text" in calls:
        after = calls[calls.index("click_text") + 1:]
    chk("用了 click_text", "click_text" in calls, calls)
    chk("点完之后没再补 screen_shot", "screen_shot" not in after, after)
    chk("光标真停在那个窗口里",
        ox <= cx <= ox + w and oy <= cy <= oy + h, (cx, cy, ox, oy))
    chk("那个窗口被点成了前台", WORD in front, front)
    chk("回答说了结果", any(k in text for k in ("点", "光标", "成功")), text[:100])
    chk("没有报错崩掉", not any("✗" in n for n in notes), notes[:2])

    print(f"\n真机按字点回图 {sum(checks)}/{len(checks)}:",
          "通过" if all(checks) else "失败", f"· {cost:.1f}s")
    try:
        u.DestroyWindow(win)
    except Exception:                        # noqa: BLE001
        pass
    return 0 if all(checks) else 1


if __name__ == "__main__":
    sys.exit(main())
