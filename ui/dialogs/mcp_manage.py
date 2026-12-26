"""插头管理：加/删/改、探测工具、逐个配权限。

“插头”就是原来的 MCP server——一个能自己长出工具的外挂进程。
改叫插头是因为界面上的问题只有一个：「这东西插上去，Agent 多了几只手」。
工具箱是插头，浏览器是插头，以后写的任何 stdio server 也是插头。

同一份界面能用两种方式挂出来：
- `McpDialog(cfg)`             独立对话框（侧栏那个按钮走这条）
- `McpDialog(cfg, embed=True)` 设置里的「插头」页签（保存交给设置统一管）

以前加一台得手改 config.json（命令、参数、工具权限三层嵌套），错一个引号
整块失效。现在把同一份数据摆成界面：左边清单，右边详情，权限表点着改。
"""
import os

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDialog, QDialogButtonBox,
    QFileDialog, QFormLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
    QListWidget, QListWidgetItem, QMenu, QMessageBox, QPlainTextEdit,
    QPushButton, QSpinBox, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from core import config, mcpcfg
from ui.widgets.launch_bar import LauncherBar

ROLE = Qt.UserRole

# 「＋ 添加」里那几样常备插头。
# 只填机器上真实存在的东西，填错的留给探测去报错——猜路径比留空更坑。
PRESETS = {
    "media": {
        "label": "多媒体工具箱",
        "hint": "配音 / 音乐 / 图片超清 / 视频超分…工具箱加新页这边自动多一个工具",
        "name": "media",
        "spec": {
            "command": r"E:\AI\工具箱Pro\venv\Scripts\python.exe",
            "args": [r"D:\agent-shell\mcp\media_server.py"],
            "cwd": r"E:\AI\工具箱Pro",
            "enabled": True,
            "mode": "write",
            "timeout": 3600,
            "desc": "多媒体工具箱：配音、音乐、图片超清、视频超分压缩抠像、批量，共 10 个工具",
        },
    },
    "browser": {
        "label": "浏览器",
        "hint": "开网页 / 读正文 / 点按钮 / 填表单 / 截图 / 下载上传",
        "name": "browser",
        "spec": {
            "command": r"D:\agent-shell\venv\Scripts\python.exe",
            "args": [r"D:\agent-shell\mcp\browser_server.py", "--port", "9222"],
            "enabled": True,
            "mode": "read",
            "timeout": 150,
            # 读页面不用批，动手的（点/填/下载/上传）单独提到标准，跑 JS 给执行
            "tool_modes": {"click": "write", "fill": "write", "back": "write",
                           "js": "exec", "note_site": "write",
                           "switch_tab": "write", "close_tab": "write",
                           "download": "write", "upload": "write"},
            "desc": "浏览器自动化（本机 Edge，独立 profile）",
        },
    },
    "freedl": {
        "label": "FreeDL 下载器",
        "hint": "搜模型 / 解析链接 / 下视频和模型 / 看进度 / 停续取消",
        "name": "freedl",
        # 它自己就是个本地 HTTP 服务，插头只是转发 —— 所以 FreeDL 不开也能接，
        # 真要用的时候插头会把它拉起来。
        "spec": {
            "command": r"D:\agent-shell\venv\Scripts\python.exe",
            "args": [r"D:\agent-shell\mcp\freedl_server.py"],
            "enabled": True,
            "mode": "read",                   # 默认只读：搜、解析、看队列随便看
            # 动手的三样单独提到标准；不抢显卡，但会改磁盘
            "tool_modes": {"add_download": "write", "job_action": "write",
                           "open_folder": "write"},
            "timeout": 900,                   # add_download 带 wait 时会一直等到下完
            # 插头本身永远连得上（它只转发），真正要看的是下载器进程在不在。
            # 端口不写死：跟着 FreeDL 自己的 app/config.json 走，那边改端口这盏灯自己跟过去。
            "health": {"url": "http://127.0.0.1:{port}/api/ping",
                       "port_of": os.path.expanduser("~/FreeDL/app/config.json"),
                       "label": "下载器"},
            "desc": "FreeDL 下载器：搜模型、解析链接、下载、看进度、停续取消、查历史，共 8 个工具",
        },
    },
    "disk": {
        "label": "磁盘清理",
        "hint": "扫一遍看哪儿胖 / 按编号清到回收站 / 打开报告",
        "name": "disk",
        # 扫描只读不动写；clean 才动盘，而且只认上次扫出来的编号
        "spec": {
            "command": r"D:\agent-shell\venv\Scripts\python.exe",
            "args": [r"D:\agent-shell\mcp\disk_server.py"],
            "enabled": True,
            "mode": "read",
            "tool_modes": {"clean": "write", "open_folder": "write"},
            "timeout": 300,                   # deep 模式要扫各盘一级目录，给宽点
            "desc": "磁盘清理：扫一遍出清单（4 档判定）、按编号清到回收站、打开报告目录，共 3 个工具",
        },
    },
}


