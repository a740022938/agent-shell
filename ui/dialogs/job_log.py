"""看任务跑到哪了：一个窗口里就是它的日志尾巴，正在跑的会自己往下滚。

为什么单开一个窗口、不塞进对话：日志动辄几百上千行，塞进对话要烧 token、还占上下文；
人只是想瞄一眼「到哪了」的时候不该付这个价。所以这条路**完全不经过模型**。

内容跟模型的 `job_tail` 工具一致（run 类任务直接借它的渲染），
人看到的和模型看到的是同一份话，不会出现「两边说法不一样」。
"""
from __future__ import annotations

import time
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QFont, QGuiApplication
from PySide6.QtWidgets import (
    QDialog, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QVBoxLayout,
)

from core import jobs
from core.tools.builtin import jobs as jtools

LIVE = ("pending", "running")


class JobLogDialog(QDialog):
    """非模态：开着它也能接着聊别的，边跑边看。"""

    def __init__(self, jid: str, parent=None, on_ask=None):
        super().__init__(parent)
        self.jid = str(jid)
        self._on_ask = on_ask          # 点了「让它查这个错」→ 外面把整理好的话发给模型
        self.setWindowTitle(f"看跑到哪了 · {self.jid}")
        self.resize(880, 640)
        self._job = None
        self._timer = QTimer(self)
        self._timer.setInterval(1200)
        self._timer.timeout.connect(self.refresh)

        v = QVBoxLayout(self)
        v.setContentsMargins(12, 10, 12, 10)
        v.setSpacing(8)

        self.head = QLabel("")
        self.head.setObjectName("muted")
        self.head.setWordWrap(True)
        v.addWidget(self.head)

        self.body = QPlainTextEdit()
        self.body.setReadOnly(True)
        # 不自动换行：命令行一长，换行会把一条命令拆成几段，反而更难读
        self.body.setLineWrapMode(QPlainTextEdit.NoWrap)
        f = QFont("Cascadia Mono")
        f.setStyleHint(QFont.Monospace)
        f.setPointSize(9)
        self.body.setFont(f)
        self.body.setMinimumHeight(340)
        v.addWidget(self.body, 1)

        h = QHBoxLayout()
        h.setSpacing(6)

        # 只有失败了才露这个：跑成功的时候没什么可查的，多一个按钮只是干扰
        self.btn_ask = QPushButton("让它查这个错")
        self.btn_ask.setToolTip("把命令、退出码、第一处错行、日志尾整理成一段发给它，让它诊断");
        self.btn_ask.clicked.connect(self._ask)
        self.btn_ask.setVisible(False)
        h.addWidget(self.btn_ask)

        self.btn_refresh = QPushButton("刷新")
        self.btn_refresh.setToolTip("重新读一遍（正在跑的也会自己刷，1.2 秒一次）")
        self.btn_refresh.clicked.connect(self.refresh)
        h.addWidget(self.btn_refresh)

        self.btn_copy = QPushButton("复制全部")
        self.btn_copy.setToolTip("整段日志进剪贴板，方便贴给别人看")
        self.btn_copy.clicked.connect(self._copy)
        h.addWidget(self.btn_copy)

        self.btn_open = QPushButton("打开日志文件")
        self.btn_open.setToolTip("用资源管理器定位到 data\\jobs 里那份日志")
        self.btn_open.clicked.connect(self._open_file)
        h.addWidget(self.btn_open)

        h.addStretch(1)
        self.btn_close = QPushButton("关了")
        self.btn_close.clicked.connect(self.close)
        h.addWidget(self.btn_close)
        v.addLayout(h)

        self.refresh()

    # ---------- 算 ----------

    def _find(self):
        try:
            items = jobs.load()
        except Exception:                      # noqa: BLE001  窗口不该为读文件报错
            items = []
        return next((j for j in items if str(j.get("id")) == self.jid), None)

    def render(self) -> tuple[str, str]:
        """返回 (顶部一句话, 正文)。正文跟模型的 job_tail 一致。"""
        j = self._job
        if j is None:
            return ("这条任务已经不在了——多半是被删了，或者账本被清过。",
                    "（没有内容可看）")

        state = str(j.get("state") or "")
        word = jtools._state_word(state) if j.get("kind") == "run" else jobs.describe(j)
        name = str(j.get("title") or "").strip() or "（没起名字）"
        head = f"{self.jid} · {name} · {word}"

        if j.get("kind") == "run":
            text = jtools.job_tail(self.jid, 60)
            rows = text.splitlines()
            # job_tail 的第一行是「[j1 跑完了] 名字」，上面那行头已经说过了，别重复
            if rows and rows[0].startswith(f"[{self.jid} "):
                rows = rows[1:]
            return head, "\n".join(rows)

        # flow / watch：没有命令行日志，但有「上次成没成」的结论
        last = j.get("last") or {}
        body = str(last.get("text") or "").strip()
        if body:
            when = time.strftime("%m-%d %H:%M",
                                 time.localtime(float(last.get("ts") or 0)))
            mark = "成了" if last.get("ok") else "没成"
            head += f"（上次{mark}：{when}）"
        else:
            body = "这类任务没有命令行输出，只有「跑成没跑成」。\n它还一次都没跑过。"
        return head, f"{jobs.describe(j)}\n\n{body}"

    def refresh(self) -> None:
        self._job = self._find()
        head, text = self.render()
        self.head.setText(head)

        # 保滚动位置：人在往上翻旧行的时候，别每 1.2 秒把他拽回底部
        sb = self.body.verticalScrollBar()
        at_bottom = sb.value() >= sb.maximum() - 4
        keep = sb.value()
        if self.body.toPlainText() != text:
            self.body.setPlainText(text)
            if at_bottom:
                sb.setValue(sb.maximum())
            else:
                sb.setValue(min(keep, sb.maximum()))

        live = bool(self._job) and self._job.get("kind") == "run" and \
            str(self._job.get("state") or "") in LIVE
        if live and not self._timer.isActive():
            self._timer.start()
        elif not live and self._timer.isActive():
            self._timer.stop()

        failed = bool(self._job) and self._job.get("kind") == "run" and \
            str(self._job.get("state") or "") == "failed"
        self.btn_ask.setVisible(bool(failed and self._on_ask))

    # ---------- 按钮 ----------

    def _ask(self) -> None:
        if not self._on_ask or not self._job:
            return
        self._on_ask(jobs.failure_brief(self._job))
        # 发完就地锁住：同一处错发两遍，模型会当成两件事各干一轮。
        # 窗口留着不关——人往往还想一边看日志一边看它怎么改。
        self.btn_ask.setText("已经发过去了")
        self.btn_ask.setEnabled(False)

    def _copy(self) -> None:
        QGuiApplication.clipboard().setText(self.body.toPlainText())
        self.btn_copy.setText("复制好了")
        QTimer.singleShot(1200, lambda: self.btn_copy.setText("复制全部"))

    def _open_file(self) -> None:
        log = str((self._job or {}).get("log") or "")
        target = Path(log) if log else Path(jobs.LOG_DIR)
        if target.is_file():
            # 定位到文件本身（explorer /select）比只开目录更好找
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(target.parent)))
        elif target.is_dir():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(target)))
        else:
            self.head.setText(f"日志还没生成（{target}）。")

    def closeEvent(self, ev) -> None:       # noqa: N802  Qt 的命名
        self._timer.stop()
        super().closeEvent(ev)
