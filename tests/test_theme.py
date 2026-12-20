"""深浅外观：能随时切，而且切了要记住。

这件事的坑不在"能不能变颜色"，在**两件事必须分开存**：
当前是哪套（_scheme）和用户选了哪个（_pref）。只存前者的话，
系统一换主题，用户按住的深色就被冲掉了——而他锁深色恰恰是不想被系统改。

验四件：
1. 锁定深色时，系统给浅色也不动。
2. 回到"跟随系统"才重新问系统。
3. 存进 ui.theme，下次启动照这个来。
4. 两套 QSS 真的长得不一样（不然切了个寂寞）。

跑法：venv\\Scripts\\python.exe tests\\test_theme.py
"""
from __future__ import annotations

import os
import sys
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtWidgets import QApplication          # noqa: E402

from ui import theme                                 # noqa: E402

PASS = FAIL = 0


def ok(cond, what: str) -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ok   {what}")
    else:
        FAIL += 1
        print(f"  FAIL {what}")


def main() -> int:
    app = QApplication.instance() or QApplication([])      # noqa: F841

    print("— 偏好和当前配色是两件事 —")
    theme.set_pref("dark")
    ok(theme.pref() == "dark", "记住了用户选的是深色")
    with mock.patch("ui.theme.detect", lambda _a: "light"):
        got = theme.apply(app)
    ok(got == "dark", "系统说是浅色也不动：用户按住的深色优先")
    ok(theme.scheme() == "dark", "当前配色跟着变")
    ok(not theme.follow_system(), "不跟随系统")

    theme.set_pref("light")
    with mock.patch("ui.theme.detect", lambda _a: "dark"):
        ok(theme.apply(app) == "light", "反过来也一样：锁了浅色就不被深色带走")

    print("— 跟随系统才去问系统 —")
    theme.set_pref("auto")
    ok(theme.follow_system(), "auto 就是跟随")
    with mock.patch("ui.theme.detect", lambda _a: "dark"):
        ok(theme.apply(app) == "dark", "系统深色 → 界面深色")
    with mock.patch("ui.theme.detect", lambda _a: "light"):
        ok(theme.apply(app) == "light", "系统换浅色 → 界面跟着换")

    print("— 不认识的偏好别乱猜 —")
    theme.set_pref("紫罗兰")
    ok(theme.pref() == "auto", "认不出来就当跟随系统，不静默锁住某套")
    theme.set_pref(None)
    ok(theme.pref() == "auto", "None 也一样")

    print("— 两套 QSS 真不一样 —")
    theme.set_pref("dark")
    with mock.patch("ui.theme.detect", lambda _a: "dark"):
        theme.apply(app)
    dark_qss = theme.qss()
    dark_bg = theme.colors()["bg"]
    theme.set_pref("light")
    with mock.patch("ui.theme.detect", lambda _a: "light"):
        theme.apply(app)
    light_qss = theme.qss()
    light_bg = theme.colors()["bg"]
    ok(dark_qss != light_qss, "两套配色出来的样式表不是同一份")
    ok(dark_bg != light_bg, "底色确实不同")
    ok(f"background:{dark_bg}" in dark_qss, "样式表里用的是深色那套底色")
    ok(f"background:{light_bg}" in light_qss, "浅色那套也一样")

    print("— 界面上切一下，存进配置 —")
    from ui.main_window import MainWindow
    w = MainWindow()
    saved = {}
    with mock.patch("ui.main_window.config.save", lambda cfg: saved.update(cfg)), \
            mock.patch("ui.main_window.theme.detect", lambda _a: "dark"):
        w._pick_theme("light")
        ok(theme.scheme() == "light", "点完立刻变浅色，不用重启")
        ok((w.cfg.get("ui") or {}).get("theme") == "light", "写进了 ui.theme")
        ok(saved.get("ui", {}).get("theme") == "light", "并且落了盘")
        w._pick_theme("auto")
        ok(theme.pref() == "auto", "切回跟随系统")
        ok(theme.scheme() == "dark", "跟随的那次用的是系统给的深色")
        # 块里已经切过两轮、save 全程被拦下 —— 测试不许改用户真配置


    print("— 系统换主题时不打断锁定的用户 —")
    w.setUpdatesEnabled(True)
    with mock.patch.object(w, "_repaint_theme") as repaint:
        theme.set_pref("dark")
        w._on_scheme_changed()
        ok(not repaint.called, "锁了深色，系统换主题不该触发重刷")
        theme.set_pref("auto")
        w._on_scheme_changed()
        ok(repaint.called, "跟随系统时才重刷")
    theme.set_pref("auto")

    print(f"\n外观测试 {PASS + FAIL}/{PASS + FAIL}，通过 {PASS}，失败 {FAIL}")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
