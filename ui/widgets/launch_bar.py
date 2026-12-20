"""插头页最上面那块：本机启动器。

第八十四刀把「起引擎」从程序里拆出去以后，「怎么起」需要一个入口。
不是在程序里再做一个启停块，而是把用户桌面上的启动器挂上来：

    ● Strata 启动器   …\\strata\\launcher\\启动.vbs   [启动] [切过去] [探活] [移除]

点「启动」= 交给系统跑（`core.launchers.fire`），这儿不等输出、不看退出码、
也不留句柄。**然后等的是端点，不是进程**：配了探活地址就每 2 秒问一次 `/health`，
起来了把点刷绿、给一颗「切过去」；配了 `provider` 的话那颗按钮只改设置里那个下拉，
点保存才真生效——不在这里偷偷换掉正在用的端点。

所以这一块和「插头」是两种东西：插头是 Agent 多一双手，启动器是把别人的服务叫起来。
"""
from PySide6.QtCore import Qt, QThread, Signal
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
     "probe": "http://127.0.0.1:8080/v1",
     "provider": "strata"},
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


class _Wait(QThread):
    """点完「启动」以后等它就绪：每 2 秒问一次端点，最多 90 秒。

    等的是端点，不是进程——那个进程我们连句柄都没留，等不了它。
    `stop` 是给它一个体面的退路：页签关掉时别硬等到 90 秒才肯死。
    """

    done = Signal(int, bool, float, str)          # 序号, 起来了没, 等了多久, 最后一句

    def __init__(self, i: int, url: str, parent=None):
        super().__init__(parent)
        self.i = i
        self.url = url
        self._stop = False

    def stop(self) -> None:
        self._stop = True

    def run(self) -> None:
        okflag, secs, text = launchers.wait_ready(self.url, stop=lambda: self._stop)
        self.done.emit(self.i, okflag, secs, text)


class LauncherBar(QFrame):
    def __init__(self, cfg: dict, parent=None, on_switch=None):
        super().__init__(parent)
        self.setObjectName("panel")
        self.cfg = cfg
        self.on_switch = on_switch          # 「切过去」按下去以后谁去做（设置页那个下拉）
        self._dots: list[QLabel] = []
        self._switches: list[QPushButton] = []
        self._probe = None
        self._wait = None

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
        self._switches = []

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

            # 「切过去」平时藏着：只有真起来了（或压根没配探活、只能靠人看一眼）才露出来
            sw = QPushButton("切过去")
            sw.setObjectName("tiny")
            sw.setFixedWidth(64)
            sw.setToolTip("把设置里那个服务商换成它——点「保存」才真生效")
            sw.clicked.connect(lambda _=False, n=it["provider"]: self._switch(n))
            sw.hide()
            self._switches.append(sw)

            pv = QPushButton("探活")
            pv.setObjectName("tiny")
            pv.setFixedWidth(52)
            pv.setToolTip("它该监听的地址（如 http://127.0.0.1:8080/v1），填了就能自己判断起没起来")
            pv.clicked.connect(lambda _=False, p=it["path"]: self._set_probe(p))

            rm = QPushButton("移除")
            rm.setObjectName("tiny")
            rm.setToolTip("只是从这张清单里拿掉，不删那个文件")
            rm.clicked.connect(lambda _=False, p=it["path"]: self._del(p))

            line.addWidget(dot)
            line.addWidget(name)
            line.addWidget(path, 1)
            line.addWidget(go)
            line.addWidget(sw)
            line.addWidget(pv)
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
        """关页/退出前叫后台线程收工：线程还在跑就被析构，Qt 会直接把进程带走。"""
        t = self._probe
        if t is not None and t.isRunning():
            t.wait(ms)
        w = self._wait
        if w is not None and w.isRunning():
            w.stop()                        # 先打招呼，别硬等它那 90 秒
            w.wait(max(ms, 4000))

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
        if not it["probe"]:
            # 没有探活地址就没法替用户判断，只能让他自己看灯；这时候切换按钮直接给出来
            self._say(f"「{it['label']}」{msg}。没配探活地址，起没起来看主窗口顶栏那盏灯"
                      f"（它每 5 秒自己探一次）。")
            self._show_switch(i)
            return
        self._say(f"「{it['label']}」{msg}，正等它应答（每 2 秒问一次，最多 90 秒）…")
        self._watch(i, it["probe"])

    def _watch(self, i: int, url: str) -> None:
        """等它真的应答。等的是端点，不是进程——那个进程我们连句柄都没留。"""
        if self._wait is not None and self._wait.isRunning():
            self._wait.stop()
            self._wait.wait(4000)
        self._wait = _Wait(i, url, self)
        self._wait.done.connect(self._on_ready)
        self._wait.start()

    def _on_ready(self, i: int, okflag: bool, secs: float, text: str) -> None:
        items = launchers.entries(self.cfg)
        if 0 <= i < len(self._dots):
            self._paint_dot(self._dots[i], "ok" if okflag else "down", text)
        name = items[i]["label"] if 0 <= i < len(items) else "它"
        if okflag:
            self._say(f"✓「{name}」起来了（等了 {secs:g} 秒）。")
            self._show_switch(i)
        else:
            self._say(f"「{name}」还没起来（等了 {secs:g} 秒，最后一句：{text}）。"
                      f"引擎加载大模型慢的话，过一会儿看那个点或顶栏那盏灯。", bad=True)

    def _show_switch(self, i: int) -> None:
        """露「切过去」：只改设置里那个下拉，点保存才生效——不在背后换掉正在用的端点。"""
        items = launchers.entries(self.cfg)
        if not (0 <= i < len(items)) or not items[i]["provider"] or self.on_switch is None:
            return
        if i < len(self._switches):
            self._switches[i].show()

    def _switch(self, provider: str) -> None:
        if not provider or self.on_switch is None:
            return
        got = self.on_switch(provider)          # 设置页那边去切下拉，返回切成功没
        if got:
            self._say(f"已在「服务商」里选好 {provider}——点右下角「保存」才真换过去。")
        else:
            self._say(f"配置里没有叫 {provider} 的服务商，先在上面的「模型」页加一条。", bad=True)

    def _set_probe(self, path: str) -> None:
        """给这条填/改探活地址。填了才谈得上「等它就绪」和那盏灯。"""
        items = launchers.entries(self.cfg)
        cur = next((it["probe"] for it in items if it["path"] == path), "")
        url, ok = QInputDialog.getText(
            self, "它该监听的地址", "填 base_url（如 http://127.0.0.1:8080/v1），留空就是清掉：",
            text=cur)
        if not ok:
            return
        launchers.set_fields(self.cfg, path, probe=url)
        self._say("探活地址存下了。点「启动」它就会自己等就绪。" if url.strip()
                  else "探活地址清掉了：以后起没起来看主窗口顶栏那盏灯。")
        self.rebuild()

    def _del(self, path: str) -> None:
        if launchers.remove(self.cfg, path):
            self._say("已从清单里拿掉（那个文件还在原处，没删）。")
            self.rebuild()

    def _add(self, pre: dict) -> None:
        launchers.add(self.cfg, pre["label"], pre["path"],
                      pre.get("probe") or "", pre.get("provider") or "")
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
