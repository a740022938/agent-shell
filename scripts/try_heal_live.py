"""演示：流程点空了，自己按文字找回来。

造一个白底黑大字的小窗，存一份「坐标故意写错」的流程，跑给你看报告长什么样。
不碰你的记事本、不乱点别的地方——全程只在这个自造窗口上。

跑法：venv\\Scripts\\python.exe scripts\try_heal_live.py
"""
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel, QWidget  # noqa: E402

from core import desktop, flows  # noqa: E402

BENCH = "自愈演示窗"
app = QApplication([])


class Win(QWidget):
    def __init__(self):
        super().__init__()
        self.hits = 0
        self.setWindowTitle(BENCH)
        self.resize(660, 440)
        self.setStyleSheet("background:#ffffff;")

        class Hit(QLabel):
            # 只有真正点在字上才计数——点空白不算，否则演示等于自欺
            def mousePressEvent(inner, e):
                self.hits += 1

        self.lab = Hit("确认提交", self)
        self.lab.setStyleSheet(
            "background:#ffffff; color:#000000; font-size:30pt; font-weight:bold;")
        self.lab.setAlignment(Qt.AlignCenter)
        # 故意不放正中间：好让演示里的错坐标点空
        self.lab.setGeometry(230, 300, 300, 100)


win = Win()
win.show()
app.processEvents()
time.sleep(0.9)

d = desktop.find_window(BENCH)
if not d:
    print("演示窗没起来，退出")
    sys.exit(1)
desktop.focus(d["hwnd"])
time.sleep(0.3)

tmp_dir = ROOT / "data" / "flows"
saved = flows.DIR
flows.DIR = tmp_dir

print("=" * 60)
print("① 存流程时，它自己记下「这步点的是什么字」")
# dy 用 370：那个点在字的框里（窗口 rect 含标题栏，客户区 y=300 在图里约 331）
steps = [{"do": "click", "window": BENCH, "dx": 380, "dy": 370}]
n = flows.enrich_labels(steps)
label = steps[0].get("label")
print(f"   补了 {n} 处 label：{label!r}")
print("=" * 60)

print("② 把坐标故意写成「窗口外面」，跑一遍")
flows.save("演示-点空了", [
    {"do": "expect_window", "window": BENCH},
    # -400 明确落在窗口外：老代码会点到别的窗口上还说成功
    {"do": "click", "window": BENCH, "dx": -400, "dy": 370,
     "label": label or "确认提交"},
], "演示窗口缩小后按字找回来")
before = win.hits
rep = flows.run("演示-点空了")
for _ in range(6):
    app.processEvents()
    time.sleep(0.06)
print(rep)
print("-" * 60)
print(f"窗口收到的点击：{before} → {win.hits}")
print("=" * 60)

print("③ 什么都不给（没有 label），救不回来时给现场图")
flows.save("演示-救不回来", [
    {"do": "click", "window": BENCH, "dx": 9999, "dy": 9999},
], "故意越界，演示现场图")
print(flows.run("演示-救不回来"))
print("=" * 60)

flows.delete("演示-点空了")
flows.delete("演示-救不回来")
flows.DIR = saved
win.close()

ok = win.hits > before
print("结论：" + ("自愈成功，按钮真的被点到了" if ok else "没点到，需要排查"))
sys.exit(0 if ok else 1)
