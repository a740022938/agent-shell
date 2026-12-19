"""工具调用时间线：跟着回答往下走的一串步骤。

以前这些在右侧面板，是「全局流水」——可工具调用是**这一轮的过程**，不是全局状态。
搬进对话之后，看回答时顺手就能看见它调了什么、哪一步失败了，不用去右边对账。

默认收成一行（「用过 3 个工具 · 4.2s」），正在执行时自动摊开，跑完自动收起。

颜色只表示状态：黄=正在跑、绿=成了、红=失败。和右侧流水、顶部状态灯同一套语义。
没有图标、没有 emoji——一个圆点足够，眼睛扫一下就知道，不用先认图案。
"""
import html
import time

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QLabel, QPushButton, QVBoxLayout, QWidget)

from core import toolnames
from ui import theme
from ui.widgets.tool_card import brief


def _esc(s) -> str:
    return html.escape(str(s or ""))


class StepLine(QLabel):
    """一行：圆点 + 中文名 + 英文 id + 参数 + 耗时。

    英文 id 不删——模型和日志里认的是它，排错得对得上。
    但人第一眼该看见的是「读取网页」，所以中文粗体打头，英文退成灰字。
    """

    def __init__(self, name: str, args: dict = None, parent=None):
        super().__init__(parent)
        self.setObjectName("stepLine")
        self.setTextFormat(Qt.RichText)
        self.setWordWrap(False)
        self.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self._name = name
        self._cn = toolnames.zh(name) or name
        self._brief = brief(args or {})
        self._state = "run"                  # run / ok / err
        self._t0 = time.monotonic()
        self._cost = 0.0
        if self._brief:
            self.setToolTip(f"{name}\n{self._brief}")
        self._paint()

    def _paint(self) -> None:
        c = theme.colors()
        col = {"run": c.get("warn"), "ok": c.get("ok"),
               "err": c.get("err")}.get(self._state) or c.get("muted")
        cost = "…" if self._state == "run" else f"{self._cost:.1f}s"
        out = (f'<span style="color:{col}">●</span>&nbsp;&nbsp;'
               f'<b>{_esc(self._cn)}</b>&nbsp;&nbsp;'
               f'<span style="color:{c.get("muted")};font-size:11px">'
               f'{_esc(self._name)}</span>')
        if self._brief:
            out += (f'&nbsp;&nbsp;<span style="color:{c.get("args")};'
                    f'font-size:11px">{_esc(self._brief)}</span>')
        out += (f'<span style="color:{c.get("muted")};font-size:11px">'
                f'&nbsp;&nbsp;{cost}</span>')
        self.setText(out)

    def finish(self, ok: bool, elapsed: float = 0.0) -> None:
        self._state = "ok" if ok else "err"
        self._cost = float(elapsed or (time.monotonic() - self._t0))
        self._paint()

    def restyle(self) -> None:
        self._paint()


class Timeline(QWidget):
    """一串步骤 + 一个折叠头。每轮回答各一份，不跨轮。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._lines = {}                 # call_id → StepLine
        self._order = []                 # 保持调用顺序（dict 不保证）
        self._open = True
        self._done = False
        self._t0 = 0.0
        self._span = 0.0                 # 收工那一刻的耗时，定稿后不再变

        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 2)
        v.setSpacing(1)

        self.head = QPushButton("")
        self.head.setObjectName("stepHead")
        self.head.setCursor(Qt.PointingHandCursor)
        self.head.setProperty("state", "run")
        self.head.clicked.connect(self.toggle)
        v.addWidget(self.head)

        self.body = QWidget()
        self._v = QVBoxLayout(self.body)
        self._v.setContentsMargins(0, 0, 0, 0)
        self._v.setSpacing(1)
        v.addWidget(self.body)
        self.hide()

    # ---------- 写入 ----------

    def add_call(self, name: str, args: dict, call_id: str) -> None:
        if not self._t0:
            self._t0 = time.monotonic()
        if not self.isVisible():
            self.show()
        line = StepLine(name, args)
        self._v.addWidget(line)
        self._lines[call_id] = line
        self._order.append(call_id)
        self._done = False
        self.set_open(True)              # 跑的时候摊开，让人看见它在动

    def finish(self, call_id: str, ok: bool, elapsed: float = 0.0) -> None:
        line = self._lines.get(call_id)
        if line is not None:
            line.finish(ok, elapsed)
        self._head_text()

    def close_run(self) -> None:
        """这一轮收工：头文字定稿；超过两条就自动收起，别把正文挤下去。"""
        if not self._order:
            return
        self._done = True
        # 耗时在这里钉住。不钉的话每重绘（换主题、窗口缩放）都重算，
        # 五分钟后再看会写「跑了两百秒」，人还以为它卡住了。
        self._span = time.monotonic() - self._t0 if self._t0 else 0.0
        self.set_open(len(self._order) <= 2)

    def toggle(self) -> None:
        self.set_open(not self._open)

    def set_open(self, on: bool) -> None:
        self._open = bool(on)
        self.body.setVisible(self._open)
        self._head_text()

    # ---------- 外观 ----------

    def _head_text(self) -> None:
        n = len(self._order)
        if not n:
            return
        bad = sum(1 for k in self._order if self._lines[k]._state == "err")
        span = (self._span if self._done
                else ((time.monotonic() - self._t0) if self._t0 else 0.0))
        # 颜色交给 QSS 的属性选择器（palette 里取），这里只报状态。
        # 内联写死颜色的话，换主题得挨个重设，迟早漏一处。
        # 有一步失败就整行转红，哪怕还在跑：红=出事了，不该等收工才报警。
        state = "fail" if bad else ("done" if self._done else "run")
        if self.head.property("state") != state:
            self.head.setProperty("state", state)
            self.head.style().unpolish(self.head)
            self.head.style().polish(self.head)
        word = "用过" if self._done else "正在跑"
        tail = f" · {bad} 步失败" if bad else ""
        self.head.setText(f"{word} {n} 个工具 · {span:.1f}s{tail}"
                          f"　{'▾' if self._open else '▸'}")

    def restyle(self) -> None:
        for k in self._order:
            self._lines[k].restyle()
        # 换主题时属性选择器的颜色得重新求一遍，光 setProperty 不够
        self.head.style().unpolish(self.head)
        self.head.style().polish(self.head)
        self._head_text()
