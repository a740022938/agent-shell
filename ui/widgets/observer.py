"""自治任务独立观察窗：执行过程与主对话分离。

左栏概览（阶段 / 轮次 / 回炉 / 步数成败 / 运行时长 / 模型 / Token 总消耗 /
计划步骤），右栏按阶段铺过程流水（思考 / 工具步 / 正文 / 产物 / 验收徽章）。

边界：事件只从 MainWindow._on_event 转发进来，本窗口不碰内核、不反推状态。
复用主区已有组件（思考框 / 时间线 / 正文 / 产物卡 / 提示行），不另起一套皮肤。
"""
from __future__ import annotations

import time

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QComboBox, QDialog, QHBoxLayout, QLabel, QPushButton,
    QScrollArea, QSplitter, QVBoxLayout, QWidget,
)

from core import artifacts, attach, events
from core.autonomous import task as taskmod
from ui import theme
from ui.widgets.chat_view import (
    ArtifactCard, BotMessage, NoticeLine, ReasoningBox, Timeline,
)

_STATE_TEXT = {
    taskmod.IDLE: "待启动",
    taskmod.PLANNING: "规划中",
    taskmod.AWAITING: "等你确认验收标准",
    taskmod.RUNNING: "执行中",
    taskmod.CHECKING: "验收中",
    taskmod.REWORK: "回炉修复",
    taskmod.DONE: "验收通过",
    taskmod.BLOCKED: "已拦截",
    taskmod.STOPPED: "已停止",
    taskmod.FAILED: "异常终止",
}

_STATE_COLOR = {
    taskmod.PLANNING: "warn",
    taskmod.AWAITING: "warn",
    taskmod.RUNNING: "accent",
    taskmod.CHECKING: "accent",
    taskmod.REWORK: "warn",
    taskmod.DONE: "ok",
    taskmod.BLOCKED: "err",
    taskmod.STOPPED: "muted",
    taskmod.FAILED: "err",
}

# 计划行：状态 → (右侧文案, 主题色键, 圆点符号)。doing 圆点里填步骤序号。
_PLAN_META = {
    "done":  ("已完成", "ok",     "✓"),
    "doing": ("执行中", "accent", None),
    "todo":  ("待执行", "muted",  "•"),
    "skip":  ("已跳过", "muted",  "–"),
}


