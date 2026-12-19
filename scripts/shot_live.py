"""跑一轮真实对话，边流式边截图——用来看聊天区在真实数据下的样子。

默认打开思考模式，并故意交给模型一个"必须让你拍板"的任务，
这样截图里能同时看到推理过程和选择卡片（卡片 0.9 秒后自动替你点第一个）。
会话数据写到临时目录，不污染你的历史列表。
"""
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from core import config, events  # noqa: E402
from core.session import Session  # noqa: E402
from ui import i18n, theme  # noqa: E402

TMP = ROOT / "data" / "shot-tmp"
shutil.rmtree(TMP, ignore_errors=True)
config.DATA_DIR = TMP

from ui.main_window import MainWindow  # noqa: E402
from ui.worker import AgentWorker  # noqa: E402

ASK = ("我要清理 D:\\agent-work 里超过 30 天的旧日志。"
       "先别动手：用 ask_user 把「直接删」和「先打包再删」两个选项摆给我选，"
       "选完再继续。")


def main():
    app = QApplication([])
    app.setStyle("Fusion")
    i18n.install(app)

    w = MainWindow()
    w.resize(1240, 780)
    theme.force("dark")
    app.setStyleSheet(theme.qss())
    w.chat.restyle()

    # 打开思考模式，并让控制条跟着变
    w.cfg.setdefault("ui", {})["thinking"] = True
    w.agent.cfg = w.cfg
    w._sync_bar()

    w.agent.session = Session()
    w.agent.add_user(ASK)
    w.chat.append_user(ASK)

    def on_event(ev):
        w._on_event(ev)
        if ev["type"] == events.QUESTION:
            pick = ((ev.get("options") or [{}])[0]).get("label", "")
            QTimer.singleShot(900, lambda: auto_pick(ev.get("call_id"), pick))

    def auto_pick(call_id, label):
        card = w.chat._cards.get(call_id)
        if card is not None:
            card._on_click(label)

    w.worker = AgentWorker(w.agent, w)
    w.agent.emit = w.worker.event.emit
    w.worker.event.connect(on_event)
    w.worker.finished.connect(lambda: QTimer.singleShot(1500, snap))
    w.worker.start()

    w.show()
    QTimer.singleShot(150000, app.quit)
    app.exec()


def snap():
    out = ROOT / "shot-live.png"
    QApplication.instance().activeWindow().grab().save(str(out))
    print("saved", out)


if __name__ == "__main__":
    main()
    shutil.rmtree(TMP, ignore_errors=True)
