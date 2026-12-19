"""A/B 实验：程序化点击（InvokePattern）到底会不会抢前台。

50 次长跑时发现前台一直停在「计算器」上，这跟「不抢前台」的说法冲突。
要分清是哪一种：
  A. 每次 Invoke 都把窗口提到前台 → 后台任务的用户会被反复打断
  B. 只在第一次/某些情况下抢 → 影响小，但话要说准

做法：每轮先把记事本顶到前台，再发一次程序化点击，看前台变没变。
最后拿鼠标点击做对照（它一定会抢）。
"""
from __future__ import annotations

import ctypes
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import desktop, uia                        # noqa: E402

_u32 = ctypes.windll.user32
_u32.GetForegroundWindow.restype = ctypes.c_void_p


def fg() -> str:
    try:
        h = _u32.GetForegroundWindow()
        return desktop.title_of(int(h)) if h else "(空)"
    except Exception:                                # noqa: BLE001
        return "(取不到)"


def main() -> int:
    note = desktop.find_window("记事本")
    print(f"记事本在：{bool(note)}")
    if not note:
        print("没有记事本当「别的窗口」，结论不成立。")
        return 1

    print("\n轮  Invoke 前         Invoke 后         结论")
    grabs = 0
    for i in range(1, 6):
        desktop.focus(note["hwnd"])
        time.sleep(0.5)
        a = fg()
        ok, say, _pt = uia.click("计算器", "清除")
        time.sleep(0.6)
        b = fg()
        if a != b:
            grabs += 1
        verdict = "抢了" if a != b else "没抢"
        print(f" {i}  {a[:14]:<14}  {b[:14]:<14}  {verdict}  | {say}")

    print(f"\nInvoke 共抢 {grabs}/5 次")

    print("\n— 对照：鼠标点击 —")
    desktop.focus(note["hwnd"])
    time.sleep(0.5)
    a = fg()
    it = uia.find("计算器", "七")
    hw = desktop.find_window("计算器")
    desktop.focus(hw["hwnd"])                       # 鼠标点必须先把窗口抬起来
    time.sleep(0.3)
    desktop.click(it["x"] + it["w"] // 2, it["y"] + it["h"] // 2)
    time.sleep(0.6)
    print(f"  点之前 {a[:14]} → 点之后 {fg()[:14]}（鼠标这条路注定要抢）")

    if grabs == 0:
        print("\n结论：程序化点击确实不抢前台。")
    elif grabs == 5:
        print("\n结论：每次程序化点击都会抢前台——「不打扰」这句不能这么说。")
    else:
        print(f"\n结论：时抢时不抢（{grabs}/5），不稳定，不能当保证。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
