"""点 X 关闭的三选确认：退出程序 / 系统托盘 / 取消。

只考能断言的分支：
1. 窗口没对用户可见（回归测试构造后不 show）不弹确认，直接走收口；
2. 可见且有托盘时，按桩掉的选择分流：取消 → 忽略事件、不退出；
   托盘 → 藏窗口；退出 → 置 _quitting 走收口。
模态框本身不在这里真弹（offscreen + 桩掉 _ask_close_choice）。
"""
import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6.QtGui import QCloseEvent                      # noqa: E402
from PySide6.QtWidgets import QApplication                 # noqa: E402

from core import config, searxng                              # noqa: E402
searxng.stop = lambda cfg=None: None                          # 桩掉，收口别真扫进程杀 searxng

_tmp = Path(tempfile.mkdtemp(prefix="agent-close-"))
config.CONFIG_FILE = _tmp / "config.json"
config.DATA_DIR = _tmp / "data"

from ui.main_window import MainWindow                       # noqa: E402

PASS = FAIL = 0


class _FakeTray:
    def __init__(self):
        self.hidden = False

    def hide(self):
        self.hidden = True


def ok(cond, what):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ok   {what}")
    else:
        FAIL += 1
        print(f"  FAIL {what}")


def _bare_window():
    """建窗并把收口依赖桩空，避免真停线程 / 存盘。"""
    w = MainWindow()
    w.scheduler = None
    w.mcp = None
    w.phone_server = None
    w.worker = None
    w.auto_worker = None
    w._width_timer = None
    w._remember_width = lambda: None
    w._save_session = lambda: None
    return w


def main() -> int:
    app = QApplication.instance() or QApplication([])          # noqa: F841

    print("— 未可见：不弹确认 —")
    w = _bare_window()
    ok(w._close_confirmable() is False, "没 show 且无托盘，不弹三选")
    w.tray = _FakeTray()
    ok(w._close_confirmable() is False, "有托盘但窗口不可见，仍不弹")

    print("— 取消：忽略事件、不退出 —")
    w.show()
    ok(w._close_confirmable() is True, "可见 + 有托盘，弹三选")
    w._ask_close_choice = lambda: "cancel"
    ev = QCloseEvent()
    w.closeEvent(ev)
    ok(not ev.isAccepted(), "取消 → 事件被忽略")
    ok(not getattr(w, "_quitting", False), "取消 → 不置退出标记")
    ok(not w.isHidden(), "取消 → 窗口还在")

    print("— 系统托盘：藏窗口、不退出 —")
    w._ask_close_choice = lambda: "tray"
    ev = QCloseEvent()
    w.closeEvent(ev)
    ok(not ev.isAccepted(), "托盘 → 事件被忽略")
    ok(not getattr(w, "_quitting", False), "托盘 → 不置退出标记")
    ok(w.isHidden(), "托盘 → 窗口藏起来")

    print("— 退出程序：置 _quitting 走收口 —")
    w.show()                                       # 上一分支藏了窗，恢复可见
    w._ask_close_choice = lambda: "quit"
    ev = QCloseEvent()
    w.closeEvent(ev)
    ok(getattr(w, "_quitting", False) is True, "退出 → 置退出标记")
    ok(ev.isAccepted(), "退出 → 事件被接受（窗口真正关）")

    print(f"\n关闭三选测试 {PASS}/{PASS + FAIL}" + ("" if not FAIL else f"，失败 {FAIL}"))
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
