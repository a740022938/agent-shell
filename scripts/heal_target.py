"""自愈压测靶子：按钮会跑，窗口空白处会记账。

要证伪的假设是「click 点出去了 = 点中了」。
窗口里只有一个按钮「确认提交」，被打中一次就随机换个位置。
流程里 dx/dy 是死的，所以按钮一跑，下一个点必然落在空白处。

于是账本会分成两种行：
  HIT   真的点在按钮上
  MISS  点在窗口空白处（鼠标确实发出去了，但什么都没点到）

如果流程报「全成」而账本只有 MISS，就说明它在瞎报成功。

用法：venv\\Scripts\\python.exe scripts\\heal_target.py
"""
import random
import sys
import time
from pathlib import Path

from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QWidget

ROOT = Path(__file__).resolve().parents[1]
LOG = ROOT / "data" / "heal-target.log"

BW, BH = 200, 80          # 按钮大小


def _w(ev: str, extra: str = "") -> None:
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with LOG.open("a", encoding="utf-8") as f:
        f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')}\t{ev}\t{extra}\n")


class Target(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("自愈靶子")
        self.resize(600, 400)
        self.move(900, 300)
        self.n = 0
        self.miss = 0

        self.tip = QLabel("点「确认提交」", self)
        self.tip.setStyleSheet("color:#666;font-size:16px;")
        self.tip.move(16, 10)

        self.btn = QPushButton("确认提交", self)
        self.btn.resize(BW, BH)
        self.btn.move(200, 160)          # 客户区中心；全局约 (300, 250)
        self.btn.setStyleSheet("font-size:26px;font-weight:700;")
        self.btn.clicked.connect(self._hit)

    def _hop_btn(self) -> None:
        """把按钮挪到客户区里另一个地方（留边距，保证完全在窗内）。"""
        w, h = self.width(), self.height()
        x = random.randint(10, max(10, w - BW - 10))
        y = random.randint(10, max(10, h - BH - 10))
        self.btn.move(x, y)

    def _hit(self):
        self.n += 1
        _w("HIT", f"{self.n} @btn={self.btn.x()},{self.btn.y()}")
        self._hop_btn()

    def mousePressEvent(self, e):
        self.miss += 1
        _w("MISS", f"{self.miss} @click={e.position().toPoint().x()},{e.position().toPoint().y()}")
        super().mousePressEvent(e)


if __name__ == "__main__":
    app = QApplication(sys.argv)
    w = Target()
    w.show()
    sys.exit(app.exec())
