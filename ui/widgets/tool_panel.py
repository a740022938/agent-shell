"""工具流水面板：按 call_id 精确配对「调用」与「返回」，避免同名工具串卡。"""
from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import QLabel, QScrollArea, QVBoxLayout, QWidget

from .tool_card import ToolCard
from ui import theme

# 这张流水最多占多高：再多就在自家滚动条里滚。
# 它是「回头对账」用的台账，不是主舞台——主舞台是对话里那条内联时间线。
MAX_BODY_H = 260
EMPTY_BODY_H = 34


class ToolPanel(QWidget):
    # 有卡 / 没卡变了：外面拿这个让面板高度跟着呼吸（空的时候只留一行）
    content_changed = Signal(bool)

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
        self.content_changed.emit(True)

    def finish(self, call_id: str, ok: bool, output: str, elapsed: float) -> None:
        card = self._cards.get(call_id)
        if card:
            card.finish(ok, output, elapsed)
            self.content_changed.emit(True)      # 卡片长高了，外面重量一次

    def reset(self) -> None:
        for card in self._cards.values():
            card.setParent(None)
            card.deleteLater()
        self._cards.clear()
        self.empty.setVisible(True)
        self.content_changed.emit(False)

    def body_height(self) -> int:
        """这张流水想要多高：一张卡都没就一行，有卡按张数长，封顶 MAX_BODY_H。

        数的是「真实需要」而不是「可用空间」——面板据此定高，空白就不会
        摊在谁都不看的地方。卡片排过版就量实高（返回值多一行，卡片就高一截），
        还没排过量估价：少算的那一截会让最后一张卡被切掉半行。
        """
        if not self._cards:
            return EMPTY_BODY_H
        h = 0
        for card in self._cards.values():
            real = card.height()
            # 40~200 之外都当「没排过版」：还没显示的控件 height() 会给一个
            # 默认的大数（实测 254），照它算，一张卡就把面板顶到封顶。
            if not 40 < real < 200:
                real = max(56, card.sizeHint().height())
            h += real + 6
        return min(h, MAX_BODY_H)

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
