"""后台线程：Agent 在子线程跑，事件经 Signal 排队回主线程。

规则：子线程只发事件，绝不动任何控件。
"""
from PySide6.QtCore import QThread, Signal


class AgentWorker(QThread):
    event = Signal(dict)

    def __init__(self, agent, parent=None):
        super().__init__(parent)
        self.agent = agent

    def run(self) -> None:
        try:
            self.agent.run()
        except Exception as e:  # 兜底，避免线程静默死掉
            self.event.emit({"type": "error", "message": f"线程内部异常：{e}"})
