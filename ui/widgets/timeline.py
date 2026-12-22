"""工具调用时间线：跟着回答往下走的一串步骤。

以前这些在右侧面板，是「全局流水」——可工具调用是**这一轮的过程**，不是全局状态。
搬进对话之后，看回答时顺手就能看见它调了什么、哪一步失败了，不用去右边对账。

默认收成一行（「用过 3 个工具 · 4.2s」），正在执行时自动摊开，跑完自动收起。
**每一步自己还能再点开**：完整入参 + 返回（搜索结果条目、写盘回执、报错原文）。
第七十四刀把右侧「工具流水」整块撤掉之后，原来那张卡的本事全落在这一层，
不再有两处各说一遍。

颜色只表示状态：黄=正在跑、绿=成了、红=失败。和顶部状态灯同一套语义。
没有图标、没有 emoji——一个圆点足够，眼睛扫一下就知道，不用先认图案。
"""
import html
import time

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import (QBrush, QColor, QLinearGradient, QPainter,
                           QPainterPath, QPen)
from PySide6.QtWidgets import (QLabel, QPushButton,
                               QVBoxLayout, QWidget)

from core import toolnames
from ui import theme
from ui.widgets.tool_detail import ToolDetail, brief


def _esc(s) -> str:
    return html.escape(str(s or ""))


class ShimmerHead(QPushButton):
    """折叠头：跑着的时候，文字上有一道亮光从左往右扫。

    QSS 画不了动画，而 QSS 的 `text-align` 是 QStyleSheetStyle 内部的事，
    外面既读不到也复制不准——**让样式表画一遍、我再叠一遍，必然两个字错位**。
    所以这里把文字从样式表手里拿回来：`opt.text=""` 只让样式表画背景，
    文字由我们自己按「同一个 rect + 同一个 font + 同一个对齐」画两遍——
    第一遍是本色，第二遍是渐变笔刷（只有光带那一段不透明）。
    两遍坐标完全一致，一个字都不会挪，只有那一截被点亮。

    为什么不用 QPropertyAnimation 动 opacity：那只能整块明暗呼吸，
    是从左往右扫不过去的。
    """

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._phase = -0.15              # 起点在文字左边外面一点，不空等
        self._running = False
        self._anim = QTimer(self)
        self._anim.setInterval(33)       # 30fps：再高看不出差别，还白烧 CPU
        self._anim.timeout.connect(self._advance)

    def set_running(self, on: bool) -> None:
        on = bool(on)
        if on == self._running:
            return
        self._running = on
        if on:
            self._anim.start()
        else:
            self._anim.stop()
            self._phase = -0.15
        self.update()

    def _advance(self) -> None:
        # 一步 0.028、30fps，扫完一趟约 1.5 秒。
        # 慢于 2 秒会显得拖沓、像卡住；快于 1 秒又像在闪，看不清是"扫"过去的。
        self._phase += 0.028
        if self._phase > 1.15:           # 扫出文字右边界就从左边重来
            self._phase = -0.15
        self.update()

    def paintEvent(self, event) -> None:
        # 背景是 transparent + 无边框（见 #stepHead 的 QSS），样式表那边
        # 没有东西要画。不调 drawControl：它内部设的裁剪不会还原，
        # 后面 fillPath 画出来会被裁掉——踩过一次，症状是"代码全对但屏幕没反应"。
        p = QPainter(self)
        self._draw_text(p)
        p.end()

    def _base_color(self) -> QColor:
        """本色字：必须和 QSS 的规则完全一样，否则自绘这一遍颜色不对。

        不能用 palette(ButtonText) —— QSS 的 `color:` 不进调色板，
        那儿拿到的是系统默认的黑色，深色界面下等于什么都没画（踩过）。
        """
        c = theme.colors()
        if self.underMouse():
            return QColor(c.get("accent") or "#3b82f6")
        st = self.property("state") or "run"
        key = {"run": "warn", "done": "ok", "fail": "err"}.get(st, "muted")
        return QColor(c.get(key) or c.get("muted") or "#888888")

    def _draw_text(self, p: QPainter) -> None:
        text = self.text()
        if not text:
            return
        p.setFont(self.font())
        rect = self.contentsRect()
        flags = int(Qt.AlignLeft | Qt.AlignVCenter)

        p.setPen(QPen(self._base_color()))
        p.drawText(rect, flags, text)
        if not self._running:
            return

        w = max(1, self.width())
        # 扫描范围按**文字宽度**算，不是按钮宽度：
        # 按钮是整行宽（七百多像素），文字只有一百多，
        # 按按钮宽扫的话，光带五分之四的时间在右边空白里跑，人只看见闪一下就没了。
        tw = max(1, self.fontMetrics().horizontalAdvance(text))
        band = max(26.0, tw * 0.32)
        cx = self._phase * (tw + 2 * band) - band
        if theme.scheme() == "dark":
            hot = QColor(255, 255, 255, 255)      # 深底上就是要一眼看见"这儿亮了"
        else:
            hot = QColor(theme.colors().get("accent") or "#3b82f6")
        clear = QColor(hot)
        clear.setAlpha(0)
        grad = QLinearGradient(cx - band, 0.0, cx + band, 0.0)
        grad.setColorAt(0.0, clear)
        grad.setColorAt(0.5, hot)
        grad.setColorAt(1.0, clear)
        # 渐变不能塞进 QPen 让 drawText 用——实测一个像素都不变。
        # 走字形路径 + fillPath，这是渐变真正能作用到字上的那条路。
        fm = self.fontMetrics()
        y = (self.height() + fm.ascent() - fm.descent()) // 2.0
        path = QPainterPath()
        path.addText(float(rect.left()), float(y), self.font(), text)
        p.fillPath(path, QBrush(grad))

    def restyle(self) -> None:
        self.update()


