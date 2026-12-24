"""自治任务面板：长任务走到哪了、验收结论、产物清单。

数据来自 runtime 账（task dict），这里只显示：顶部状态 + 轮次/回炉，
下面是最近一轮验收的失败项，最后是产物路径。规划步骤仍走计划面板。
"""
from PySide6.QtCore import Signal
from PySide6.QtWidgets import QHBoxLayout, QPushButton, QLabel, QVBoxLayout, QWidget

from core.autonomous import task as taskmod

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


class AutonomousPanel(QWidget):
    delete_requested = Signal()
    open_observer = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._v = QVBoxLayout(self)
        self._v.setContentsMargins(2, 2, 2, 2)
        self._v.setSpacing(4)

        self._state = QLabel("")
        self._state.setObjectName("planHead")
        self._state.setWordWrap(True)
        self._v.addWidget(self._state)

        self._stats = QLabel("")
        self._stats.setObjectName("muted")
        self._stats.setWordWrap(True)
        self._v.addWidget(self._stats)

        self._report = QLabel("")
        self._report.setWordWrap(True)
        self._v.addWidget(self._report)

        self._bad = QLabel("")
        self._bad.setWordWrap(True)
        self._v.addWidget(self._bad)

        self._arts = QLabel("")
        self._arts.setObjectName("muted")
        self._arts.setWordWrap(True)
        self._v.addWidget(self._arts)

        self._watch_btn = QPushButton("观察窗")
        self._watch_btn.setObjectName("ghost")
        self._watch_btn.setToolTip("打开独立观察窗，看执行过程流水")
        self._watch_btn.clicked.connect(self.open_observer.emit)
        self._del_btn = QPushButton("停止并删除")
        self._del_btn.setObjectName("ghost")
        self._del_btn.setToolTip("停止当前自治任务并删掉这条账")
        self._del_btn.clicked.connect(self.delete_requested.emit)
        self._del_btn.setEnabled(False)
        bar = QHBoxLayout()
        bar.setContentsMargins(0, 0, 0, 0)
        bar.addWidget(self._watch_btn)
        bar.addStretch(1)
        bar.addWidget(self._del_btn)
        self._v.addLayout(bar)

        self._v.addStretch(1)

    def update_task(self, task: dict) -> None:
        if not task:
            self._state.setText("")
            self._stats.setText("")
            self._bad.setText("")
            self._arts.setText("")
            self._report.setText("")
            self._del_btn.setEnabled(False)
            return
        self._del_btn.setEnabled(True)

        state = task.get("state", taskmod.IDLE)
        self._state.setText(f"🤖 {_STATE_TEXT.get(state, state)}")
        self._stats.setText(f"第 {task.get('round', 0)} 轮 · 回炉 {task.get('rework', 0)} 次")

        result = task.get("result", {})
        if not isinstance(result, dict):
            result = {}

        # 终态交付摘要：产物数 + 判据通过 / 未过；只取一行短摘，不堆长清单。
        report = result.get("report") or ""
        self._report.setText(report if state in taskmod.TERMINAL else "")

        bad = result.get("bad") or []
        if bad:
            bad_lines = [f"· {b if isinstance(b, str) else str(b)}"
                         for b in bad[:5]]
            self._bad.setText("验收未过：\n" + "\n".join(bad_lines))
        else:
            self._bad.setText("")

        issues = task.get("acceptance_issues") or []
        issue_msgs = []
        for i in issues[:5]:
            if not isinstance(i, dict):
                continue
            issue_msgs.append(f"· {i.get('msg', '')}")
        if issue_msgs:
            self._arts.setText("验收标准问题：\n" + "\n".join(issue_msgs))
            return

        arts = task.get("artifacts") or []
        art_lines = []
        for a in arts[:5]:
            if not isinstance(a, dict):
                continue
            art_lines.append(f"· {a.get('path', '')}")
        self._arts.setText("产物：\n" + "\n".join(art_lines))
