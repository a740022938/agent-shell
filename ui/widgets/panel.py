"""可折叠面板容器。

以后要加功能面板，只要 new 一个 Panel 塞进去，不用改编排代码。
折叠状态会压到只剩标题条，四个面板才不会把小窗口挤爆。
"""
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget,
)

HEADER_H = 34


class Panel(QFrame):
    toggled = Signal(bool)

    def __init__(self, title: str, content: QWidget, expanded: bool = True,
                 parent=None, max_h: int = 0):
        super().__init__(parent)
        self.setObjectName("panel")
        self._expanded = expanded
        self._max_h = max_h          # 展开时的最高高度，0 表示不限

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self.header = QFrame()
        self.header.setObjectName("panelHeader")
        self.header.setFixedHeight(HEADER_H)
        self.header.setCursor(Qt.PointingHandCursor)
        self.header.mousePressEvent = self._on_header_click

        h = QHBoxLayout(self.header)
        h.setContentsMargins(10, 0, 10, 0)
        h.setSpacing(6)

        self.arrow = QLabel("▾")
        self.arrow.setObjectName("panelArrow")
        self.title = QLabel(title)
        self.title.setObjectName("panelTitle")
        self.badge = QLabel("")
        self.badge.setObjectName("panelBadge")

        h.addWidget(self.arrow)
        h.addWidget(self.title)
        h.addStretch(1)
        h.addWidget(self.badge)
        root.addWidget(self.header)

        self.body = QWidget()
        bl = QVBoxLayout(self.body)
        bl.setContentsMargins(8, 4, 8, 8)
        bl.addWidget(content)
        root.addWidget(self.body, 1)

        self._apply()

    def _on_header_click(self, event):
        self.set_expanded(not self._expanded)

    def set_expanded(self, on: bool) -> None:
        if on == self._expanded:
            return
        self._expanded = on
        self._apply()
        self.toggled.emit(on)

    def is_expanded(self) -> bool:
        return self._expanded

    def set_badge(self, text: str) -> None:
        self.badge.setText(text)

    def _apply(self) -> None:
        self.arrow.setText("▾" if self._expanded else "▸")
        self.body.setVisible(self._expanded)
        if self._expanded:
            low = HEADER_H + 110
            if self._max_h:
                low = min(low, self._max_h)
            self.setMinimumHeight(low)
            self.setMaximumHeight(self._max_h or 16777215)
            self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Expanding)
        else:
            self.setMinimumHeight(HEADER_H)
            self.setMaximumHeight(HEADER_H)
            self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
