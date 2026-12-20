"""插头页最上面那块：本机启动器。

第八十四刀把「起引擎」从程序里拆出去以后，「怎么起」需要一个入口。
不是在程序里再做一个启停块，而是把用户桌面上的启动器挂上来：

    ● Strata 启动器   …\\strata\\launcher\\启动.vbs   [启动] [移除]

点「启动」= 交给系统跑（`core.launchers.fire`），这儿不等输出、不看退出码、
也不留句柄——起没起来看左边那个点，或者看主窗口顶栏那盏灯（它每 5 秒自己探）。
所以这一块和「插头」是两种东西：插头是 Agent 多一双手，启动器是把别人的服务叫起来。
"""
from PySide6.QtCore import Qt, QThread, QTimer, Signal
from PySide6.QtWidgets import (
    QFileDialog, QFrame, QHBoxLayout, QInputDialog, QLabel, QMenu,
    QPushButton, QVBoxLayout, QWidget,
)

from core import launchers

# 「＋ 加一个」里那几样机器上真有的。只列真路径，猜路径比留空更坑。
PRESETS = [
    {"label": "Strata 启动器",
     "hint": "起 Strata 引擎（8080）",
     "path": r"C:\AI-Models\strata\launcher\启动.vbs",
     "probe": "http://127.0.0.1:8080/v1"},
]

# 点灯：和顶栏那盏灯同一套语义（绿=在线、黄=加载中、红=应答不对、灰=没配/没起）
_DOT = {"ok": "●", "loading": "●", "error": "●", "down": "●", "": "○"}


class _Elide(QLabel):
    """长路径别顶掉按钮：显示时按当前宽度掐尾巴，鼠标停上去看全的。

    不用 setText 自己算，是因为窗口一大一小它就过时了——这里跟着 resize 重算。
    """

    def __init__(self, text: str, parent=None):
        super().__init__(parent)
        self._full = text
        self.setToolTip(text)
        self.setText(text)

    def resizeEvent(self, e) -> None:               # noqa: N802
        super().resizeEvent(e)
        fm = self.fontMetrics()
        self.setText(fm.elidedText(self._full, Qt.ElideMiddle, max(40, self.width())))


class _Probe(QThread):
    """后台探一遍，别让界面卡在这里等端口。"""

    done = Signal(list)                     # [(序号, 状态, 一句话)]

    def __init__(self, rows: list, parent=None):
        super().__init__(parent)
        self.rows = list(rows)

    def run(self) -> None:
        out = []
        for i, r in enumerate(self.rows):
            kind, text = launchers.probe(r.get("probe") or "")
            if kind:
                out.append((i, kind, text))
        self.done.emit(out)