class StepLine(QWidget):
    """一步：一行摘要（圆点 + 中文名 + 英文 id + 参数 + 耗时），点开是完整入参与返回。

    英文 id 不删——模型和日志里认的是它，排错得对得上。
    但人第一眼该看见的是「读取网页」，所以中文粗体打头，英文退成灰字。

    为什么要能点开：右侧「工具流水」撤掉之后，这里得接得住原来那张卡的全部本事
    （完整入参、搜索结果条目、写盘回执、失败原因）。行本身保持一行——
    台账可以展开，但正文不该被一串默认摊开的小字顶下去。
    """

    def __init__(self, name: str, args: dict = None, parent=None):
        super().__init__(parent)
        self.setCursor(Qt.PointingHandCursor)
        self._name = name
        self._cn = toolnames.zh(name) or name
        self._brief = brief(args or {})
        self._full = brief(args or {}, trunc=False)
        self._state = "run"                  # run / ok / err
        self._t0 = time.monotonic()
        self._cost = 0.0
        self._open = False

        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(1)

        self.head = QLabel("")
        self.head.setObjectName("stepLine")
        self.head.setTextFormat(Qt.RichText)
        self.head.setWordWrap(False)
        self.head.setTextInteractionFlags(Qt.TextSelectableByMouse)
        if self._full:
            self.head.setToolTip(f"{name}\n{self._full}")
        v.addWidget(self.head)

        self.detail = ToolDetail(name, args or {})
        self.detail.setVisible(False)
        v.addWidget(self.detail)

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
        # 收起的箭头放行尾：扫一眼就知道这一行还能点
        out += (f'<span style="color:{c.get("muted")};font-size:10px">'
                f'&nbsp;&nbsp;{"▾" if self._open else "▸"}</span>')
        self.head.setText(out)

    def mousePressEvent(self, event) -> None:
        self.set_open(not self._open)
        super().mousePressEvent(event)

    def set_open(self, on: bool) -> None:
        self._open = bool(on)
        self.detail.setVisible(self._open)
        self._paint()

    def finish(self, ok: bool, elapsed: float = 0.0, output: str = "") -> None:
        """收工。`output=None` 是一个特殊取值 = 这条返回没存（历史回放），详情会直说。"""
        self._state = "ok" if ok else "err"
        self._cost = float(elapsed or (time.monotonic() - self._t0))
        self.detail.set_result(ok, output, self._cost)
        # 失败的那一步自动摊开：出事了，原因不该等人去点一下才看见
        if not ok:
            self._open = True
            self.detail.setVisible(True)
        self._paint()

    def restyle(self) -> None:
        self.detail.restyle()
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

        self.head = ShimmerHead("")
        self.head.setObjectName("stepHead")
        self.head.setCursor(Qt.PointingHandCursor)
        self.head.setProperty("state", "run")
        self.head.clicked.connect(self.toggle)
        v.addWidget(self.head)

        # 秒表：跑着的时候每 0.2s 刷一次耗时。
        # 之前只在调工具的瞬间更新，两次调用之间那串秒数是不动的，
        # 看着像卡死了——而它其实一直在跑。
        self._clock = QTimer(self)
        self._clock.setInterval(200)
        self._clock.timeout.connect(self._head_text)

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

    def finish(self, call_id: str, ok: bool, elapsed: float = 0.0, output: str = "") -> None:
        line = self._lines.get(call_id)
        if line is not None:
            line.finish(ok, elapsed, output)
        self._head_text()

    def close_run(self) -> None:
        """这一轮收工：头文字定稿；超过两条就自动收起，别把正文挤下去。"""
        if not self._order:
            return
        self._done = True
        # 耗时在这里钉住。不钉的话每重绘（换主题、窗口缩放）都重算，
        # 五分钟后再看会写「跑了两百秒」，人还以为它卡住了。
        self._span = time.monotonic() - self._t0 if self._t0 else 0.0
        self._clock.stop()               # 秒表停：定稿的数字不再跳
        self.head.set_running(False)     # 扫光也停：跑完了还闪就是在骗人
        self.set_open(len(self._order) <= 2)

    def toggle(self) -> None:
        self.set_open(not self._open)

    def restore(self, steps: list, span: float = 0.0) -> None:
        """从存档回填一串已收工的步骤（render_history 用）。

        走的是"已经跑完"这条路：不启动秒表、不开扫光、不逐条 animate。
        历史是过去时，屏幕上不该有一条假装还在跑的时间线——那和
        「跑完还闪」是同一种骗人。
        """
        for i, s in enumerate(steps or []):
            cid = f"h{i}"
            self.add_call(s.get("name") or "?", s.get("args") or {}, cid)
            # output 传 None：会话里只存了「调了什么」，返回没存。
            # 详情会老实说这一句，不画一个「（无输出）」假装它真的什么都没返回。
            self.finish(cid, bool(s.get("ok", True)), float(s.get("secs") or 0.0), None)
            self._lines[cid].set_open(False)   # 历史一律收起：旧账不该自己摊开占正文
        if not self._order:
            return
        self._done = True
        self._span = float(span or 0.0)
        self._clock.stop()
        self.head.set_running(False)
        self.set_open(False)             # 历史默认收起，把正文让出来
        self._head_text()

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
        if self._done:
            self._clock.stop()
        elif not self._clock.isActive():
            self._clock.start()
        # 扫光只在"真的在跑"时开：收工了、或者整块被折叠看不见，都不该烧帧。
        self.head.set_running(not self._done and self.isVisible() and self._open)

    def restyle(self) -> None:
        for k in self._order:
            self._lines[k].restyle()
        # 换主题时属性选择器的颜色得重新求一遍，光 setProperty 不够
        self.head.style().unpolish(self.head)
        self.head.style().polish(self.head)
        self._head_text()