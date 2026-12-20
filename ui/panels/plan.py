"""计划面板：本轮任务的步骤与进度。

数据来自模型调 update_plan —— 内核把它的返回值拆成 events.PLAN 发过来，
这里只负责显示：顶部一行进度，下面一步一行，正在做的那步高亮。
"""
from PySide6.QtCore import Signal
from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget

MARK = {"todo": "○", "doing": "◐", "done": "●", "skip": "–"}


class PlanPanel(QWidget):
    # 步骤变了：外面拿这个把这块的高度收到刚好放下，别留一屏空白
    changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._v = QVBoxLayout(self)
        self._v.setContentsMargins(2, 2, 2, 2)
        self._v.setSpacing(4)

        # 空状态只说一句：窄栏里五行废话会把真正要看的任务列表挤下去
        self._empty = QLabel("三步以上的任务，步骤会列在这儿。")
        self._empty.setObjectName("muted")
        self._empty.setWordWrap(True)
        self._v.addWidget(self._empty)

        self._head = QLabel("")
        self._head.setObjectName("planHead")
        self._head.setWordWrap(True)
        self._head.hide()
        self._v.addWidget(self._head)

        self._v.addStretch(1)

        self._rows = []          # 步骤与说明的标签，清空时一起删
        self._progress = ""      # 给面板徽标用的 "1/3"

    def set_steps(self, steps: list, progress: str = "", note: str = "") -> None:
        """steps: [{"text": str, "state": "todo"|"doing"|"done"|"skip"}]"""
        steps = steps or []
        for lb in self._rows:
            lb.setParent(None)
            lb.deleteLater()
        self._rows = []

        self._empty.setVisible(not steps)
        self._head.setVisible(bool(steps))

        if not steps:
            self._progress = ""
            self.changed.emit()
            return

        total = len(steps)
        done = sum(1 for s in steps if s.get("state") in ("done", "skip"))
        doing = next((s for s in steps if s.get("state") == "doing"), None)

        line = progress or f"{done}/{total}"
        self._progress = line.split(" ")[0]
        if doing:
            line += f" 完成 · 正在做：{doing.get('text', '')}"
        elif done >= total:
            line += " 完成 · 全部做完了"
        else:
            line += " 完成"
        self._head.setText(line)

        for st in steps:
            state = st.get("state", "todo")
            mark = MARK.get(state, "○")
            lb = QLabel(f"{mark} {st.get('text', '')}")
            lb.setWordWrap(True)
            lb.setObjectName({
                "done": "planDone",
                "skip": "planDone",
                "doing": "planDoing",
            }.get(state, "planItem"))
            self._v.insertWidget(self._v.count() - 1, lb)
            self._rows.append(lb)

        if note:
            n = QLabel(f"↳ {note}")
            n.setObjectName("planNote")
            n.setWordWrap(True)
            self._v.insertWidget(self._v.count() - 1, n)
            self._rows.append(n)

        self.changed.emit()

    def progress_text(self) -> str:
        return self._progress

    def clear(self) -> None:
        self.set_steps([])
