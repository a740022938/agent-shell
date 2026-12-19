"""长跑压测靶子（第二版）：一个会自己搬家、自己变大小的窗口。

第一版测出「窗口不动时 716 次全中」。这一版要证伪的是更要命的假设：
**坐标锚在窗口上，不是锚在屏幕上。** 所以靶子每被打中 5 次，就自己随机
挪个位置、改个尺寸——如果流程还次次点中，说明那个假设站得住。

日志 data/stress-move.log，每行 `时间 \t 事件 \t 详情`：
  HIT   被打中（详情是累计次数）
  MOVE  自己搬家（详情是 第几次搬家 x,y 宽x高）

用法：venv\\Scripts\\python.exe scripts\\stress_target.py
"""
import random
import sys
import time
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QLabel, QVBoxLayout, QWidget

ROOT = Path(__file__).resolve().parents[1]
LOG = ROOT / "data" / "stress-move.log"

HOP_EVERY = 5          # 每被打中几次就搬一次家
SIZES = [(400, 300), (500, 350), (600, 400), (700, 450), (800, 500)]


def _w(ev: str, extra: str = "") -> None:
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with LOG.open("a", encoding="utf-8") as f:
        f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')}\t{ev}\t{extra}\n")


class Target(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("压测靶子")
        self.resize(600, 400)
        self.move(1240, 560)
        self.n = 0
        self.hops = 0
        self.lab = QLabel("靶子就绪\n等待第一次点击", self)
        self.lab.setAlignment(Qt.AlignCenter)
        self.lab.setAttribute(Qt.WA_TransparentForMouseEvents)   # 点击直接落到窗口
        self.lab.setStyleSheet("background:#ffffff;color:#111111;"
                               "font-size:36px;font-weight:700;")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.lab)

    def _hop(self) -> None:
        """自己搬个家、换个尺寸，全程限制在屏幕可用区内。"""
        scr = (self.screen() or QApplication.primaryScreen()).availableGeometry()
        w, h = random.choice(SIZES)
        self.resize(w, h)
        maxx = max(scr.left(), scr.right() - w)
        maxy = max(scr.top(), scr.bottom() - h)
        x = random.randint(scr.left(), maxx)
        y = random.randint(scr.top(), maxy)
        self.move(x, y)
        self.hops += 1
        _w("MOVE", f"第{self.hops}次搬家 {x},{y} {w}x{h}")

    def mousePressEvent(self, e):
        self.n += 1
        self.lab.setText(f"被打中 {self.n} 次\n已搬家 {self.hops} 次")
        _w("HIT", str(self.n))
        if self.n % HOP_EVERY == 0:
            self._hop()
        super().mousePressEvent(e)


if __name__ == "__main__":
    app = QApplication(sys.argv)
    w = Target()
    w.show()
    sys.exit(app.exec())
