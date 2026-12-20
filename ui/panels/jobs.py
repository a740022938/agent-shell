"""任务面板：后台任务和流程都在这里管，点鼠标就行。

两节：
  后台任务——勾上就跑、取消就停；右边写着「下次几点」「上次成没成」
  流程     ——点「跑一次」立刻排一次，点「删」清掉

数据只认文件（`data/jobs.json`、`data/flows/*.json`），面板只管显示和改。
所以模型在对话里建的任务，这里会自动冒出来；在这儿删掉的，模型也看得见。
"""
import re
import time

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox, QHBoxLayout, QInputDialog, QLabel, QPushButton, QSizePolicy,
    QVBoxLayout, QWidget,
)

from core import flows, jobs

_VAR = re.compile(r"\{\{\s*([^{}]+?)\s*\}\}")


class JobsPanel(QWidget):
    changed = Signal()          # 有增删改，外面刷新一下运行信息
    ask_model = Signal(str)     # 失败的任务「让它查这个错」→ 把整理好的话发给模型

    def __init__(self, parent=None):
        super().__init__(parent)
        v = QVBoxLayout(self)
        v.setContentsMargins(2, 2, 2, 2)
        v.setSpacing(5)

        self.summary = QLabel("")
        self.summary.setObjectName("toolsSummary")
        v.addWidget(self.summary)

        self._box = QVBoxLayout()
        self._box.setSpacing(3)
        v.addLayout(self._box)
        v.addStretch(1)

        self._tails: dict = {}          # 任务 id → 打开的日志窗（同一条只开一个）

        self.reload()

    # ---------- 拼界面 ----------

    def _clear(self) -> None:
        while self._box.count():
            item = self._box.takeAt(0)
            w = item.widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()

    def reload(self) -> None:
        self._clear()
        try:
            items = jobs.load()
            flows_ = flows.list_flows()
        except Exception:                      # noqa: BLE001  面板不该为读文件报错
            items, flows_ = [], []
        on = [j for j in items if j.get("enabled")]
        self.summary.setText(
            f"{len(on)} 个开着 · 任务 {len(items)} · 流程 {len(flows_)}")

        self._title("后台任务")
        if not items:
            self._hint("还没有任务。跟它说「每天九点跑整理下载夹」，这儿就有了。")
        for j in items:
            self._job_row(j)

        self._title("流程")
        if not flows_:
            self._hint("还没有流程。干完一遍说「存成流程」就有一条。")
        for f in flows_:
            self._flow_row(f)

    def _title(self, text: str) -> None:
        lb = QLabel(text)
        lb.setObjectName("groupTitle")
        self._box.addWidget(lb)

    def _hint(self, text: str) -> None:
        lb = QLabel(text)
        lb.setObjectName("muted")
        lb.setWordWrap(True)
        self._box.addWidget(lb)

    def _tiny(self, text: str, tip: str = "", act: str = "",
              row_id: str = "") -> QPushButton:
        b = QPushButton(text)
        b.setObjectName("tiny")
        b.setCursor(Qt.PointingHandCursor)
        b.setFixedHeight(22)
        if tip:
            b.setToolTip(tip)
        # 给按钮贴上「这行是谁、按了干嘛」——测试和自动化靠它精确取，
        # 不靠控件先后顺序（顺序会随文件名排序变，靠它取错过）
        if act:
            b.setProperty("act", act)
        if row_id:
            b.setProperty("row_id", str(row_id))
        return b

    def _job_row(self, j: dict) -> None:
        row = QWidget()
        h = QHBoxLayout(row)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(6)

        cb = QCheckBox(j.get("title") or jobs.describe(j))
        cb.setToolTip(jobs.describe(j))
        cb.setChecked(bool(j.get("enabled")))
        cb.toggled.connect(lambda on, jid=j.get("id"): self._toggle(jid, on))
        # 右栏能被拖到很窄。QCheckBox 的"最小宽度"就是它那行字的宽度，
        # 不给它 Ignored 的话，一路挤下去会把「看」「删」压出面板外面
        # （真机上撞过：按钮整片跑到边框外，点不着）。这里主动放弃宽度诉求，
        # 长标题由 Qt 自己截，完整文字留给 tooltip。
        cb.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        h.addWidget(cb, 1)

        when = QLabel(self._when_text(j))
        when.setObjectName("muted")
        when.setToolTip(self._last_text(j))
        # 让路的是标题，不是状态字：「成 / 败 / 12-19」这一小截才是扫一眼要看的，
        # 给它 Ignored 会被压成 0 宽、整行看不出成败。
        h.addWidget(when)

        # 「看」：日志尾巴（run 类）或上次结论（flow/watch 类）。
        # 全程不经过模型、不进对话，所以不烧 token——瞄一眼「到哪了」就该这么便宜
        look = self._tiny("看", "看它跑到哪了（不经过模型，不烧 token）",
                          act="tail", row_id=j.get("id") or "")
        look.clicked.connect(lambda _=False, jid=j.get("id"): self.open_tail(jid))
        h.addWidget(look)

        b = self._tiny("删", "删掉这个任务", act="del", row_id=j.get("id") or "")
        b.clicked.connect(lambda _=False, jid=j.get("id"): self._remove_job(jid))
        h.addWidget(b)
        self._box.addWidget(row)

    def _flow_row(self, f: dict) -> None:
        row = QWidget()
        h = QHBoxLayout(row)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(6)

        name = QLabel(f"{f['name']}  {f['steps']} 步")
        name.setObjectName("muted")
        name.setToolTip(f.get("note") or f.get("saved") or "")
        h.addWidget(name, 1)

        run = self._tiny("跑一次", "立刻排一次，结果会插进对话",
                         act="run", row_id=f["name"])
        run.clicked.connect(lambda _=False, n=f["name"]: self._run_once(n))
        h.addWidget(run)

        dele = self._tiny("删", "删掉这份流程文件", act="del", row_id=f["name"])
        dele.clicked.connect(lambda _=False, n=f["name"]: self._remove_flow(n))
        h.addWidget(dele)
        self._box.addWidget(row)

    @staticmethod
    def _when_text(j: dict) -> str:
        # 后台命令（run）没有「下次什么时候」，只有「这一趟怎么样了」。
        # 以前它落到下面那个「已停」，于是跑失败了面板上还是「已停」——和日志窗说的两回事。
        if j.get("kind") == "run":
            st = str(j.get("state") or "")
            when = float(j.get("ended") or j.get("started") or 0)
            tail = (" " + time.strftime("%m-%d %H:%M", time.localtime(when))) if when else ""
            if st == "running":
                return "在跑"
            if st == "done":
                return "成" + tail
            if st == "failed":
                return "败" + tail
            return "已停"
        if j.get("enabled") and j.get("next_ts"):
            return "下次 " + time.strftime("%H:%M", time.localtime(float(j["next_ts"])))
        last = j.get("last") or {}
        # 停用的行得先说「停了」，不然光看上次结果以为它还在跑
        head = "" if j.get("enabled") else "停 · "
        if last:
            mark = "成" if last.get("ok") else "败"
            return head + mark + " " + time.strftime(
                "%m-%d %H:%M", time.localtime(float(last.get("ts") or 0)))
        return "已停" if not j.get("enabled") else "未跑过"

    @staticmethod
    def _last_text(j: dict) -> str:
        last = j.get("last") or {}
        body = (last.get("text") or "").strip()
        return body[:300] if body else jobs.describe(j)

    # ---------- 动手 ----------

    def _toggle(self, jid: str, on: bool) -> None:
        jobs.set_enabled(jid, on)
        self.reload()
        self.changed.emit()

    def _remove_job(self, jid: str) -> None:
        jobs.remove(jid)
        self.reload()
        self.changed.emit()

    def open_tail(self, jid: str) -> None:
        """开「看跑到哪了」窗口。同一条任务只开一个，再点就把旧的提到前面。"""
        from ui.dialogs.job_log import JobLogDialog

        jid = str(jid or "")
        dlg = self._tails.get(jid)
        if dlg is not None:
            try:
                dlg.refresh()
                dlg.raise_()
                dlg.activateWindow()
                return
            except RuntimeError:               # 窗口已被销毁
                self._tails.pop(jid, None)
        dlg = JobLogDialog(jid, self, on_ask=self.ask_model.emit)
        dlg.setAttribute(Qt.WA_DeleteOnClose, True)
        dlg.destroyed.connect(lambda *_, k=jid: self._tails.pop(k, None))
        self._tails[jid] = dlg
        dlg.show()

    @staticmethod
    def _vars_of(name: str) -> list:
        """这份流程要哪些变量（`{{内容}}` 那种）——点「跑一次」得先问出值。"""
        try:
            flow = flows.load(name) or {}
        except Exception:                      # noqa: BLE001
            return []
        keys = []
        for st in flow.get("steps") or []:
            for v in st.values():
                if isinstance(v, str):
                    for k in _VAR.findall(v):
                        if k not in keys:
                            keys.append(k)
        return keys

    def _run_once(self, name: str) -> None:
        """立刻排一次——交给后台线程去跑，不在这儿等，界面不卡。"""
        vals = {}
        for k in self._vars_of(name):
            text, go = QInputDialog.getText(self, "跑流程", f"「{name}」要一个「{k}」：")
            if not go:
                return
            vals[k] = text
        try:
            jobs.add("flow", flow=name, vars=vals, temp=True,
                     when={"type": "once", "ts": time.time() + 1},
                     title=f"手动跑「{name}」")
        except Exception:                      # noqa: BLE001
            return
        self.reload()
        self.changed.emit()

    def _remove_flow(self, name: str) -> None:
        flows.delete(name)
        self.reload()
        self.changed.emit()
