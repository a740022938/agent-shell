"""MCP 服务器管理：加/删/改、探测工具、逐个配权限。

以前加一台 server 得手改 config.json（命令、参数、工具权限三层嵌套），
错一个引号就整块失效。这里把同一份数据摆成界面：
左边是清单，右边是详情，权限表点着改。
"""
from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDialog, QDialogButtonBox,
    QFileDialog, QFormLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
    QListWidget, QListWidgetItem, QMessageBox, QPlainTextEdit, QPushButton,
    QSpinBox, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from core import config, mcpcfg

ROLE = Qt.UserRole


class ProbeWorker(QThread):
    """连一次 server 问工具清单。连不上不算错，界面照用。"""
    done = Signal(str, list, str)            # 名字、工具、错误

    def __init__(self, name: str, spec: dict, parent=None):
        super().__init__(parent)
        self.name = name
        self.spec = spec

    def run(self) -> None:
        tools, err = mcpcfg.discover(self.name, self.spec, config.DATA_DIR / "logs")
        self.done.emit(self.name, tools, err)


class McpDialog(QDialog):
    def __init__(self, cfg: dict, parent=None):
        super().__init__(parent)
        self.setWindowTitle("MCP 服务器")
        self.setMinimumSize(820, 560)
        self.resize(920, 720)                 # 参数/命令一行放得下，工具表也够高
        self.cfg = cfg                        # 直接改调用方这份（上层会 save + 重连）
        self.servers = mcpcfg.servers_of(self.cfg)
        self.mcp_changed = False
        self._before = repr(sorted((n, mcpcfg.clean(s)) for n, s in self.servers.items()))
        self._cur = ""                        # 正在编辑哪台
        self._probe = None
        self._dirty_guard = False

        root = QVBoxLayout(self)
        tip = QLabel("改完点保存会写回 config.json；真改动了会自动重连，没改就不重连。")
        tip.setObjectName("muted")
        root.addWidget(tip)
        body = QHBoxLayout()
        root.addLayout(body, 1)

        # --- 左：清单
        left = QVBoxLayout()
        self.list = QListWidget()
        self.list.setMinimumWidth(200)
        self.list.currentItemChanged.connect(self._on_pick)
        left.addWidget(QLabel("服务器"))
        left.addWidget(self.list, 1)
        brow = QHBoxLayout()
        add = QPushButton("＋ 添加")
        add.clicked.connect(self._add)
        rm = QPushButton("－ 删除")
        rm.clicked.connect(self._del)
        brow.addWidget(add, 1)
        brow.addWidget(rm, 1)
        left.addLayout(brow)
        body.addLayout(left)

        # --- 右：详情
        right = QVBoxLayout()
        form = QFormLayout()
        self.name = QLineEdit()
        self.name.setPlaceholderText("如 browser（会变成工具名前缀 mcp__browser__*）")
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
        self.args.setPlaceholderText("一行一个参数，如\nD:\\agent-shell\\mcp\\browser_server.py\n--port\n9222")
        self.args.setFixedHeight(72)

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
        prow.addWidget(self.probe_btn)
        prow.addWidget(self.probe_hint, 1)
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
        right.addWidget(QLabel("工具权限（和默认档一样的不单独记）"))
        right.addWidget(self.table, 1)
        body.addLayout(right, 1)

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
            it = QListWidgetItem(f"{name}\n{mcpcfg.summary(spec)}")
            it.setData(ROLE, name)
            self.list.addItem(it)
            if name == select:
                self.list.setCurrentItem(it)
        self.list.blockSignals(False)

    def _sync_item(self, name: str) -> None:
        """改完一台，左边那行的小字（命令 / 权限）跟着变。"""
        for r in range(self.list.count()):
            it = self.list.item(r)
            if it.data(ROLE) == name:
                spec = self.servers.get(name) or {}
                it.setText(f"{name}\n{mcpcfg.summary(spec)}")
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

    def _on_probe(self, name: str, tools: list, err: str) -> None:
        self.probe_btn.setEnabled(True)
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

    def _save(self) -> None:
        self._stash()
        # 改名要单独处理：键变了，还得防重名
        new = self.name.text().strip()
        if self._cur and new and new != self._cur:
            if new in self.servers:
                self.name.setFocus()
                self.name.selectAll()
                return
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
                return
        self.cfg.setdefault("mcp", {})["servers"] = {
            n: mcpcfg.clean(s) for n, s in self.servers.items()}
        # 真改过才重连：只是打开看一眼、点保存，不该白拉一遍进程
        after = repr(sorted((n, s) for n, s in self.cfg["mcp"]["servers"].items()))
        self.mcp_changed = after != self._before
        self.accept()

    # ---------- 小工具 ----------

    def _pick_file(self, target: QLineEdit) -> None:
        p, _ = QFileDialog.getOpenFileName(self, "选一个程序", target.text() or "")
        if p:
            target.setText(p)

    def _pick_dir(self, target: QLineEdit) -> None:
        p = QFileDialog.getExistingDirectory(self, "选目录", target.text() or "")
        if p:
            target.setText(p)
