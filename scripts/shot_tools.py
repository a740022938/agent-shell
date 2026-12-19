"""单独把「工具」面板完整拍一张（展开所有内置组，MCP 折叠），用来看中文名。"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from ui import theme  # noqa: E402
from ui.main_window import MainWindow  # noqa: E402

app = QApplication([])
app.setStyle("Fusion")
theme.force("dark")
app.setStyleSheet(theme.qss())
w = MainWindow()
w.resize(1240, 780)
w.show()


def shoot():
    for gname, (head, _names) in w.tools_list._heads.items():
        head.setChecked(not gname.startswith("mcp:"))
    app.processEvents()
    img = w.tools_list.grab()
    out = ROOT / "shot-tools.png"
    img.save(str(out))
    print("saved", out, img.width(), "x", img.height())
    app.quit()


QTimer.singleShot(600, shoot)
app.exec()