class _HeadLabel(QLabel):
    """阶段块折叠头：QLabel 才吃富文本（QPushButton 不渲染 HTML），点击收折。"""

    toggled = Signal(bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setCursor(Qt.PointingHandCursor)
        self._open = True

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._open = not self._open
            self.toggled.emit(self._open)
        super().mousePressEvent(event)


def _esc(s) -> str:
    return str(s or "").replace("&", "&amp;").replace("<", "&lt;") \
        .replace(">", "&gt;")


class _ObsThumb(QLabel):
    """观察窗流水里的回传小图，点一下拿系统看图打开原图。"""

    def __init__(self, att_id: str, parent=None):
        super().__init__(parent)
        self.path = attach.local_path(att_id)
        self.setObjectName("bubbleThumb")
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("点开看原图" if self.path else "（文件已不在）")
        pm = QPixmap(self.path) if self.path else QPixmap()
        if not pm.isNull():
            self.setPixmap(pm.scaled(200, 130, Qt.KeepAspectRatio,
                                     Qt.SmoothTransformation))
        else:
            self.setText("图已丢失")

    def mousePressEvent(self, event):
        if self.path:
            ok, msg = artifacts.open_file(self.path)
            if not ok:
                self.setToolTip(msg)
            event.accept()
            return
        super().mousePressEvent(event)


class _PlanRow(QWidget):
    """计划步骤一行：状态圆点 + 步骤文字 + 右侧状态文案，doing 行蓝边高亮。"""

    def __init__(self, idx: int, text: str, state: str, parent=None):
        super().__init__(parent)
        state = state if state in _PLAN_META else "todo"
        state_text, _, glyph = _PLAN_META[state]

        self.setObjectName("planRow")
        self.setProperty("doing", state == "doing")
        self.setAttribute(Qt.WA_StyledBackground, True)
        row = QHBoxLayout(self)
        row.setContentsMargins(6, 3, 6, 3)
        row.setSpacing(8)

        self.dot = QLabel()
        self.dot.setObjectName("planDot")
        self.dot.setProperty("planState", state)
        self.dot.setAlignment(Qt.AlignCenter)
        self.dot.setFixedSize(18, 18)
        self.dot.setText(str(idx) if state == "doing" else glyph)

        self.text = QLabel(text)
        self.text.setWordWrap(True)
        self.text.setObjectName({
            "done": "planDone", "skip": "planDone",
            "doing": "planDoing",
        }.get(state, "planItem"))

        self.state_lb = QLabel(state_text)
        self.state_lb.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.state_lb.setObjectName("planStateText")
        self.state_lb.setProperty("state", state)

        row.addWidget(self.dot)
        row.addWidget(self.text, 1)
        row.addWidget(self.state_lb)


class RoundBlock(QWidget):
    """一个阶段块：轮次头 + 思考 + 工具时间线 + 正文 + 产物 + 验收结论。"""

    def __init__(self, seq: int, state: str, note: str, parent=None):
        super().__init__(parent)
        self._seq = seq
        self._state = state
        self._note = note
        self._has_fail = False
        self._has_artifact = False
        self._body_md = ""
        self._t0 = time.monotonic()
        self._start_str = time.strftime("%H:%M:%S")
        self._step_n = 0
        self._tok = 0
        self._span = 0.0

        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(3)

        self.head = _HeadLabel()
        self.head.setObjectName("stepHead")
        self.head.toggled.connect(self._toggle)
        v.addWidget(self.head)

        self.body = QWidget()
        bv = QVBoxLayout(self.body)
        bv.setContentsMargins(14, 2, 0, 2)
        bv.setSpacing(4)
        v.addWidget(self.body)

        self.reason = ReasoningBox()
        bv.addWidget(self.reason)

        self.timeline = Timeline()
        bv.addWidget(self.timeline)

        self.text = BotMessage()
        bv.addWidget(self.text)

        self.arts = QVBoxLayout()
        self.arts.setContentsMargins(0, 0, 0, 0)
        self.arts.setSpacing(6)
        bv.addLayout(self.arts)

        self.accept = QLabel("")
        self.accept.setWordWrap(True)
        self.accept.hide()
        bv.addWidget(self.accept)

        self._paint_head()

    # ---------- 写入 ----------

    def append_reason(self, piece: str) -> None:
        self.reason.append(piece)

    def append_delta(self, piece: str) -> None:
        self._body_md += piece
        self.text.set_md(self._body_md, theme.colors(), cursor=True)

    def add_step(self, name: str, args: dict, call_id: str) -> None:
        self._step_n += 1
        self.timeline.add_call(name, args or {}, call_id)
        self._paint_head()

    def add_tokens(self, n: int) -> None:
        self._tok += int(n or 0)
        self._paint_head()

    def finish_step(self, call_id: str, ok: bool, elapsed: float,
                    output: str) -> None:
        if not ok:
            self._has_fail = True
        self.timeline.finish(call_id, ok, elapsed, output)

    def add_artifact(self, path: str, name: str, size: int, kind: str) -> None:
        self._has_artifact = True
        card = ArtifactCard(path, name, size, kind)
        self.arts.addWidget(card)

    def add_images(self, att_ids: list) -> None:
        for att in att_ids or []:
            self.arts.addWidget(_ObsThumb(att))

    def add_note(self, text: str, ok: bool = True) -> None:
        self.arts.addWidget(NoticeLine(text, ok=ok))

    def set_acceptance(self, ok: bool, bad: list, evidence: list) -> None:
        c = theme.colors()
        briefs: list[str] = []
        for e in evidence or []:
            if not isinstance(e, dict):
                continue
            brief = (e.get("bad") or e.get("evidence") or "").strip().splitlines()
            brief = brief[0].strip() if brief else ""
            if brief:
                briefs.append(brief)
        summary = "；".join(briefs)
        if len(summary) > 120:
            summary = summary[:120] + "…"
        if ok:
            head = f'<span style="color:{c.get("ok")}">● 验收通过</span>'
        else:
            self._has_fail = True
            n = len(bad or [])
            head = f'<span style="color:{c.get("err")}">● 验收未过 · {n} 项</span>'
        if summary:
            head += (f' <span style="color:{c.get("muted")};font-size:11px">'
                     f'{_esc(summary)}</span>')
        self.accept.setText(head)
        self.accept.show()

    def set_state(self, state: str) -> None:
        """终态翻块头状态：验收通过 / 未过 / 停止等，配色与文案跟着收口态走。"""
        self._state = state
        self._paint_head()

    def close(self) -> None:
        """阶段收口：思考 / 时间线定稿，正文抹掉流式光标。"""
        self._span = time.monotonic() - self._t0
        if self.reason._used:
            self.reason.finish()
        self.timeline.close_run()
        self.text.set_md(self._body_md, theme.colors())
        if not self._body_md.strip():
            self.text.hide()
        else:
            self.text.show()

    def has_fail(self) -> bool:
        return self._has_fail

    def has_artifact(self) -> bool:
        return self._has_artifact

    # ---------- 外观 ----------

    def _paint_head(self) -> None:
        c = theme.colors()
        col = c.get(_STATE_COLOR.get(self._state, "muted"), c.get("muted"))
        label = _STATE_TEXT.get(self._state, self._state)
        seq = f"R{self._seq:02d}"
        tail = f" · {_esc(self._note)}" if self._note else ""
        span = self._span if self._span else time.monotonic() - self._t0
        stat = f"{span:.1f}s · {self._step_n}步 · {self._tok}tok"
        arrow = "▾" if self.head._open else "▸"
        self.head.setText(
            f'<span style="color:{col}">●</span>&nbsp;&nbsp;'
            f'<b>{seq}</b>&nbsp;&nbsp;'
            f'<span style="color:{c.get("muted")};font-size:11px">{self._start_str}</span>'
            f'&nbsp;&nbsp;<span style="color:{c.get("fg")}">{_esc(label)}</span>'
            f'<span style="color:{c.get("muted")};font-size:11px">{tail}</span>'
            f'&nbsp;&nbsp;<span style="color:{c.get("muted")};font-size:11px">{_esc(stat)}</span>'
            f'&nbsp;&nbsp;<span style="color:{c.get("muted")}">{arrow}</span>')

    def _toggle(self, on: bool) -> None:
        self.body.setVisible(on)
        self._paint_head()


class ObserverWindow(QDialog):
    """独立观察窗浮窗（非模态）。X 只隐藏不销毁，下次复用。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Agent Shell · 执行观察窗")
        self.setModal(False)
        self.resize(1080, 680)

        self._blocks: list[RoundBlock] = []
        self._cur: RoundBlock | None = None
        self._seq = 0
        self._step_ok = 0
        self._step_fail = 0
        self._token_total = 0
        self._model = ""
        self._t0 = time.monotonic()
        self._filter = "all"

        self._build_ui()

        # 运行时长秒表：1s 刷一次概览，定稿数字不跳。
        self._clock = QTimer(self)
        self._clock.setInterval(1000)
        self._clock.timeout.connect(self._refresh_overview)
        self._clock.start()

    # ---------- 界面 ----------

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(10, 8, 10, 10)
        root.setSpacing(8)

        # 工具条：状态徽章 + 弹性 + 筛选 / 自动滚动 / 清空
        bar = QHBoxLayout()
        bar.setContentsMargins(0, 0, 0, 0)
        bar.setSpacing(8)

        self.state_badge = QLabel("")
        self.state_badge.setObjectName("planHead")
        bar.addWidget(self.state_badge)

        self.task_title = QLabel("")
        self.task_title.setObjectName("observerTaskTitle")
        bar.addWidget(self.task_title)

        bar.addStretch(1)

        self.filter_box = QComboBox()
        self.filter_box.setObjectName("modeBox")
        self.filter_box.addItem("全部", "all")
        self.filter_box.addItem("仅失败", "fail")
        self.filter_box.addItem("仅产物", "artifact")
        self.filter_box.currentIndexChanged.connect(self._on_filter)
        bar.addWidget(self.filter_box)

        self.auto_scroll = QPushButton("贴底")
        self.auto_scroll.setObjectName("ghost")
        self.auto_scroll.setCheckable(True)
        self.auto_scroll.setChecked(True)
        self.auto_scroll.setCursor(Qt.PointingHandCursor)
        self.auto_scroll.setToolTip("新内容到达时自动滚到最新一条")
        bar.addWidget(self.auto_scroll)

        self.clear_btn = QPushButton("清空")
        self.clear_btn.setObjectName("ghost")
        self.clear_btn.setCursor(Qt.PointingHandCursor)
        self.clear_btn.setToolTip("只清空观察画面，不删任务账")
        self.clear_btn.clicked.connect(self.clear_view)
        bar.addWidget(self.clear_btn)
        root.addLayout(bar)

        split = QSplitter(Qt.Horizontal)
        split.setHandleWidth(6)
        root.addWidget(split, 1)

        split.addWidget(self._build_overview())
        split.addWidget(self._build_stream())
        split.setSizes([260, 820])

    def _build_overview(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        host = QWidget()
        self._ov = QVBoxLayout(host)
        self._ov.setContentsMargins(2, 2, 2, 2)
        self._ov.setSpacing(4)

        title = QLabel("任务概览")
        title.setObjectName("sideTitle")
        self._ov.addWidget(title)

        self._metrics: dict[str, QLabel] = {}
        for key, label in (
            ("round", "轮次"), ("rework", "回炉"), ("steps", "步数"),
            ("elapsed", "运行时长"), ("model", "模型"), ("token", "Token 总消耗"),
        ):
            row = QHBoxLayout()
            lab = QLabel(label)
            lab.setObjectName("muted")
            val = QLabel("—")
            val.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            row.addWidget(lab)
            row.addStretch(1)
            row.addWidget(val)
            self._ov.addLayout(row)
            self._metrics[key] = val

        plan_head = QHBoxLayout()
        plan_head.setContentsMargins(4, 0, 4, 0)
        plan_title = QLabel("计划步骤")
        plan_title.setObjectName("sideTitle")
        self._plan_count = QLabel("0 步")
        self._plan_count.setObjectName("planCount")
        plan_head.addWidget(plan_title)
        plan_head.addStretch(1)
        plan_head.addWidget(self._plan_count)
        self._ov.addLayout(plan_head)
        self._plan_box = QVBoxLayout()
        self._plan_box.setSpacing(3)
        self._ov.addLayout(self._plan_box)
        self._ov.addStretch(1)

        scroll.setWidget(host)
        return scroll

    def _build_stream(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._stream_host = QWidget()
        self._stream = QVBoxLayout(self._stream_host)
        self._stream.setContentsMargins(4, 2, 4, 8)
        self._stream.setSpacing(12)
        self._stream.addStretch(1)
        scroll.setWidget(self._stream_host)
        self._stream_scroll = scroll
        return scroll

    # ---------- 事件入口 ----------

    def set_model(self, name: str) -> None:
        self._model = name or ""
        self._refresh_overview()

    def set_title(self, text: str) -> None:
        self.task_title.setText(text or "")

    def set_plan(self, steps: list) -> None:
        """恢复旧任务时从任务账回填计划树（规划轮不会重发 TASK_PLAN）。"""
        self._render_plan(steps or [])

    def feed(self, ev: dict) -> None:
        t = ev.get("type")
        if t == events.TASK_PHASE:
            self._on_phase(ev)
        elif t == events.TASK_PLAN:
            self._render_plan(ev.get("steps") or [])
        elif t == events.PLAN:
            # 执行轮 update_plan 记账刀推进步骤状态：同步刷新左栏计划树
            self._render_plan(ev.get("steps") or [])
        elif t == events.REASONING:
            if self._cur:
                self._cur.append_reason(ev.get("text", ""))
        elif t == events.DELTA:
            if self._cur:
                self._cur.append_delta(ev.get("text", ""))
        elif t == events.TOOL_CALL:
            if self._cur:
                self._cur.add_step(ev["name"], ev.get("args") or {}, ev["call_id"])
        elif t == events.TOOL_RESULT:
            ok = bool(ev.get("ok", False))
            if ok:
                self._step_ok += 1
            else:
                self._step_fail += 1
            if self._cur:
                self._cur.finish_step(ev["call_id"], ok,
                                      ev.get("elapsed", 0.0), ev.get("output", ""))
            self._refresh_overview()
        elif t == events.ARTIFACT:
            if self._cur:
                self._cur.add_artifact(ev.get("path", ""), ev.get("name", ""),
                                       int(ev.get("size") or 0), ev.get("kind", ""))
        elif t == events.IMAGE:
            # 工具回传图（出图 / 截图 / 抽帧）：缩略图落进当前阶段块。
            if self._cur:
                self._cur.add_images(ev.get("images") or [])
        elif t == events.NOTE:
            if self._cur:
                self._cur.add_note(ev.get("text", ""),
                                   ok=bool(ev.get("ok", True)))
        elif t == events.USAGE:
            totals = ev.get("totals") or {}
            total = int(totals.get("total") or self._token_total)
            diff = max(0, total - self._token_total)
            if self._cur and diff:
                self._cur.add_tokens(diff)
            self._token_total = total
            self._refresh_overview()
        elif t == events.ACCEPTANCE:
            if self._cur:
                self._cur.set_acceptance(ev.get("ok"), ev.get("bad"),
                                         ev.get("evidence"))
        elif t == events.GUARD:
            if self._cur:
                self._cur.add_note(f"护栏拦截 · {ev.get('note', '')}", ok=False)
        elif t == events.TASK_DONE:
            self._on_done(ev)

    # ---------- 内部 ----------

    # 只有规划、执行两个阶段值得开独立流水块；等待确认 / 验收 / 回炉 / 终态
    # 属中转或收尾，只刷新概览徽章，过程继续归入当前块，避免一轮拆出一串空碎块。
    _OPEN_BLOCK = {taskmod.PLANNING, taskmod.RUNNING}

    def _on_phase(self, ev: dict) -> None:
        state = ev.get("state", "")
        note = ev.get("note", "")
        # 概览指标每次相位都刷，开块与否只影响右栏流水分组
        self._state_badge(state, note)
        self._metrics["round"].setText(str(ev.get("round", 0)))
        self._metrics["rework"].setText(str(ev.get("rework", 0)))
        if state not in self._OPEN_BLOCK:
            self._apply_filter()
            self._stick_bottom()
            return
        if self._cur is not None:
            self._cur.close()
        self._seq += 1
        block = RoundBlock(self._seq, state, note)
        self._blocks.append(block)
        self._cur = block
        self._insert_block(block)
        self._apply_filter()
        self._stick_bottom()

    def _on_done(self, ev: dict) -> None:
        final_state = ev.get("state", "")
        if self._cur is not None:
            self._cur.close()
            self._cur.set_state(final_state)
        # summary 是终态整段正文（含 Markdown 表格），块内正文已铺过；
        # 概览徽章只显状态，不把长正文塞进来，避免裸管道符横向溢出。
        self._state_badge(final_state, "")

    def _state_badge(self, state: str, note: str) -> None:
        c = theme.colors()
        col = c.get(_STATE_COLOR.get(state, "muted"), c.get("muted"))
        label = _STATE_TEXT.get(state, state)
        note = str(note or "").strip().replace("\n", " ")
        if len(note) > 40:
            note = note[:40] + "…"
        self.state_badge.setText(
            f'<span style="color:{col}">●</span> {_esc(label)}'
            + (f' <span style="color:{c.get("muted")};font-size:11px">'
               f'{_esc(note)}</span>' if note else ""))

    def _render_plan(self, steps: list) -> None:
        # 清旧行
        while self._plan_box.count():
            item = self._plan_box.takeAt(0)
            w = item.widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()
        rows = [st for st in (steps or []) if isinstance(st, dict)]
        for i, st in enumerate(rows, 1):
            row = _PlanRow(i, st.get("text", ""), st.get("state", "todo"))
            self._plan_box.addWidget(row)
        self._plan_count.setText(f"{len(rows)} 步")

    def _insert_block(self, block: RoundBlock) -> None:
        self._stream.insertWidget(self._stream.count() - 1, block)

    def _refresh_overview(self) -> None:
        total = self._step_ok + self._step_fail
        self._metrics["steps"].setText(
            f"{total}（成{self._step_ok}败{self._step_fail}）")
        self._metrics["model"].setText(self._model or "—")
        self._metrics["token"].setText(f"{self._token_total:,}")
        elapsed = int(time.monotonic() - self._t0)
        self._metrics["elapsed"].setText(f"{elapsed // 60}:{elapsed % 60:02d}")
        # 秒表顺带刷新当前块头耗时（已收口块 _span 定稿，不会被带动）
        if self._cur is not None:
            self._cur._paint_head()

    def _on_filter(self, _idx: int) -> None:
        self._filter = self.filter_box.currentData()
        self._apply_filter()

    def _apply_filter(self) -> None:
        for b in self._blocks:
            if self._filter == "fail":
                b.setVisible(b.has_fail())
            elif self._filter == "artifact":
                b.setVisible(b.has_artifact())
            else:
                b.setVisible(True)

    def _stick_bottom(self) -> None:
        if not self.auto_scroll.isChecked():
            return
        QTimer.singleShot(0, lambda: self._stream_scroll.verticalScrollBar()
                           .setValue(self._stream_scroll.verticalScrollBar().maximum()))

    def clear_view(self) -> None:
        """清画面不清账：拆块、计数归零，保留任务账与计划。"""
        for b in self._blocks:
            b.setParent(None)
            b.deleteLater()
        self._blocks = []
        self._cur = None
        self._seq = 0
        self._step_ok = 0
        self._step_fail = 0
        self._token_total = 0
        self._refresh_overview()

    def reset_session(self) -> None:
        """换一条自治任务 / 新会话：清掉上一条的流水、计数、概览与计划树。

        区别于手动「清空」按钮：那条只拆流水块、保留计划；这里是换场，
        旧任务的计划树、徽章、标题、概览数字一并归位，避免两条任务串在一个窗里。
        """
        self.clear_view()
        self._render_plan([])
        self._model = ""
        self._t0 = time.monotonic()
        self.state_badge.setText("")
        self.task_title.setText("")
        self._metrics["round"].setText("—")
        self._metrics["rework"].setText("—")
        self._refresh_overview()

    def closeEvent(self, event) -> None:
        # X 只隐藏：观察窗是常驻浮窗，下次打开接着看，不重建流水。
        event.ignore()
        self.hide()
