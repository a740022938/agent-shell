"""单条工具调用卡片：一行摘要 + 点击展开完整入参与返回。

所有颜色取自调色板，切换系统主题时通过 restyle() 重放一次即可。
"""
import json

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QVBoxLayout

from ui import theme


class ToolCard(QFrame):
    def __init__(self, name: str, args: dict, call_id: str = "", parent=None):
        super().__init__(parent)
        self.setObjectName("toolCard")
        self.call_id = call_id
        self.setCursor(Qt.PointingHandCursor)
        self._expanded = False
        self._state = None      # (ok, output, elapsed)

        root = QVBoxLayout(self)
        root.setContentsMargins(10, 8, 10, 8)
        root.setSpacing(4)

        head = QHBoxLayout()
        head.setSpacing(8)
        self.dot = QLabel("●")
        self.dot.setFixedWidth(12)

        self.title = QLabel(name)
        self.title.setStyleSheet("font-weight:600;")

        self.meta = QLabel("运行中…")

        head.addWidget(self.dot)
        head.addWidget(self.title)
        head.addStretch(1)
        head.addWidget(self.meta)
        root.addLayout(head)

        line = json.dumps(args or {}, ensure_ascii=False)
        if len(line) > 80:
            line = line[:80] + "…"
        self.args_label = QLabel(line)
        self.args_label.setStyleSheet("font-size:12px;")
        self.args_label.setWordWrap(True)
        root.addWidget(self.args_label)

        self.body = QLabel("")
        self.body.setWordWrap(True)
        self.body.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.body.setVisible(False)
        root.addWidget(self.body)

        self.restyle()

    def mousePressEvent(self, event):
        self._expanded = not self._expanded
        self.body.setVisible(self._expanded)
        super().mousePressEvent(event)

    def finish(self, ok: bool, output: str, elapsed: float):
        self._state = (ok, output, elapsed)
        self._paint()

    def restyle(self) -> None:
        c = theme.colors()
        self.dot.setStyleSheet(f"color:{c['dot_idle']}; font-size:14px;")
        self.title.setStyleSheet(f"font-weight:600; color:{c['fg']};")
        self.meta.setStyleSheet(f"color:{c['muted']}; font-size:12px;")
        self.args_label.setStyleSheet(f"color:{c['args']}; font-size:12px;")
        if self._state:
            self._paint()
        else:
            self.body.setStyleSheet("")

    def _paint(self) -> None:
        c = theme.colors()
        ok, output, elapsed = self._state

        self.dot.setStyleSheet(
            f"color:{c['ok'] if ok else c['err']}; font-size:14px;"
        )
        self.meta.setText(
            f"{elapsed:.2f}s" if elapsed < 60 else f"{elapsed / 60:.1f}min"
        )
        text = output if output.strip() else "（无输出）"
        if len(text) > 4000:
            text = text[:4000] + "\n…（已截断）"
        self.body.setText(text)
        bg, fg = (c["ok_bg"], c["ok_fg"]) if ok else (c["err_bg"], c["err_fg"])
        self.body.setStyleSheet(
            f"color:{fg}; background:{bg}; border-radius:6px; padding:8px;"
            "font-family:Consolas,'Cascadia Mono'; font-size:12px;"
        )