class LauncherBar(QFrame):
    def __init__(self, cfg: dict, parent=None):
        super().__init__(parent)
        self.setObjectName("panel")
        self.cfg = cfg
        self._dots: list[QLabel] = []
        self._probe = None

        box = QVBoxLayout(self)
        box.setContentsMargins(9, 7, 9, 8)
        box.setSpacing(5)

        head = QHBoxLayout()
        head.setSpacing(8)
        title = QLabel("本机启动器")
        title.setObjectName("cardZh")
        hint = QLabel("点了就交给它自己起 · 这儿不等、也不杀")
        hint.setObjectName("muted")
        add = QPushButton("＋ 加一个")
        add.setObjectName("tiny")
        add.setToolTip("挂一个桌面快捷方式 / .vbs / .bat / .exe 上来")
        menu = QMenu(add)
        for pre in PRESETS:
            act = menu.addAction(f"{pre['label']}　·　{pre['hint']}")
            act.triggered.connect(lambda _=False, p=pre: self._add(p))
        menu.addSeparator()
        menu.addAction("选一个文件…").triggered.connect(self._add_file)
        add.setMenu(menu)
        head.addWidget(title)
        head.addWidget(hint, 1)
        head.addWidget(add)
        box.addLayout(head)

        self.rows = QVBoxLayout()
        self.rows.setSpacing(4)
        box.addLayout(self.rows)

        self.status = QLabel("")
        self.status.setObjectName("muted")
        self.status.setWordWrap(True)
        box.addWidget(self.status)

        self.rebuild()

    # ---------- 画 ----------

    def rebuild(self) -> None:
        while self.rows.count():
            it = self.rows.takeAt(0)
            w = it.widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()
        self._dots = []

        items = launchers.entries(self.cfg)
        if not items:
            empty = QLabel("还没配。点「＋ 加一个」——桌面那个快捷方式挂上来，"
                           "以后想启动哪些服务都从这儿点。")
            empty.setObjectName("muted")
            empty.setWordWrap(True)
            self.rows.addWidget(empty)
            return

        for i, it in enumerate(items):
            row = QWidget()
            line = QHBoxLayout(row)
            line.setContentsMargins(0, 0, 0, 0)
            line.setSpacing(7)

            dot = QLabel(_DOT[""])
            dot.setObjectName("lamp")
            dot.setProperty("state", "down")
            dot.setToolTip("还没探过" if it["probe"] else "没配探活地址：起没起来看主窗口顶栏那盏灯")
            dot.setFixedWidth(14)
            self._dots.append(dot)

            name = QLabel(it["label"])
            name.setObjectName("cardZh")
            name.setToolTip(it["path"])

            path = _Elide(it["path"])
            path.setObjectName("muted")
            path.setMinimumWidth(80)

            go = QPushButton("启动")
            go.setObjectName("tiny")
            go.setFixedWidth(52)
            go.setToolTip("交给系统跑起来（等同双击它）")
            go.clicked.connect(lambda _=False, k=i: self._start(k))

            rm = QPushButton("移除")
            rm.setObjectName("tiny")
            rm.setToolTip("只是从这张清单里拿掉，不删那个文件")
            rm.clicked.connect(lambda _=False, p=it["path"]: self._del(p))

            line.addWidget(dot)
            line.addWidget(name)
            line.addWidget(path, 1)
            line.addWidget(go)
            line.addWidget(rm)
            self.rows.addWidget(row)

        self._refresh_dots()

    def _paint_dot(self, lab: QLabel, kind: str, tip: str) -> None:
        lab.setText(_DOT.get(kind, "○"))
        lab.setToolTip(tip)
        lab.setProperty("state", kind or "down")
        # 动态属性改了得自己 repolish，否则颜色不跟着变
        lab.style().unpolish(lab)
        lab.style().polish(lab)

    def _say(self, text: str, bad: bool = False) -> None:
        self.status.setObjectName("notice" if bad else "muted")
        self.status.style().unpolish(self.status)
        self.status.style().polish(self.status)
        self.status.setText(text)

    # ---------- 探活 ----------

    def _refresh_dots(self) -> None:
        items = launchers.entries(self.cfg)
        todo = [(i, it) for i, it in enumerate(items) if it["probe"]]
        if not todo or len(self._dots) != len(items):
            return
        if self._probe is not None and self._probe.isRunning():
            return                                   # 上一轮还没回来，别叠着起
        rows = [it for _, it in todo]
        self._probe = _Probe(rows, self)
        self._probe.done.connect(lambda res, idx=[i for i, _ in todo]: self._on_probed(res, idx))
        self._probe.start()

    def _on_probed(self, res: list, idx: list) -> None:
        for k, kind, text in res:
            if 0 <= k < len(idx) and idx[k] < len(self._dots):
                self._paint_dot(self._dots[idx[k]], kind, text)

    def shutdown(self, ms: int = 3000) -> None:
        """关页/退出前叫探活线程收工：线程还在跑就被析构，Qt 会直接把进程带走。"""
        t = self._probe
        if t is not None and t.isRunning():
            t.wait(ms)

    # ---------- 动 ----------

    def _start(self, i: int) -> None:
        items = launchers.entries(self.cfg)
        if not (0 <= i < len(items)):
            return
        it = items[i]
        ok, msg = launchers.fire(it["path"])
        if not ok:
            self._say(f"「{it['label']}」{msg}", bad=True)
            return
        self._say(f"「{it['label']}」{msg}。起没起来看左边的点，"
                  f"或者主窗口顶栏那盏灯（它每 5 秒自己探一次）。")
        # 给它两秒半，然后自己看一眼——用户不用手动再点一次
        QTimer.singleShot(2500, self._refresh_dots)

    def _del(self, path: str) -> None:
        if launchers.remove(self.cfg, path):
            self._say("已从清单里拿掉（那个文件还在原处，没删）。")
            self.rebuild()

    def _add(self, pre: dict) -> None:
        launchers.add(self.cfg, pre["label"], pre["path"], pre.get("probe") or "")
        self._say(f"已加上「{pre['label']}」。保存后才写进 config.json。")
        self.rebuild()

    def _add_file(self) -> None:
        p, _ = QFileDialog.getOpenFileName(
            self, "选一个启动器", "",
            "启动器 (*.lnk *.vbs *.bat *.cmd *.exe);;所有文件 (*)")
        if not p:
            return
        name, ok = QInputDialog.getText(
            self, "给它起个名", "名字（清单里显示这个）：",
            text=launchers._stem(p))
        if not ok:
            return
        launchers.add(self.cfg, name, p)
        self._say("已加上。没填探活地址的话，起没起来看主窗口顶栏那盏灯。")
        self.rebuild()
