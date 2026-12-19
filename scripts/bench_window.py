"""看图验收用的那个窗口：白底、大黑字、被点中就往文件里记一笔。

单独一个进程起，是因为验收脚本要在同进程里跑 Agent（同步阻塞），
窗口留在同一个进程里就没人处理鼠标消息了——那就变成「看着点中了、其实没中」。

跑法（一般由 try_see_live.py 拉起来，不用手动开）：
    python bench_window.py --title 看图测试台 --text 目标按钮 --out D:\\tmp\\hit.txt --secs 240
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--title", default="看图测试台")
    ap.add_argument("--text", default="目标按钮")
    ap.add_argument("--out", default="")
    ap.add_argument("--secs", type=int, default=180, help="最多活多少秒，到点自己退")
    ap.add_argument("--top", action="store_true", help="钉在最前面（验收时防止被终端挡住）")
    a = ap.parse_args()

    from PySide6.QtCore import Qt, QTimer
    from PySide6.QtWidgets import QApplication, QLabel, QWidget

    app = QApplication(sys.argv)

    class Bench(QWidget):
        def __init__(self):
            super().__init__()
            self.hits = 0
            flags = Qt.Window
            if a.top:
                flags |= Qt.WindowStaysOnTopHint
            self.setWindowFlags(flags)
            self.setWindowTitle(a.title)
            self.resize(660, 420)
            self.setStyleSheet("background:#ffffff;")
            self.lab = QLabel(a.text, self)
            self.lab.setStyleSheet("background:#ffffff;color:#000000;"
                                   "font-size:30pt;font-weight:bold;")
            self.lab.setAlignment(Qt.AlignCenter)
            self.lab.setGeometry(180, 280, 300, 100)

        def mousePressEvent(self, e):
            self.hits += 1
            if a.out:
                try:
                    Path(a.out).write_text(str(self.hits), encoding="utf-8")
                except OSError:
                    pass

    w = Bench()
    w.move(420, 260)
    w.show()
    w.raise_()
    w.activateWindow()
    QTimer.singleShot(max(5, a.secs) * 1000, app.quit)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