class ProbeWorker(QThread):
    """连一次 server 问工具清单。连不上不算错，界面照用。

    顺手探一下 health：有些插头只是转发层，插头进程永远连得上，
    但背后真干活的服务可能没起——这一行小字就是给那种情况看的。
    """
    done = Signal(str, list, str, str)       # 名字、工具、错误、背后的服务

    def __init__(self, name: str, spec: dict, parent=None):
        super().__init__(parent)
        self.name = name
        self.spec = spec

    def run(self) -> None:
        tools, err = mcpcfg.discover(self.name, self.spec, config.DATA_DIR / "logs")
        extra = mcpcfg.probe_health(self.spec)
        self.done.emit(self.name, tools, err, extra)


class McpDialog(QDialog):
    def __init__(self, cfg: dict, parent=None, embed: bool = False, on_switch=None):
        super().__init__(parent)
        self.embed = embed
        self.setWindowTitle("插头")
        if embed:
            # 塞进设置页签里用：它不是窗口，别自带标题栏和边距
            self.setWindowFlags(Qt.Widget)
            self.setContentsMargins(0, 0, 0, 0)
        else:
            self.setMinimumSize(820, 560)
            self.resize(920, 720)             # 参数/命令一行放得下，工具表也够高
        self.cfg = cfg                        # 直接改调用方这份（上层会 save + 重连）
        self.servers = mcpcfg.servers_of(self.cfg)
        self.mcp_changed = False
        self._before = repr(sorted((n, mcpcfg.clean(s)) for n, s in self.servers.items()))
        self._cur = ""                        # 正在编辑哪台
        self._probe = None
        self._dirty_guard = False

        root = QVBoxLayout(self)
        pad = 0 if embed else 9
        root.setContentsMargins(pad, pad, pad, pad)
        root.setSpacing(6)              # 启动器那块和下面的插头清单得隔开一点，否则像连在一起
        # --- 最上面那块：本机启动器 ---
        # 和「插头」同页是有意的：插头是给 Agent 加手，启动器是把外面那个服务叫起来，
        # 两者都归「这个程序之外的进程」——用户要管只记一个入口，别散在设置各处。
        # 点「启动」只负责交出去，起没起来看探活的点或顶栏那盏灯（第八十四刀定的边界）。
        self.launch = LauncherBar(self.cfg, self, on_switch=on_switch)
        root.addWidget(self.launch)
        tip = QLabel("插头 = 一个外挂进程 = 一组工具。插上一个，Agent 就多一双手。\n"
                     "改完点保存会写回 config.json；真改动了会自动重连，没改就不重连。")
        tip.setObjectName("muted")
        root.addWidget(tip)
        body = QHBoxLayout()
        body.setSpacing(10)
        root.addLayout(body, 1)

        # --- 左：清单
        left = QVBoxLayout()
        self.list = QListWidget()
        self.list.setObjectName("mcpList")
        self.list.setMinimumWidth(200)
        self.list.currentItemChanged.connect(self._on_pick)
        left_title = QLabel("已插上的")
        left_title.setObjectName("sideTitle")
        left.addWidget(left_title)
        left.addWidget(self.list, 1)
        brow = QHBoxLayout()
        add = QPushButton("＋ 添加插头")
        add.setObjectName("ghost")
        add.setToolTip("从常备的开始，或者插一个空的自己填")
        # 带菜单的按钮点了只会弹菜单（clicked 不触发），所以空白那项也放进菜单里
        menu = QMenu(add)
        for key, pre in PRESETS.items():
            act = menu.addAction(f"{pre['label']}　·　{pre['hint']}")
            act.triggered.connect(lambda _=False, k=key: self._add_preset(k))
        menu.addSeparator()
        menu.addAction("空白插头（自己填命令）").triggered.connect(self._add)
        add.setMenu(menu)
        rm = QPushButton("－ 拔掉")
        rm.setObjectName("ghost")
        rm.setToolTip("拔掉后它的工具立刻从工具列表里消失")
        rm.clicked.connect(self._del)
        brow.addWidget(add, 1)
        brow.addWidget(rm, 1)
        left.addLayout(brow)
        body.addLayout(left)

        # --- 右：详情
        right = QVBoxLayout()
        form = QFormLayout()
        self.name = QLineEdit()
        self.name.setPlaceholderText("如 media（它的工具会叫 mcp__media__*）")
        self.cmd = QLineEdit()
        self.cmd.setPlaceholderText("启动 server 的程序，如 ...\\python.exe")
        cmd_btn = QPushButton("浏览")
        cmd_btn.setObjectName("tiny")
        cmd_btn.clicked.connect(lambda: self._pick_file(self.cmd))
        cmdrow = QHBoxLayout()
        cmdrow.setContentsMargins(0, 0, 0, 0)
        cmdrow.addWidget(self.cmd, 1)
        cmdrow.addWidget(cmd_btn)
        cmdwrap = QWidget()
        cmdwrap.setLayout(cmdrow)

        self.args = QPlainTextEdit()
        self.args.setPlaceholderText("一行一个参数，如\nmcp/browser_server.py\n--port\n9222")
        self.args.setFixedHeight(66)          # 一行脚本 + 两三个开关就够，再多是空着占地方

        self.cwd = QLineEdit()
        self.cwd.setPlaceholderText("可选：server 的工作目录")
        cwd_btn = QPushButton("浏览")
        cwd_btn.setObjectName("tiny")
        cwd_btn.clicked.connect(lambda: self._pick_dir(self.cwd))
        cwdrow = QHBoxLayout()
        cwdrow.setContentsMargins(0, 0, 0, 0)
        cwdrow.addWidget(self.cwd, 1)
        cwdrow.addWidget(cwd_btn)
        cwdwrap = QWidget()
        cwdwrap.setLayout(cwdrow)

        self.mode = QComboBox()
        for m in mcpcfg.MODES:
            self.mode.addItem(mcpcfg.MODE_LABELS[m], m)
        self.mode.setToolTip("这台 server 的工具默认给哪一档。个别工具在下面的表里单独调")
        self.timeout = QSpinBox()
        self.timeout.setRange(1, 3600)
        self.timeout.setValue(120)            # 空表单时别显示「1 秒」，那是下限不是默认
        self.timeout.setSuffix(" 秒")
        self.enabled = QCheckBox("启用（不勾就整台不加载）")
        self.desc = QLineEdit()
        self.desc.setPlaceholderText("一句话说明它是干什么的，会显示在工具列表里")

        form.addRow("名字", self.name)
        form.addRow("命令", cmdwrap)
        form.addRow("参数", self.args)
        form.addRow("工作目录", cwdwrap)
        form.addRow("默认权限", self.mode)
        form.addRow("超时", self.timeout)
        form.addRow("说明", self.desc)
        form.addRow("", self.enabled)
        right.addLayout(form)

        prow = QHBoxLayout()
        self.probe_btn = QPushButton("探测工具")
        self.probe_btn.setToolTip("真的启动一次，问它提供哪些工具——权限表按真实清单填")
        self.probe_btn.clicked.connect(self._start_probe)
        self.probe_hint = QLabel("")
        self.probe_hint.setObjectName("muted")
        self.health_hint = QLabel("")
        self.health_hint.setObjectName("muted")
        self.health_hint.setToolTip("配了 health 的插头才有这一行：背后那个服务在不在")
        prow.addWidget(self.probe_btn)
        prow.addWidget(self.probe_hint, 1)
        prow.addWidget(self.health_hint)
        right.addLayout(prow)

        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["工具", "权限", "说明"])
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(24)   # 默认行高太肥，一屏放不下几个
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        h = self.table.horizontalHeader()
        h.setSectionResizeMode(0, QHeaderView.Interactive)
        h.setSectionResizeMode(1, QHeaderView.Interactive)
        h.setSectionResizeMode(2, QHeaderView.Stretch)
        self.table.setColumnWidth(0, 150)
        # 权限列：按钮铺满格子，给到刚好放下「标准」就行，别占说明的地
        self.table.setColumnWidth(1, 92)
        h.setMinimumSectionSize(60)
        table_title = QLabel("工具权限（和默认档一样的不单独记）")
        table_title.setObjectName("sideTitle")
        right.addWidget(table_title)
        right.addWidget(self.table, 1)
        body.addLayout(right, 1)

        if not embed:
            bb = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
            bb.button(QDialogButtonBox.Save).setText("保存")
            bb.button(QDialogButtonBox.Cancel).setText("取消")
            bb.accepted.connect(self._save)
            bb.rejected.connect(self.reject)
            root.addWidget(bb)

        self._refresh_list()

    # ---------- 清单 ----------

    def _refresh_list(self, select: str = "") -> None:
        self.list.blockSignals(True)
        self.list.clear()
        for name, spec in sorted(self.servers.items()):
            # 开头那个点是「插着没插着」：实心 = 启用，空心 = 停用
            dot = "○" if spec.get("enabled", True) is False else "●"
            it = QListWidgetItem(f"{dot} {name}\n{mcpcfg.summary(spec)}")
            it.setData(ROLE, name)
            self.list.addItem(it)
        self.list.blockSignals(False)
        # 选中必须在信号恢复之后：setCurrentRow 要触发 _on_pick 才会载入右边详情。
        # 没指定就选第一台——打开页面右边空着，等于让人先自己点一下。
        if select:
            for r in range(self.list.count()):
                if self.list.item(r).data(ROLE) == select:
                    self.list.setCurrentRow(r)
                    break
        elif self.list.count() and self.list.currentRow() < 0:
            self.list.setCurrentRow(0)

    def _sync_item(self, name: str) -> None:
        """改完一台，左边那行的小字（命令 / 权限）跟着变。"""
        for r in range(self.list.count()):
            it = self.list.item(r)
            if it.data(ROLE) == name:
                spec = self.servers.get(name) or {}
                dot = "○" if spec.get("enabled", True) is False else "●"
                it.setText(f"{dot} {name}\n{mcpcfg.summary(spec)}")
                return

    def _on_pick(self, cur, _prev) -> None:
        if cur is None:
            return
        name = cur.data(ROLE)
        if name == self._cur:
            return
        self._stash()                          # 先把上一台的改动收进内存
        self._load(name)

    def _load(self, name: str) -> None:
        spec = self.servers.get(name) or mcpcfg.default()
        self._cur = name
        self._dirty_guard = True
        self.name.setText(name)
        self.cmd.setText(str(spec.get("command") or ""))
        self.args.setPlainText("\n".join(str(a) for a in (spec.get("args") or [])))
        self.cwd.setText(str(spec.get("cwd") or ""))
        self.desc.setText(str(spec.get("desc") or ""))
        for box in (self.name, self.cmd, self.cwd, self.desc):
            # 长文本 QLineEdit 会滚到末尾，一打开就只看见后半截，回行首
            box.setCursorPosition(0)
        self.enabled.setChecked(spec.get("enabled", True) is not False)
        i = self.mode.findData(spec.get("mode") or "read")
        self.mode.setCurrentIndex(max(0, i))
        try:
            self.timeout.setValue(int(float(spec.get("timeout") or 120)))
        except (TypeError, ValueError):
            self.timeout.setValue(120)
        self._fill_table(mcpcfg.tool_modes_table(spec, None))
        self.probe_hint.setText("（还没探测；探测一次才知道它有哪些工具）")
        self._set_health("")                   # 上一台的灯别留在这一台上
        self._dirty_guard = False

    def _edit_spec(self) -> dict:
        """按界面当前内容拼出 spec（不写盘、不改 servers）。"""
        spec = dict(self.servers.get(self._cur) or {})
        spec["command"] = self.cmd.text().strip()
        spec["args"] = [ln.strip() for ln in self.args.toPlainText().splitlines()
                        if ln.strip()]
        spec["cwd"] = self.cwd.text().strip()
        spec["desc"] = self.desc.text().strip()
        spec["enabled"] = self.enabled.isChecked()
        spec["mode"] = self.mode.currentData()
        spec["timeout"] = self.timeout.value()
        rows = []
        for r in range(self.table.rowCount()):
            w = self.table.item(r, 0)
            c = self.table.cellWidget(r, 1)
            if w is None or c is None:
                continue
            rows.append((w.text(), c.property("mode") or "read", ""))
        mcpcfg.apply_tool_modes(spec, rows)
        return spec

    def _stash(self) -> None:
        """把界面上的改动收进内存字典（不校验，切走也能保住）。"""
        if not self._cur or self._cur not in self.servers:
            return
        self.servers[self._cur] = self._edit_spec()
        self._sync_item(self._cur)

    # ---------- 权限表 ----------

    def _fill_table(self, rows) -> None:
        self.table.setRowCount(0)
        for name, mode, note in rows:
            r = self.table.rowCount()
            self.table.insertRow(r)
            self.table.setItem(r, 0, QTableWidgetItem(name))
            self.table.setCellWidget(r, 1, self._mode_button(mode))
            item = QTableWidgetItem(note or "")
            item.setToolTip(note or "")
            self.table.setItem(r, 2, item)
        if not rows:
            self.table.insertRow(0)
            it = QTableWidgetItem("（这台还没配工具级权限——点上面的「探测工具」按真实清单填）")
            it.setForeground(Qt.gray)
            self.table.setItem(0, 0, it)
            self.table.setSpan(0, 0, 1, 3)

    def _mode_button(self, mode: str) -> QPushButton:
        """一格权限：点一下在 只读 → 标准 → 执行 之间循环。
        表格里塞 QComboBox 会在窄列里把「标准」折成两行，按钮没这毛病。"""
        mode = mode if mode in mcpcfg.MODES else "read"
        btn = QPushButton(mcpcfg.MODE_LABELS[mode])
        btn.setObjectName("modeBtn")
        btn.setProperty("mode", mode)
        btn.setCursor(Qt.PointingHandCursor)
        btn.setToolTip("点一下换一档：只读 → 标准 → 执行 → 只读")
        btn.clicked.connect(lambda _=False, b=btn: self._cycle_mode(b))
        return btn

    @staticmethod
    def _cycle_mode(btn: QPushButton) -> None:
        cur = btn.property("mode") or "read"
        nxt = mcpcfg.MODES[(mcpcfg.MODES.index(cur) + 1) % len(mcpcfg.MODES)] \
            if cur in mcpcfg.MODES else "read"
        btn.setProperty("mode", nxt)
        btn.setText(mcpcfg.MODE_LABELS[nxt])
        btn.style().unpolish(btn)             # 让按档位写的样式重新生效
        btn.style().polish(btn)

    # ---------- 探测 ----------

    def _start_probe(self) -> None:
        if self._probe and self._probe.isRunning():
            return
        spec = self._edit_spec()
        name = self.name.text().strip() or self._cur or "probe"
        err = mcpcfg.validate(name, spec)
        if err:
            QMessageBox.warning(self, "还差点东西", err)
            return
        self._stash()
        self.probe_btn.setEnabled(False)
        self.probe_hint.setText("正在启动…")
        self._probe = ProbeWorker(name, spec, self)
        self._probe.done.connect(self._on_probe)
        self._probe.start()

    def _on_probe(self, name: str, tools: list, err: str, health: str = "") -> None:
        # 探测是后台线程，回来时用户可能已经切到别的插头了——别把别人的表冲了。
        # 判据不能只看 _cur：改完名字还没保存时，界面上的名字和 _cur 本来就不一样，
        # 那台正是用户在看的那台，结果得填进去。
        if name not in (self._cur, self.name.text().strip()):
            return
        self.probe_btn.setEnabled(True)
        self._set_health(health)
        if err:
            self.probe_hint.setText(f"连不上：{err[:120]}")
            return
        self.probe_hint.setText(f"连上了，{len(tools)} 个工具")
        spec = self.servers.get(self._cur) or {}
        keep = {n: m for n, m, *_ in mcpcfg.tool_modes_table(spec, None)}
        rows = mcpcfg.tool_modes_table(spec, tools)
        # 已配过的权限优先保留（探测不该把人的设置冲掉）
        rows = [(n, keep.get(n, m), note) for n, m, note in rows]
        self._fill_table(rows)

    def _set_health(self, text: str) -> None:
        """背后那个服务在不在。没配 health 的插头这里一直是空的。"""
        self.health_hint.setText(("● " + text) if text else "")
        self.health_hint.setObjectName(
            "healthOn" if text.endswith("在线") or "在线（" in text else "healthOff")
        self.health_hint.style().unpolish(self.health_hint)
        self.health_hint.style().polish(self.health_hint)

    # ---------- 增删保存 ----------

    def _add(self) -> None:
        self._stash()
        name = mcpcfg.new_name(self.servers)
        self.servers[name] = mcpcfg.default()
        self.mcp_changed = True
        self._refresh_list(select=name)
        self._cur = ""
        self._load(name)
        self.name.setFocus()
        self.name.selectAll()

    def _add_preset(self, key: str) -> None:
        """插一个常备插头：命令/参数/超时/权限都填好，插上就顺手探一次。"""
        pre = PRESETS.get(key)
        if not pre:
            return
        self._stash()
        name = pre["name"]
        if name in self.servers:
            # 已经插着就别覆盖——用户可能在那儿调过权限
            self._refresh_list(select=name)
            QMessageBox.information(self, "已经插着了",
                                    f"「{name}」已经在清单里，直接编辑就行。")
            return
        spec = mcpcfg.default()
        spec.update(pre["spec"])
        self.servers[name] = spec
        self.mcp_changed = True
        self._cur = ""
        self._refresh_list(select=name)
        self._load(name)
        self._start_probe()                   # 真探一次，权限表按真实清单铺开

    def _del(self) -> None:
        it = self.list.currentItem()
        if it is None:
            return
        name = it.data(ROLE)
        ok = QMessageBox.question(self, "删掉这台？",
                                  f"「{name}」会从配置里移除，它的工具也不再出现。")
        if ok != QMessageBox.Yes:
            return
        self.servers.pop(name, None)
        self._cur = ""
        self.mcp_changed = True
        self._refresh_list()
        if self.list.count():
            self.list.setCurrentRow(0)        # 触发 _on_pick，顺手载入下一台
        else:
            self.table.setRowCount(0)
            self.name.clear()
            self.cmd.clear()
            self.args.clear()
            self.cwd.clear()
            self.desc.clear()

    def flush(self) -> bool:
        """收摊：把界面上的改动校验完写回 cfg。没通过就弹窗并留在原地。

        独立对话框和设置页签共用这一条——设置页的「保存」会先调它，
        通不过就不许关窗，免得用户以为存上了其实写的是半截配置。
        """
        self._stash()
        # 启动器那边的探活线程还在跑就被析构的话，Qt 会直接把进程带走
        self.launch.shutdown()
        # 改名要单独处理：键变了，还得防重名
        new = self.name.text().strip()
        if self._cur and new and new != self._cur:
            if new in self.servers:
                self.name.setFocus()
                self.name.selectAll()
                QMessageBox.warning(self, "名字撞了", f"已经有一个叫「{new}」的插头了")
                return False
            spec = self.servers.pop(self._cur)
            self.servers[new] = spec
            self._cur = new
            self.mcp_changed = True
        for name, spec in list(self.servers.items()):
            err = mcpcfg.validate(name, spec)
            if err:
                QMessageBox.warning(self, f"「{name}」还差点东西", err)
                self._refresh_list(select=name)
                self._load(name)
                return False
        self.cfg.setdefault("mcp", {})["servers"] = {
            n: mcpcfg.clean(s) for n, s in self.servers.items()}
        # 真改过才重连：只是打开看一眼、点保存，不该白拉一遍进程
        after = repr(sorted((n, s) for n, s in self.cfg["mcp"]["servers"].items()))
        self.mcp_changed = self.mcp_changed or after != self._before
        return True

    def _save(self) -> None:
        """独立对话框的「保存」：过了就关窗。"""
        if self.flush():
            self.accept()

    def closeEvent(self, e) -> None:          # noqa: N802
        """关窗（不管存没存）都先让探活线程收工。"""
        self.launch.shutdown()
        super().closeEvent(e)

    # ---------- 小工具 ----------

    def _pick_file(self, target: QLineEdit) -> None:
        p, _ = QFileDialog.getOpenFileName(self, "选一个程序", target.text() or "")
        if p:
            target.setText(p)

    def _pick_dir(self, target: QLineEdit) -> None:
        p = QFileDialog.getExistingDirectory(self, "选目录", target.text() or "")
        if p:
            target.setText(p)
