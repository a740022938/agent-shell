"""自治任务后台线程：循环推进 runtime 状态机，事件经 Signal 排队回主线程。

规则和 AgentWorker 一致：子线程只发事件，绝不动控件。
遇到 `awaiting`（等用户确认验收标准）就退出循环暂停——不挂起线程干等；
主线程确认后再重启本线程。终态同样退出。
"""
from PySide6.QtCore import QThread, Signal

from core.autonomous import task as taskmod


class AutonomousWorker(QThread):
    event = Signal(dict)
    finished_task = Signal(str)

    def __init__(self, runtime, parent=None):
        super().__init__(parent)
        self.runtime = runtime

    def run(self) -> None:
        try:
            while True:
                t = self.runtime.task
                if not t or t["state"] in taskmod.TERMINAL:
                    break
                if t["state"] == taskmod.AWAITING:
                    break
                self.runtime.advance()
                t = self.runtime.task
                if t["state"] in taskmod.TERMINAL or t["state"] == taskmod.AWAITING:
                    break
                self.msleep(int(self.runtime.pause_seconds * 1000))
        except Exception as e:  # 兜底，避免线程静默死掉
            self.event.emit({"type": "error", "message": f"自治线程异常：{e}"})
        finally:
            if self.runtime.task:
                self.finished_task.emit(self.runtime.task["id"])

    def request_stop(self) -> None:
        self.runtime.stop()
