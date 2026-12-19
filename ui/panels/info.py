"""运行信息面板：一眼看到「现在连的是谁、在哪干活、跑了多少」。"""
from PySide6.QtWidgets import QFormLayout, QLabel, QVBoxLayout, QWidget

FIELDS = ("模型", "服务端", "工作目录", "认字", "消息", "Token", "上下文", "工具", "任务", "配色")


class InfoPanel(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        v = QVBoxLayout(self)
        v.setContentsMargins(2, 2, 2, 2)

        form = QFormLayout()
        form.setContentsMargins(0, 0, 0, 0)
        form.setHorizontalSpacing(10)
        form.setVerticalSpacing(6)

        self._vals = {}
        for key in FIELDS:
            lb = QLabel("-")
            lb.setObjectName("muted")
            lb.setWordWrap(True)
            form.addRow(key, lb)
            self._vals[key] = lb

        v.addLayout(form)
        v.addStretch(1)

    def update_info(self, data: dict) -> None:
        for k, val in data.items():
            lb = self._vals.get(k)
            if lb is not None:
                lb.setText(str(val))
