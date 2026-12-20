"""顶上那一条：谁在跑、跑到哪、要不要停。

三块各管一件事，互不冒充：

- 左边 **灯 + 模型名**。灯只管「通道能不能用」：绿=能干活、黄=在准备、红=出事了、
  灰=没起或没配。它回答的是「现在发消息有没有人接」。
- 中间 **一句进度**。只管「这一轮跑到哪」：「第 3 步 / 共 12 步 · 正在读网页」。
  空闲时留空——写「就绪」等于什么也没说，还占着最显眼的位置。
- 右边 **停止**。只在真跑着的时候出现：不跑的时候摆个灰按钮，会让人以为随时能停。

灯不撒谎：本地是隔几秒探一次真端口；云端探活要钱、而且没有「启动中」这个过程，
所以只报**上一次调用**的结果，tooltip 里写明是上次的，不装作实时。
"""
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QWidget

_STATES = ("ok", "loading", "error", "down")


class TopBar(QWidget):
    stopped = Signal()
    picked = Signal()          # 点了模型名：该弹「换模型」的菜单了

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("topBar")
        # 自定义 QWidget 不吃 QSS 背景，必须显式开
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setFixedHeight(38)

        h = QHBoxLayout(self)
        h.setContentsMargins(12, 0, 8, 0)
        h.setSpacing(6)

        self.lamp = QLabel("●")
        self.lamp.setObjectName("lamp")
        self.lamp.setProperty("state", "down")
        h.addWidget(self.lamp)

        # 模型名就是换模型的入口。放顶上是因为它是「现在谁在干活」这个定语的一部分，
        # 和灯挨着才读得通；摆在输入框旁边时，它看着像输入框的一个附件。
        self.model = QPushButton("")
        self.model.setObjectName("topModel")
        self.model.setCursor(Qt.PointingHandCursor)
        self.model.setFlat(True)
        self.model.clicked.connect(self.picked)
        h.addWidget(self.model)

        h.addStretch(1)

        self.step = QLabel("")
        self.step.setObjectName("topStep")
        h.addWidget(self.step)

        h.addStretch(1)

        self.stop = QPushButton("停止")
        self.stop.setObjectName("topStop")
        self.stop.setCursor(Qt.PointingHandCursor)
        self.stop.clicked.connect(self.stopped)
        self.stop.hide()
        h.addWidget(self.stop)

    # ---------- 写入 ----------

    def set_model(self, text: str, tip: str = "") -> None:
        self.model.setText(text)
        self.model.setToolTip(tip or text)

    def set_lamp(self, state: str, tip: str = "") -> None:
        """state: ok / loading / error / down。颜色全走 QSS，这里只报状态。"""
        state = state if state in _STATES else "down"
        if self.lamp.property("state") != state:
            self.lamp.setProperty("state", state)
            self.lamp.style().unpolish(self.lamp)
            self.lamp.style().polish(self.lamp)
        self.lamp.setToolTip(tip or "")

    def set_step(self, text: str) -> None:
        self.step.setText(text)

    def set_busy(self, on: bool) -> None:
        self.stop.setVisible(bool(on))

    def restyle(self) -> None:
        for w in (self.lamp, self.model, self.step):
            w.style().unpolish(w)
            w.style().polish(w)
