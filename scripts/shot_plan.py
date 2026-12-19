"""真实跑一个三步任务，截图看「计划」面板自己长出来的样子。

只读操作（列目录 + 数行数），不会改你的文件。会话写临时目录，跑完删。
"""
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from core import config  # noqa: E402
from core.session import Session  # noqa: E402
from ui import i18n, theme  # noqa: E402

TMP = ROOT / "data" / "shot-tmp"
shutil.rmtree(TMP, ignore_errors=True)
config.DATA_DIR = TMP

from ui.main_window import MainWindow  # noqa: E402
from ui.worker import AgentWorker  # noqa: E402

ASK = ("三步走：① 列出 D:\\agent-work 里有哪些文件；"
       "② 统计每个 .txt 文件各多少行；③ 用一句话汇总。")


def main():
    app = QApplication([])
    app.setStyle("Fusion")
    i18n.install(app)

    w = MainWindow()
    w.resize(1240, 780)
    theme.force("dark")
    app.setStyleSheet(theme.qss())
    w.chat.restyle()

    w.agent.session = Session()
    w.agent.add_user(ASK)
    w.chat.append_user(ASK)

    w.worker = AgentWorker(w.agent, w)
    w.agent.emit = w.worker.event.emit
    w.worker.event.connect(w._on_event)
    w.worker.finished.connect(lambda: QTimer.singleShot(1800, snap))
    w.worker.start()

    w.show()
    QTimer.singleShot(150000, app.quit)
    app.exec()


def snap():
    out = ROOT / "shot-plan.png"
    QApplication.instance().activeWindow().grab().save(str(out))
    print("saved", out)


if __name__ == "__main__":
    main()
    shutil.rmtree(TMP, ignore_errors=True)
