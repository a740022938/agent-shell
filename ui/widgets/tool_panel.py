"""工具流水面板：按 call_id 精确配对「调用」与「返回」，避免同名工具串卡。"""
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QLabel, QScrollArea, QVBoxLayout, QWidget

from .tool_card import ToolCard
from ui import theme


class ToolPanel(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)

        holder = QWidget()
        self.cards_layout = QVBoxLayout(holder)
        self.cards_layout.setContentsMargins(0, 0, 0, 0)
        self.cards_layout.setSpacing(6)

        self.empty = QLabel("还没有调用工具")
        self.cards_layout.addWidget(self.empty)
        self.cards_layout.addStretch(1)

        self.scroll.setWidget(holder)
        outer.addWidget(self.scroll)

        self._cards = {}
        self.restyle()

    def add_call(self, name: str, args: dict, call_id: str) -> None:
        self.empty.setVisible(False)
        card = ToolCard(name, args, call_id)
        self.cards_layout.insertWidget(self.cards_layout.count() - 1, card)
        self._cards[call_id] = card
        QTimer.singleShot(0, self._scroll_bottom)

    def finish(self, call_id: str, ok: bool, output: str, elapsed: float) -> None:
        card = self._cards.get(call_id)
        if card:
            card.finish(ok, output, elapsed)

    def reset(self) -> None:
        for card in self._cards.values():
            card.setParent(None)
            card.deleteLater()
        self._cards.clear()
        self.empty.setVisible(True)

    def restyle(self) -> None:
        c = theme.colors()
        self.empty.setStyleSheet(
            f"color:{c['empty']}; font-size:12px; padding:8px 2px;"
        )
        for card in self._cards.values():
            card.restyle()

    def _scroll_bottom(self) -> None:
        sb = self.scroll.verticalScrollBar()
        sb.setValue(sb.maximum())
