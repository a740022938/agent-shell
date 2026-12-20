"""右栏宽度记得住（第八十一刀）。

用户口径：「右边可以默认宽度也可以鼠标自由大小」——拖完之后，下次开窗还该是他拖的那个宽度，
而不是每次都弹回 380 让他重拖一遍。

这里盯五件事：
1. 没配过 → 380
2. 拖完 → 写进配置（`ui.right_width`），且只写右栏那一格
3. 再开一个窗口 → 恢复成他拖的宽度
4. 拖成 0 也记住（「我把右栏收了」是个决定），但出产物时仍会自动补宽且**不**改这个决定
5. 配置里是脏值（"abc"/负数/超大）→ 回落默认，不炸

跑法：venv\\Scripts\\python.exe tests\\test_rightwidth.py
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")      # 不弹窗

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core import config                                        # noqa: E402

PASS = FAIL = 0


def ok(cond, what: str) -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ok   {what}")
    else:
        FAIL += 1
        print(f"  FAIL {what}")


TMP = Path(tempfile.mkdtemp(prefix="rightwidth-test-"))
REAL = (config.CONFIG_DIR, config.CONFIG_FILE, config.DATA_DIR)
config.CONFIG_DIR = TMP
config.CONFIG_FILE = TMP / "config.json"
config.DATA_DIR = TMP / "data"

from PySide6.QtCore import Qt                                        # noqa: E402
from PySide6.QtWidgets import QApplication                           # noqa: E402
from ui.main_window import (MIN_CENTER_W, MAX_W, RIGHT_W, MainWindow)  # noqa: E402

app = QApplication.instance() or QApplication([])


def saved_width():
    try:
        d = json.loads(config.CONFIG_FILE.read_text(encoding="utf-8"))
    except OSError:
        return None                      # 还没有配置文件
    except ValueError:
        return "（坏的 json）"
    return (d.get("ui") or {}).get("right_width")


def open_win(write=None):
    if write is not None:
        config.CONFIG_FILE.write_text(json.dumps(write, ensure_ascii=False), encoding="utf-8")
    w = MainWindow()
    w.resize(1280, 900)
    w.show()
    app.processEvents()
    return w


print("\n[1] 没配过：默认 380")
w = open_win()
sizes = w.split.sizes()
ok(abs(sizes[2] - RIGHT_W) <= 2, f"右栏 380，实际 {sizes}")
ok(sum(sizes[:2]) > sizes[2], "对话区仍然占大头")
ok(saved_width() is None, f"没拖过就不该动配置，实际 {saved_width()}")

print("\n[2] 对话区有底线，右栏才拖得宽（原来会被内容的 minimumSizeHint 顶住）")
w.split.setSizes([190, 320, 700])
app.processEvents()
ok(w.split.sizes()[2] == 700, f"右栏能拖到 700，实际 {w.split.sizes()}")
ok(w.split.sizes()[1] >= 320, f"对话区守住 320，实际 {w.split.sizes()[1]}")

print("\n[3] 拖完写进配置")
w.split.setSizes([190, 700, 460])
app.processEvents()
want = w.split.sizes()[2]
w._remember_width()
ok(saved_width() == want, f"记成 {want}，实际 {saved_width()}")
w._remember_width()
ok(saved_width() == want, "再调一次不重复写、也不变错")

print("\n[4] 再开一个窗口：恢复成他拖的宽度")
w2 = open_win()
ok(abs(w2.split.sizes()[2] - want) <= 2, f"新窗口右栏还是 {want}，实际 {w2.split.sizes()}")
w2.close()
app.processEvents()

print("\n[5] 拖成 0 也记住，但出产物自动补宽不改这个决定")
w.split.setSizes([190, 1000, 0])
app.processEvents()
w._remember_width()
ok(saved_width() == 0, f"0 也是决定，记下来，实际 {saved_width()}")
w._preview_artifact(str(ROOT / "app.py"), "app.py", 0, "file", auto=True)
app.processEvents()
ok(w.split.sizes()[2] >= 200, f"出产物时自己补宽了，实际 {w.split.sizes()}")
ok(saved_width() == 0, "补宽是这一下被抢着用，不写进配置")
w._remember_width()
ok(saved_width() != 0, "他真拖宽了，才记新的（这里就是被补出来的宽度）")

print("\n[6] 脏值一律回落，不炸")
for bad in ("abc", -50, 5000, None):
    w3 = open_win(write={"ui": {"right_width": bad}})
    got = w3.split.sizes()[2]
    ok(0 <= got <= MAX_W, f"right_width={bad!r} → 右栏 {got}（在 0…{MAX_W} 内）")
    w3.close()
    app.processEvents()

print("\n[7] 拖到时序上的两个入口都接上了")
w4 = open_win(write={})
ok(w4._width_timer.interval() == 400, "拖动有个 400ms 的静默窗口，不是每像素写一次盘")
w4.split.setSizes([190, 700, 300])
w4.split.splitterMoved.emit(1, 1)
ok(w4._width_timer.isActive(), "拖完 → 计时器起来准备落盘")
w4.close()                                  # 关窗应当把它落下去，别等计时器
ok(saved_width() == 300, f"关窗时补落了一次，实际 {saved_width()}")
app.processEvents()

print("\n[8] 双击把手：回默认 380（收着时也拉出来），并记进配置")
from PySide6.QtCore import Qt                          # noqa: E402
from PySide6.QtTest import QTest                       # noqa: E402

w5 = open_win(write={})
ok(w5._right_handle.toolTip().startswith("双击"), "把手上写了怎么办")
w5.split.setSizes([190, 320, 720])
app.processEvents()
QTest.mouseDClick(w5._right_handle, Qt.LeftButton)
app.processEvents()
ok(abs(w5.split.sizes()[2] - RIGHT_W) <= 2, f"拖到 720 后双击回 380，实际 {w5.split.sizes()}")
ok(saved_width() == RIGHT_W, f"这是他的动作，要记下来，实际 {saved_width()}")

w5.split.setSizes([190, 1054, 0])
app.processEvents()
QTest.mouseDClick(w5._right_handle, Qt.LeftButton)
app.processEvents()
ok(abs(w5.split.sizes()[2] - RIGHT_W) <= 2, f"收着的时候双击能拉出来，实际 {w5.split.sizes()}")
ok(w5.split.sizes()[1] >= MIN_CENTER_W, "对话区底线照样守住")
w5.close()
app.processEvents()

config.CONFIG_DIR, config.CONFIG_FILE, config.DATA_DIR = REAL
print(f"\n{PASS}/{PASS + FAIL} 通过，{FAIL} 失败")
shutil.rmtree(TMP, ignore_errors=True)
sys.exit(1 if FAIL else 0)
