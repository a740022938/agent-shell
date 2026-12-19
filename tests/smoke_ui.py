"""无头冒烟：工具加载 + 窗口构建。不弹窗、不影响桌面。"""
import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import config, tools  # noqa: E402

cfg = config.load()
tools.configure(cfg)
errs = tools.load_all()

print("工具:", [t["function"]["name"] for t in tools.schemas()])
print("分组:", tools.groups())
print("加载错误:", {k: v for k, v in errs.items() if v} or "无")

from PySide6.QtCore import QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from ui.main_window import MainWindow  # noqa: E402

app = QApplication([])
w = MainWindow()
w.show()
QTimer.singleShot(700, app.quit)
app.exec()
print("UI OK")
