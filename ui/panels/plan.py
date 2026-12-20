"""计划面板：本轮任务的步骤与进度。

数据来自模型调 update_plan —— 内核把它的返回值拆成 events.PLAN 发过来，
这里只负责显示：顶部一行进度，下面一步一行，正在做的那步高亮。

第七十五刀把话改成人话：原来写「1/3 完成 · 正在做：xxx」，读的人得先把两个数
对一遍；现在直接说「第 2 步 / 共 3 步 · 打包成 归档.zip」。符号也配了图例行，
○◐● 这排东西没人天生认得。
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

        # 图例：○◐● 这排符号本身没人看得懂，摆一行小字说明白。
        # 只在真有步骤时出现——空的时候多一行解释等于多一行噪音。
        self._legend = QLabel("○ 待  ·  ◐ 在做  ·  ● 完  ·  – 跳过")
        self._legend.setObjectName("muted")
        self._legend.setWordWrap(True)
        self._legend.hide()
        self._v.addWidget(self._legend)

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
        self._legend.setVisible(bool(steps))

        if not steps:
            self._progress = ""
            self.changed.emit()
            return

        total = len(steps)
        done = sum(1 for s in steps if s.get("state") in ("done", "skip"))
        doing = next((s for s in steps if s.get("state") == "doing"), None)

        self._progress = (progress or f"{done}/{total}").split(" ")[0]
        # 「1/3 完成 · 正在做：xxx」是账本写法，读的人得先把两个数对一遍。
        # 换成人话：说清「现在在做第几步、这一步要干什么」。
        if doing:
            idx = steps.index(doing) + 1
            line = f"第 {idx} 步 / 共 {total} 步 · {doing.get('text', '')}"
        elif done >= total:
            line = f"{total} 步全做完了"
        else:
            line = f"已做 {done} 步 / 共 {total} 步"
        self._head.setText(line)

        # 步骤插在图例**之前**：图例是这摞行的小尾巴，跑到最后一行下面才对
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
            self._v.insertWidget(self._v.indexOf(self._legend), lb)
            self._rows.append(lb)

        if note:
            n = QLabel(f"↳ {note}")
            n.setObjectName("planNote")
            n.setWordWrap(True)
            self._v.insertWidget(self._v.indexOf(self._legend), n)
            self._rows.append(n)

        self.changed.emit()

    def progress_text(self) -> str:
        return self._progress

    def clear(self) -> None:
        self.set_steps([])
