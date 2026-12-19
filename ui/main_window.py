"""主窗口：三栏布局（导航 / 工作区 / 面板区），只做组装与事件分发。

右侧四个面板可折叠、可增删——加功能面板时在这里 addWidget 一行，
其余逻辑不用动。
"""
import json
import sys
import threading
import time

from PySide6.QtCore import QBuffer, QIODevice, Qt, QTimer, Signal
from PySide6.QtGui import (QImage, QKeySequence, QPixmap, QShortcut,
                           QTextCursor)
from PySide6.QtWidgets import (
    QApplication, QComboBox, QDialog, QHBoxLayout, QLabel, QMainWindow,
    QMenu, QMessageBox, QPlainTextEdit, QPushButton, QScrollArea, QSplitter,
    QVBoxLayout, QWidget,
)

from core import (attach, config, context, discover, engine, events, flows,
                  jobs, journal, mcp, ocr, searxng, store, tools)
from core.agent import Agent
from core.logging import log
from core.session import Session
from ui import theme
from ui.dialogs.approval import build as build_approval
from ui.dialogs.settings import SettingsDialog
from ui.panels.info import InfoPanel
from ui.panels.jobs import JobsPanel
from ui.panels.plan import PlanPanel
from ui.sidebar import Sidebar
from ui.srv_worker import SrvWorker
from ui.widgets.chat_view import ChatView
from ui.widgets.panel import Panel
from ui.widgets.tool_panel import ToolPanel
from ui.worker import AgentWorker

ACCESS_ITEMS = [
    ("read", "只读"),
    ("standard", "标准"),
    ("full", "完全"),
]


class _Composer(QPlainTextEdit):
    """输入框：Enter 发送，Shift+Enter 换行。

    中文输入法打字时回车是上屏，不能当发送——所以得知道"现在在不在组字"。

    这里不能用 QGuiApplication.inputMethod().isVisible()：那个问的是**候选窗可见没**，
    不是**在不在组字**。实测某些输入法在非组字状态下也返回真，后果是回车永远
    被当成上屏、永远发不出去——用户看到的就是"回车没用"。

    正解是自己记状态：预编辑串（preedit）非空就是在组字。再加一个 120ms 的
    提交窗口——输入法选词上屏时会先发一个空 preedit，随后那个回车如果漏下来，
    靠这个窗口挡掉，别把刚选的词连人一起发出去。
    """

    submitted = Signal()
    image_pasted = Signal(QImage)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._composing = False
        self._ime_commit = 0.0

    def inputMethodEvent(self, event) -> None:
        had = bool(event.preeditString())
        self._composing = had
        if not had:
            self._ime_commit = time.monotonic()     # 刚刚上屏完
        super().inputMethodEvent(event)

    def insertFromMimeData(self, src) -> None:
        """粘贴：图就收进附件条，别让它变成一段二进制垃圾文字。

        先看有没有文字——从 Word/网页复制带格式的内容时，剪贴板常常
        图文都有，那种情况用户要的是字，不是那张花里胡哨的渲染图。
        """
        if src.hasImage() and not (src.hasText() and (src.text() or "").strip()):
            img = QImage(src.imageData())
            if not img.isNull():
                self.image_pasted.emit(img)
                return
        super().insertFromMimeData(src)

    def keyPressEvent(self, event) -> None:
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            if event.modifiers() & Qt.ShiftModifier:
                super().keyPressEvent(event)
                return
            if event.modifiers() & Qt.ControlModifier:
                self.submitted.emit()               # Ctrl+Enter 也发，照顾老习惯
                event.accept()
                return
            if self._composing or (time.monotonic() - self._ime_commit) < 0.12:
                super().keyPressEvent(event)        # 让输入法把候选字上屏
                return
            self.submitted.emit()
            event.accept()
            return
        super().keyPressEvent(event)


class MainWindow(QMainWindow):
    web_ready = Signal(bool, str)       # 本地搜索预热结果（ok, 说明）
    mcp_ready = Signal(int, list)       # MCP 工具数 + 错误列表
    served_ready = Signal(str, str)     # base_url + 服务端实跑模型的短说明
    job_done = Signal(str, str, str)    # 后台任务有结果：kind / 标题 / 正文

    def __init__(self):
        super().__init__()
        self.setWindowTitle("Agent Shell")
        self.resize(*self._window_size())

        self.cfg = config.load()
        self.load_errors = {}
        self._call_count = 0
        self._ctx = {}
        # 服务端实跑模型：_build_ui 里就会渲染模型名，所以这两样必须先生好
        self._served = {}               # base_url → "IQ2_XS · 32K · 纯文本"
        self._served_probing = False

        # 上次用的是哪个服务商/模型，一开机就把那档窗口套上（不然会退回全局值）
        _p = config.active(self.cfg)
        config.apply_model_ctx(self.cfg, _p["name"], _p["model"])

        self.apply_config(self.cfg, reload_tools=True)

        # 会话：先载入最近一次，没有就开一个新的
        self._metas = store.list_meta()
        session = Session()
        if self._metas:
            try:
                session = store.load(self._metas[0]["id"])
            except Exception as e:
                print(f"[会话载入失败] {e}")

        self.agent = Agent(self.cfg, lambda ev: None, session=session)
        self.worker = None
        self.mcp = None

        self.setAcceptDrops(True)       # 文件拖进来就当输入
        self._build_ui()
        QShortcut(QKeySequence("Ctrl+Return"), self, activated=self._send)
        QShortcut(QKeySequence("Ctrl+N"), self, activated=self._new_session)
        QShortcut(QKeySequence("Escape"), self, activated=self._stop)

        try:
            QApplication.instance().styleHints().colorSchemeChanged.connect(
                self._on_scheme_changed
            )
        except AttributeError:
            pass

        # 本地搜索：延后一点、丢到后台线程去探，别让界面等它
        self.web_ready.connect(self._on_web_ready)
        QTimer.singleShot(1200, self._warm_web)

        # 服务端实跑模型：配置里那个名字是"想跑的"，8686 上真跑什么要问它自己
        self.served_ready.connect(self._on_served)
        QTimer.singleShot(1500, self._probe_served)

        # MCP：拉 server 进程也要时间，同样丢后台，拉完再刷工具面板
        self.mcp_ready.connect(self._on_mcp_ready)
        QTimer.singleShot(400, self._warm_mcp)

        # 断点续跑：开机先看一眼上次有没有跑了一半的一轮。
        # 等一会儿再查——工具得先注册齐、本地服务也得有时间起来
        QTimer.singleShot(3000, self._pickup_run)

        # 后台任务：定时跑流程 / 盯窗口。跑在独立线程，有结果 emit 回来插一条提示
        self.job_done.connect(self._on_job_done)
        self.scheduler = jobs.Scheduler(
            lambda kind, title, text: self.job_done.emit(kind, title, text))
        self.scheduler.start()

        # 任务面板：只在任务表/流程目录真变了才重建，免得每 3 秒闪一下。
        # 模型在对话里建任务、后台跑完改状态，都会让指纹变，面板自己就跟上了
        self._task_stamp = self._task_stamp_now()
        self.task_list.reload()
        self._sync_task_badge()
        self.task_timer = QTimer(self)
        self.task_timer.timeout.connect(self._poll_tasks)
        self.task_timer.start(3000)

    # ---------- MCP 预热 ----------

    def _warm_mcp(self):
        cfg = self.cfg
        servers = (cfg.get("mcp") or {}).get("servers") or {}
        if not servers:
            return

        def work():
            errs, n = [], 0
            try:
                mgr = mcp.Manager()
                errs = mgr.load(cfg, config.DATA_DIR / "logs")
                self.mcp = mgr
                n = len([t for t in tools.REGISTRY.values()
                         if t.group.startswith("mcp:")])
            except Exception as e:                      # noqa: BLE001
                errs = [f"{type(e).__name__}: {e}"]
            self.mcp_ready.emit(n, errs)

        threading.Thread(target=work, daemon=True).start()

    def _on_mcp_ready(self, n: int, errs: list) -> None:
        self._refresh_status()
        if errs:
            self.composer_hint.setText(f"MCP：{len(errs)} 个 server 没连上（{errs[0]}）")
        elif n:
            self.composer_hint.setText(f"MCP：{n} 个外部工具已就位")

    # ---------- 本地搜索预热 ----------

    def _warm_web(self):
        cfg = self.cfg

        def work():
            try:
                r = searxng.ensure(cfg)
                self.web_ready.emit(bool(r.get("ok")), r.get("why") or "")
            except Exception as e:                          # noqa: BLE001
                self.web_ready.emit(False, f"{type(e).__name__}: {e}")

        threading.Thread(target=work, daemon=True).start()

    def _on_web_ready(self, ok: bool, why: str) -> None:
        if ok:
            self.composer_hint.setText("本地搜索已就绪")
        else:
            # 别弹窗打断，只在输入框下面说一句，用户要用搜索时自然看得见
            self.composer_hint.setText(f"本地搜索没起来：{why}")

    # ---------- 服务端实跑模型 ----------

    @staticmethod
    def _is_local(p: dict) -> bool:
        base = str(p.get("base_url") or "").lower()
        return any(h in base for h in ("127.0.0.1", "localhost", "::1", "0.0.0.0"))

    def _probe_served(self) -> None:
        """问一句服务端真跑的是哪个模型。

        必须走后台线程：本地 35B 正在算的时候 /models 也可能等上几百毫秒，
        在主线程里等就是界面白给。规则和 MCP 预热一样，子线程只发信号。
        """
        p = self._active()
        if not self._is_local(p) or getattr(self, "_served_probing", False):
            return
        base = str(p.get("base_url") or "")
        key = p.get("api_key") or ""
        self._served_probing = True

        def work():
            try:
                info = discover.served_model(base, key)
            except Exception:                          # noqa: BLE001
                info = {}
            self.served_ready.emit(base, discover.served_summary(info))

        threading.Thread(target=work, daemon=True).start()

    def _on_served(self, base: str, text: str) -> None:
        self._served_probing = False
        served = getattr(self, "_served", None) or {}
        old = served.get(base)
        served[base] = text
        self._served = served
        if old == text:
            return
        self._refresh_status()
        # 对不上时提一句就够——模型名那一行不掺探测结果，跟设置走
        p = self._active()
        name = f"{p['label']} / {config.short_model(p['model'])}"
        if text and str(p.get("base_url") or "") == base \
                and not discover.same_quant(name, text.split(" · ")[0]):
            self.composer_hint.setText(f"服务端实跑 {text}（和设置里的档不一致）")

    def _served_text(self) -> str:
        """服务端自述：量化档 / 窗口 / 有没有视觉。云端没有这一套，不探。"""
        p = self._active()
        if not self._is_local(p):
            return "云端 API（不探测）"
        served = (getattr(self, "_served", None) or {}).get(
            str(p.get("base_url") or ""))
        return served or "—"

    def _model_text(self) -> str:
        """界面上那行模型名：就是设置里写的那个，只多标一下跑在哪。

        用户拍板：以后换什么模型都可能，界面别自己改口径——名字跟着设置走。
        「本地 / 云端」按 base_url 自动认，不靠人填；label 里已经写着的就不重复标。
        服务端真跑什么，单独放「运行信息 → 服务端」那一行，不往名字里掺。
        """
        p = self._active()
        name = f"{p['label']} / {config.short_model(p['model'])}"
        where = "本地" if self._is_local(p) else "云端"
        return name if where in str(p.get("label") or "") else f"[{where}] {name}"

    # ---------- 配置 ----------

    def _window_size(self):
        size = (config.load().get("ui") or {}).get("window") or [1240, 780]
        return int(size[0]), int(size[1])

    def apply_config(self, cfg: dict, reload_tools: bool = False) -> None:
        self.cfg = cfg
        app = QApplication.instance()
        if app:
            theme.apply(app)
        tools.configure(cfg)
        if reload_tools:
            self.load_errors = tools.load_all()
            for errs in self.load_errors.values():
                for e in errs:
                    print(f"[工具加载失败] {e}")
        self._sync_bar()

    def _sync_bar(self) -> None:
        """配置变了（比如换了服务商）就把控制条状态对齐，别让界面骗人。"""
        if not hasattr(self, "think_chip"):
            return
        # 软关思考（no_think）：这家每一步都在 system 里挂 /no_think，思考按钮说了不算。
        # 不置灰的话，用户点开、按钮亮着、模型照样不推理——界面就成了假账。
        hard_off = config.no_think(self.cfg)
        supported = bool(self._active().get("thinking")) and not hard_off
        on = bool((self.cfg.get("ui") or {}).get("thinking")) and not hard_off

        self.think_chip.blockSignals(True)
        self.think_chip.setChecked(on)
        self.think_chip.blockSignals(False)
        self.think_chip.setEnabled(supported)
        if hard_off:
            self.think_chip.setToolTip(
                "这家服务商配了 no_think：system 末尾挂 /no_think，思考已被关掉。\n"
                "Qwen3 默认先写一大段推理再动手，Agent 每步都在等；实测关掉快四倍、"
                "工具调用还更干净。\n想恢复：设置里去掉这家的 no_think")
        elif supported:
            self.think_chip.setToolTip(
                "打开后模型先推理再回答，慢一些但更稳；推理过程显示在回复上方")
        else:
            self.think_chip.setToolTip(
                f"{self._active()['label']} 不支持 thinking 参数，换到支持的服务商才有用")

        # 「本地服务」只对本地服务商有意义——云端没有"档位"这回事
        if hasattr(self, "srv_chip"):
            is_local = (self.cfg.get("provider") == "local")
            self.srv_chip.setVisible(is_local)
            if is_local and not getattr(self, "_srv_busy", False):
                pf = engine.flat_profiles(self.cfg)
                self.srv_chip.setToolTip(
                    "换本地模型的档位：先停掉现在的服务，再起新的，等它真加载完才算成功\n"
                    f"现有档位：{'、'.join(pf) or '（没配，去设置里加）'}")

        self.access_box.blockSignals(True)
        self.access_box.setCurrentIndex(
            max(0, self.access_box.findData(self.cfg.get("access") or "standard")))
        self.access_box.blockSignals(False)

        act = self._active()
        self.model_box.blockSignals(True)
        self.model_box.clear()
        for m in act["models"]:
            self.model_box.addItem(config.short_model(m), m)
        self.model_box.blockSignals(False)
        many = self.model_box.count() > 1
        self.model_box.setEnabled(many)
        self.model_box.setToolTip(
            f"{act['label']} 下的模型，切换立刻生效\n{act['model']}" if many
            else f"{act['label']} 只配了 {act['model'] or '（空）'}；"
                 "去设置里「模型名」可以直接敲新的")

        # 不支持工具的模型，输入框就先说实话，别让用户白等
        caps = config.model_caps(self.cfg)
        if hasattr(self, "input"):
            self.input.setPlaceholderText(
                "这个模型不支持工具调用，只能纯对话 · Enter 发送" if not caps.get("tools")
                else "描述任务，Enter 发送 · Shift+Enter 换行 · 拖文件进来也行")

    def _on_scheme_changed(self, *args) -> None:
        app = QApplication.instance()
        if not app:
            return
        theme.apply(app)
        self.chat.restyle()
        self.flow.restyle()
        self._update_info()

    # ---------- 布局 ----------

    def _build_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        outer = QHBoxLayout(central)
        outer.setContentsMargins(12, 12, 12, 12)

        split = QSplitter(Qt.Horizontal)
        split.setHandleWidth(6)
        split.setChildrenCollapsible(False)
        outer.addWidget(split)

        split.addWidget(self._build_sidebar())
        split.addWidget(self._build_center())
        split.addWidget(self._build_panels())

        split.setSizes([190, 660, 360])
        split.setStretchFactor(0, 0)
        split.setStretchFactor(1, 1)
        split.setStretchFactor(2, 0)

        self.status = QLabel("")
        self.status.setObjectName("statusText")
        self.statusBar().addWidget(self.status)

        self.chat.render_history(self.agent.session.messages)
        self._refresh_sidebar()
        self._refresh_status()

    def _build_sidebar(self) -> QWidget:
        self.sidebar = Sidebar()
        self.sidebar.new_session.connect(self._new_session)
        self.sidebar.settings.connect(self._settings)
        self.sidebar.mcp_manage.connect(self._mcp_manage)
        self.sidebar.session_selected.connect(self._switch_session)
        self.sidebar.session_delete.connect(self._delete_session)
        return self.sidebar

    def _build_center(self) -> QWidget:
        center = QWidget()
        cv = QVBoxLayout(center)
        cv.setContentsMargins(0, 0, 0, 0)
        cv.setSpacing(8)

        self.chat = ChatView()
        self.chat.retry_requested.connect(self._retry)
        self.chat.edit_requested.connect(self._edit)
        self.chat.files_dropped.connect(self._on_files_dropped)
        self.chat.answer_ready.connect(self._on_answer)
        cv.addWidget(self.chat, 1)

        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        self.input = _Composer()
        self.input.setPlaceholderText(
            "描述任务，Enter 发送 · Shift+Enter 换行 · 拖图或直接粘贴截图")
        self.input.setFixedHeight(76)
        self.input.textChanged.connect(self._fit_input)
        self.input.submitted.connect(self._send)
        self.input.image_pasted.connect(self._on_image_pasted)
        row.addWidget(self.input, 1)

        # 待发附件条：粘了图就在这排小预览，发出去之前随时能删
        self._atts = []
        self.att_bar = QWidget()
        self.att_bar.setObjectName("attBar")
        self._att_row = QHBoxLayout(self.att_bar)
        self._att_row.setContentsMargins(0, 0, 0, 0)
        self._att_row.setSpacing(6)
        self.att_bar.hide()

        col = QVBoxLayout()
        col.setContentsMargins(0, 0, 0, 0)
        self.send_btn = QPushButton("发送")
        self.send_btn.clicked.connect(self._send)
        self.stop_btn = QPushButton("停止")
        self.stop_btn.setObjectName("ghost")
        self.stop_btn.setEnabled(False)
        self.stop_btn.clicked.connect(self._stop)
        col.addWidget(self.send_btn)
        col.addWidget(self.stop_btn)
        row.addLayout(col)
        cv.addWidget(self.att_bar)
        cv.addLayout(row)
        cv.addWidget(self._build_bar())
        return center

    def _build_bar(self) -> QWidget:
        """输入框下面那一行：思考模式开关 + 访问权限。都是即时生效、会存盘。"""
        bar = QWidget()
        bar.setObjectName("composerBar")
        h = QHBoxLayout(bar)
        h.setContentsMargins(2, 0, 2, 0)
        h.setSpacing(8)

        self.think_chip = QPushButton("💭 思考模式")
        self.think_chip.setObjectName("chip")
        self.think_chip.setCheckable(True)
        self.think_chip.setCursor(Qt.PointingHandCursor)
        self.think_chip.setToolTip("打开后模型先推理再回答，慢一些但更稳；"
                                   "推理过程会显示在回复上方，可折叠")
        self.think_chip.blockSignals(True)
        self.think_chip.setChecked(bool((self.cfg.get("ui") or {}).get("thinking")))
        self.think_chip.blockSignals(False)
        self.think_chip.toggled.connect(self._on_think_toggle)
        h.addWidget(self.think_chip)

        self.access_box = QComboBox()
        self.access_box.setObjectName("accessBox")
        for key, label in ACCESS_ITEMS:
            self.access_box.addItem(label, key)
        cur = self.cfg.get("access") or "standard"
        idx = max(0, self.access_box.findData(cur))
        self.access_box.setCurrentIndex(idx)
        self.access_box.setToolTip(
            "只读：只能看，不能改文件\n"
            "标准：能改文件（改前自动备份），跑命令要你确认\n"
            "完全：全部放行，跑命令也不再问你")
        self.access_box.currentIndexChanged.connect(self._on_access_changed)
        h.addWidget(self.access_box)

        # 模型下拉：不用开设置就能换，接多个模型后这里才最常用
        self.model_box = QComboBox()
        self.model_box.setObjectName("modelBox")
        self.model_box.setMinimumWidth(130)
        self.model_box.setToolTip("当前服务商下配过的模型，切换立刻生效")
        self.model_box.currentIndexChanged.connect(self._on_model_changed)
        h.addWidget(self.model_box)

        # 本地服务：换档 = 停旧起新，几秒到一两分钟，所以做成按钮 + 菜单，
        # 切换时按钮变「加载中」，进度写到右边提示条上（后台线程跑，界面不冻）
        self.srv_chip = QPushButton("⚡ 本地服务")
        self.srv_chip.setObjectName("chip")
        self.srv_chip.setCursor(Qt.PointingHandCursor)
        self.srv_chip.clicked.connect(self._srv_menu)
        self._srv_busy = False
        h.addWidget(self.srv_chip)

        h.addStretch(1)
        self.composer_hint = QLabel("Enter 发送 · Shift+Enter 换行")
        self.composer_hint.setObjectName("composerHint")
        h.addWidget(self.composer_hint)
        self._sync_bar()        # 启动时 apply_config 跑在 bar 建出来之前，这里补一次
        return bar

    # ---------- 控制条 ----------

    # ---------- 本地服务：换档 ----------
    # 换档是「停旧的 → 起新的 → 等真就绪」，8B 十几秒、35B 一两分钟。
    # 所以走后台线程（ui/srv_worker.py），进度写到右边提示条，界面不冻。

    def _srv_menu(self) -> None:
        """点「⚡ 本地服务」：看现在哪一档、换档、重启、停。

        这里只谈"往哪个端点发请求"和"要不要动本机进程"——
        列的是 providers 里归本机管的档位，不是"llama 的档位"。
        """
        pf = engine.flat_profiles(self.cfg)
        st = engine.status(self.cfg, deep=False)
        cur = st.get("profile") or ""

        m = QMenu(self)
        head = m.addAction(f"现在：{cur or '没匹配到档位'}"
                           + (f" · 端口 {st['port']}" if st.get("procs") else ""))
        head.setEnabled(False)
        m.addSeparator()
        for name, p in pf.items():
            act = m.addAction(("✓ " if name == cur else "     ") + name
                              + (f"  ·  {p.get('note')}" if p.get("note") else ""))
            act.triggered.connect(lambda _=False, n=name: self._pick_profile(n))
        if not pf:
            a = m.addAction("（还没配档位）")
            a.setEnabled(False)
        m.addSeparator()
        again = m.addAction("重启当前档位")
        again.setEnabled(bool(cur))
        again.triggered.connect(lambda: self._srv_switch(cur))
        stp = m.addAction("停止服务")
        stp.setEnabled(bool(st.get("procs")))
        stp.triggered.connect(lambda: self._srv_switch("", "stop"))
        m.exec(self.srv_chip.mapToGlobal(self.srv_chip.rect().bottomLeft()))

    def _pick_profile(self, name: str) -> None:
        """选了一个本机档位：先把代价说清，再动手。

        这一步不是为了多一次点击，是为了让「换模型」和「重启引擎」分开。
        原来点一下就直接停旧起新，用户看到的是"我只是换个模型，怎么电脑
        开始跑东西了"——动作是隐形的，账就糊涂了。现在点下去之前就知道
        要等多久，也可以选择先不切。
        """
        cur = engine.status(self.cfg, deep=False).get("profile") or ""
        if name == cur:
            self.composer_hint.setText(f"{name} 已经在跑了")
            return
        ok = QMessageBox.question(
            self, "换档位",
            f"切到「{name}」要停掉当前引擎再起新的。\n"
            f"8B 约十几秒，35B 约一两分钟，这期间发消息会失败。\n\n现在就切吗？",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes)
        if ok == QMessageBox.Yes:
            self._srv_switch(name)
        else:
            self.composer_hint.setText("没切，还是原来那一档")

    def _srv_switch(self, name: str, action: str = "switch") -> None:
        if getattr(self, "_srv_busy", False):
            self.composer_hint.setText("服务正在切换，等这一轮完")
            return
        self._srv_busy = True
        self._srv_old_text = self.srv_chip.text()
        self.srv_chip.setEnabled(False)
        self.srv_chip.setText("⚡ 加载中…")
        if action == "stop":
            self.composer_hint.setText("正在停本地服务…")
        else:
            self.composer_hint.setText(f"正在切到 {name}…（35B 要一两分钟，别急着发消息）")

        w = SrvWorker(self.cfg, name, action, self)
        w.note.connect(self.composer_hint.setText)
        w.done.connect(self._on_srv_done)
        w.finished.connect(w.deleteLater)
        self._srv_worker = w            # 留住引用，别让线程被回收
        w.start()

    def _on_srv_done(self, r: dict) -> None:
        self._srv_busy = False
        self.srv_chip.setEnabled(True)
        self.srv_chip.setText(getattr(self, "_srv_old_text", "⚡ 本地服务"))
        if r.get("ok"):
            self.agent.cfg = self.cfg       # 换档改的是同一个 dict，这里只是明说
            self._sync_bar()                # 模型名、窗口、思考开关一起对齐
            self._served.clear()            # 换档了，上一份"实跑"作废，重新问一次
            QTimer.singleShot(300, self._probe_served)
            self.composer_hint.setText(r.get("detail") or "好了")
        else:
            self.composer_hint.setText("本地服务：失败")
            QMessageBox.warning(self, "本地服务",
                                (r.get("detail") or "原因不明")[:1500])

    def _on_think_toggle(self, on: bool) -> None:
        self.cfg.setdefault("ui", {})["thinking"] = bool(on)
        config.save(self.cfg)
        self.agent.cfg = self.cfg
        if on and not self._active().get("thinking"):
            self.composer_hint.setText(
                f"{self._active()['label']} 不认思考参数，这个开关对它无效")
        else:
            self.composer_hint.setText(
                "思考模式已开 · 回复上方会显示推理过程" if on
                else "Enter 发送 · Shift+Enter 换行")

    def _on_model_changed(self, idx: int) -> None:
        if idx < 0:
            return
        # 下拉里显示的是短名，真名在 itemData 里（llama.cpp 的 id 是整条 gguf 路径）
        model = self.model_box.itemData(idx) or self.model_box.itemText(idx)
        act = self._active()
        if not model or model == act["model"]:
            return
        self.cfg.setdefault("providers", {}).setdefault(act["name"], {})["model"] = model
        applied = self._after_switch()
        config.save(self.cfg)
        ctx_k = int((self.cfg.get("context") or {}).get("max_tokens", 0)) // 1000
        shown = config.short_model(model)
        if not config.model_caps(self.cfg).get("tools"):
            self.composer_hint.setText(
                f"模型已切到 {shown} · 它不能调工具，只能纯对话")
        elif applied:
            self.composer_hint.setText(f"模型已切到 {shown} · 窗口 {ctx_k}K")
        else:
            self.composer_hint.setText(
                f"模型已切到 {shown}（这档没记过窗口，仍按 {ctx_k}K 算）")
        self._sync_bar()
        self._refresh_status()

    def _after_switch(self) -> bool:
        """换了服务商或模型：套用那档窗口，并把估算比例换成它自己那一份。

        返回有没有套到专门的窗口（没记过就沿用全局值）。
        """
        p = self._active()
        applied = config.apply_model_ctx(self.cfg, p["name"], p["model"])
        self.agent._pname = self.agent._ratio_key()
        self.agent._pname_raw = p["name"]
        self.agent.session.ctx_ratio = context.load_ratio(self.agent._pname, p["name"])
        self.agent.cfg = self.cfg
        self.agent.client.cfg = self.cfg
        # 工具开关是按服务商分档存的，换了模型就得重新认一遍这档的清单。
        # 不重配的话，界面上说的和模型真能拿到的手里是两套账。
        tools.configure(self.cfg)
        return applied

    def _on_access_changed(self, idx: int) -> None:
        key = self.access_box.itemData(idx) or "standard"
        self.cfg["access"] = key
        config.save(self.cfg)
        tools.configure(self.cfg)       # 立刻生效，不用重启
        self.agent.cfg = self.cfg
        self.composer_hint.setText(f"权限已切到「{self.access_box.currentText()}」")
        self._refresh_status()

    def _build_panels(self) -> QWidget:
        right = QWidget()
        rv = QVBoxLayout(right)
        rv.setContentsMargins(0, 0, 0, 0)
        rv.setSpacing(8)

        # ① 计划：模型调 update_plan 就更新这儿；步骤多了能滚，且不抢别家的地方
        self.plan = PlanPanel()
        self.plan_view = QScrollArea()
        self.plan_view.setWidgetResizable(True)
        self.plan_view.setFrameShape(QScrollArea.NoFrame)
        self.plan_view.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.plan_view.setWidget(self.plan)
        self.plan_panel = Panel("计划", self.plan_view, expanded=False, max_h=190)

        # ② 任务：后台定时 / 盯屏 / 流程。和模型看到的是同一份文件，
        #    它建的任务这儿会自己冒出来，这儿删的它也看得见
        self.task_list = JobsPanel()
        self.task_list.changed.connect(self._on_tasks_changed)
        self.task_list.ask_model.connect(self.ask_about_job)
        self.task_view = QScrollArea()
        self.task_view.setWidgetResizable(True)
        self.task_view.setFrameShape(QScrollArea.NoFrame)
        self.task_view.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.task_view.setWidget(self.task_list)
        self.task_panel = Panel("任务", self.task_view, expanded=False, max_h=320)

        # ③ 工具流水
        self.flow = ToolPanel()
        self.flow_panel = Panel("工具流水", self.flow, expanded=True)

        # ④ 运行信息
        self.info = InfoPanel()
        self.info_panel = Panel("运行信息", self.info, expanded=True)

        # 面板顺序即视觉顺序；stretch 决定高度分配（折叠时自动让位）
        # 工具清单已挪进「设置 → 工具」：它是低频操作，不值得常驻这一个竖列，
        # 撤掉之后这块高度全还给计划/任务/流水/运行信息
        rv.addWidget(self.plan_panel, 3)
        rv.addWidget(self.task_panel, 5)
        rv.addWidget(self.flow_panel, 3)
        rv.addWidget(self.info_panel, 3)
        return right

    # ---------- 状态 / 信息 ----------

    def _active(self) -> dict:
        return config.active(self.cfg)

    def _refresh_status(self) -> None:
        caps = config.model_caps(self.cfg)
        usable = len(tools.schemas()) if caps.get("tools") else 0
        bad = sum(len(v) for v in (self.load_errors or {}).values())
        extra = f" · {bad} 个工具加载失败" if bad else ""
        acc = self.access_box.currentText() if hasattr(self, "access_box") else ""
        acc = f" · {acc}权限" if acc else ""
        no_tools = "" if caps.get("tools") else " · 该模型不能调工具"
        self.status.setText(
            f"{self._model_text()} · {tools.WORK_DIR}{acc} · "
            f"可用工具 {usable}{no_tools}{extra}"
        )
        self._update_info()

    def _update_info(self) -> None:
        if not hasattr(self, "info"):
            return
        p = self._active()
        caps = config.model_caps(self.cfg)
        u = self.agent.session.usage or {}
        total = int(u.get("total") or 0)
        token = ("—" if not total else
                 f"{total:,}（入 {int(u.get('prompt') or 0):,} / "
                 f"出 {int(u.get('completion') or 0):,}）")
        if caps.get("tools"):
            tool_txt = f"{len(tools.schemas())} 可用 / {len(tools.REGISTRY)} 注册"
        else:
            tool_txt = "不可用（该模型不支持工具调用）"
        self.info.update_info({
            "模型": self._model_text(),
            "服务端": self._served_text(),
            "工作目录": str(tools.WORK_DIR),
            "认字": ocr.status(),
            "消息": f"{len(self.agent.session.messages)} 条",
            "Token": token,
            "上下文": self._ctx_text(),
            "工具": tool_txt,
            "任务": self._jobs_text(),
            "配色": "深色" if theme.scheme() == "dark" else "浅色",
        })

    def _jobs_text(self) -> str:
        """运行信息里那行「任务」：几个开着、共几个。"""
        try:
            items = jobs.load()
        except Exception:                        # noqa: BLE001  面板不该为它报错
            return "—"
        if not items:
            return "无"
        on = [j for j in items if j.get("enabled")]
        return f"{len(on)} 个开着 / 共 {len(items)}"

    def _on_job_done(self, kind: str, title: str, text: str) -> None:
        """后台任务有结果——插一条提示进对话（不进上下文，不烧 token）。"""
        head = {"flow": "⏰", "watch": "👀", "run": "✅", "fail": "⚠️"}.get(kind, "·")
        # 日志第一行是 `$ 命令` 的回显，命令在发起的那个气泡里已经有了，
        # 通知里再占一行只会把真正的输出挤掉。
        lines = [ln for ln in (text or "").strip().splitlines()
                 if ln.strip() and not ln.lstrip().startswith("$ ")]
        if kind == "run":
            # 命令输出是「开头是过程、结尾是结论」：编译结果、安装成功与否、脚本最后一行
            # 都压在最后几行，取开头等于把最有用的信息扔掉。
            keep = lines[-4:]
        elif kind == "fail":
            keep = [ln for ln in lines if "✗" in ln][:3] or lines[-3:]
        else:
            keep = lines[:2] + ([lines[-1]] if len(lines) > 2 else [])
        body = "\n".join(keep[:5]) or "（没有输出）"
        # 跑成了就用正常字色（左边一道竖线标出来），红色只留给真出事
        self.chat.append_notice(f"{head} {title}\n{body}", ok=(kind != "fail"))
        self._poll_tasks()
        self._update_info()

    # ---------- 任务面板 ----------

    def _task_stamp_now(self):
        """任务表 + 流程目录的指纹：文件不动就不重建控件。"""
        try:
            a = jobs.FILE.stat().st_mtime_ns if jobs.FILE.is_file() else 0
        except OSError:
            a = 0
        try:
            meta = [p.stat().st_mtime_ns for p in flows.DIR.glob("*.json")]
        except OSError:
            meta = []
        return (a, sum(meta), len(meta))

    def _poll_tasks(self) -> None:
        sig = self._task_stamp_now()
        if sig == self._task_stamp:
            return
        self._task_stamp = sig
        self.task_list.reload()
        self._sync_task_badge()
        self._update_info()

    def _on_tasks_changed(self) -> None:
        """面板上点了开关/删/跑一次——它自己已经刷过，我这边同步账目。"""
        self._task_stamp = self._task_stamp_now()
        self._sync_task_badge()
        self._update_info()

    def _sync_task_badge(self) -> None:
        try:
            items = jobs.load()
        except Exception:                          # noqa: BLE001
            items = []
        on = len([j for j in items if j.get("enabled")])
        self.task_panel.set_badge(f"{on} 开" if items else "")

    def _ctx_text(self) -> str:
        """上次请求实际带了多大的上下文，以及裁了几条。"""
        c = self._ctx or {}
        tokens, budget = c.get("tokens") or 0, c.get("budget") or 0
        if not tokens or not budget:
            return "—"
        pct = 100 * tokens / budget
        txt = f"{tokens / 1000:.1f}K / {budget / 1000:.0f}K（{pct:.0f}%）"
        if c.get("dropped"):
            txt += f"\n省略最早 {c['dropped']}/{c.get('total', 0)} 条"
        return txt

    # ---------- 动作 ----------

    def _settings(self):
        dlg = SettingsDialog(self.cfg, self,
                             on_tool_toggle=self._on_tool_toggle,
                             on_tool_bulk=self._on_tools_bulk)
        if dlg.exec() == QDialog.Accepted:
            self.cfg.update(dlg.values())
            config.save(self.cfg)
            self.apply_config(self.cfg)
            self.agent.cfg = self.cfg
            self.agent.client.cfg = self.cfg
            self._after_switch()            # 套窗口 + 估算比例按新模型重取
            self._refresh_status()
            if getattr(dlg, "mcp_changed", False):   # server 清单动过才重连，省得白拉进程
                self._reload_mcp()

    def _mcp_manage(self):
        """MCP 服务器管理：改完写盘 + 重连（没真改就不重连，省得白拉进程）。"""
        from ui.dialogs.mcp_manage import McpDialog
        dlg = McpDialog(self.cfg, self)
        if dlg.exec() != QDialog.Accepted:
            return
        config.save(self.cfg)
        self.apply_config(self.cfg)
        self.agent.cfg = self.cfg
        if getattr(dlg, "mcp_changed", False):
            self._reload_mcp()

    def _reload_mcp(self):
        old = getattr(self, "mcp", None)
        self.mcp = None
        if old:
            try:
                old.close()
            except Exception:               # noqa: BLE001
                pass
        # 先把上一轮的 MCP 工具摘掉，删掉的 server 不能留影子
        for name in [n for n, t in list(tools.REGISTRY.items())
                     if t.group.startswith("mcp:")]:
            tools.REGISTRY.pop(name, None)
        self._refresh_status()
        self._warm_mcp()

    def _on_tool_toggle(self, name: str, enabled: bool) -> None:
        disabled = set(config.tool_switch(self.cfg))
        if enabled:
            disabled.discard(name)
        else:
            disabled.add(name)
        config.set_tool_switch(self.cfg, disabled)
        config.save(self.cfg)
        tools.configure(self.cfg)
        self._refresh_status()

    def _on_tools_bulk(self, disabled) -> None:
        """全开 / 全关：一次写盘。

        走单个 _on_tool_toggle 会写四十多次 config.json——机械盘上能卡半秒，
        而且每写一次都要重新 configure 一遍。
        """
        config.set_tool_switch(self.cfg, set(disabled))
        config.save(self.cfg)
        tools.configure(self.cfg)
        self._refresh_status()

    # ---------- 会话 ----------

    def _busy(self) -> bool:
        return bool(self.worker and self.worker.isRunning())

    def _reset_view(self) -> None:
        self.chat.reset()
        self.flow.reset()
        self.plan.clear()
        self.plan_panel.set_badge("")
        self.flow_panel.set_badge("")
        self._ctx = {}
        self._call_count = 0

    def _save_session(self) -> None:
        s = self.agent.session
        if s.is_empty and not s.title:
            return
        try:
            store.save(s)
            self._touch_meta()
        except Exception as e:
            print(f"[会话保存失败] {e}")

    def _touch_meta(self) -> None:
        s = self.agent.session
        meta = next((m for m in self._metas if m["id"] == s.id), None)
        if meta is None:
            meta = {"id": s.id}
            self._metas.append(meta)
        meta["title"] = s.title or s.make_title()
        meta["updated"] = s.updated
        meta["count"] = len(s.messages)
        self._metas.sort(key=lambda m: m["updated"], reverse=True)

    def _refresh_sidebar(self) -> None:
        s = self.agent.session
        metas = list(self._metas)
        if s.is_empty and not any(m["id"] == s.id for m in metas):
            metas.insert(0, {"id": s.id, "title": "新会话",
                             "updated": s.updated, "count": 0})
        self.sidebar.set_sessions(metas, s.id)

    def _new_session(self):
        if self._busy():
            return
        self._save_session()
        self.agent.use_session(Session())
        self._reset_view()
        self._refresh_sidebar()
        self._refresh_status()

    def _switch_session(self, sid: str) -> None:
        if self._busy() or not sid or sid == self.agent.session.id:
            return
        self._save_session()
        try:
            s = store.load(sid)
        except Exception as e:
            self.chat.append_error(f"会话载入失败：{e}")
            return
        self.agent.use_session(s)
        self.chat.render_history(s.messages)
        self.flow.reset()
        self.plan.clear()
        self.plan_panel.set_badge("")
        self.flow_panel.set_badge("")
        self._ctx = {}
        self._call_count = 0
        self._refresh_sidebar()
        self._refresh_status()

    def _delete_session(self, sid: str) -> None:
        if self._busy() or not sid:
            return
        meta = next((m for m in self._metas if m["id"] == sid), None)
        title = meta["title"] if meta else sid
        ok = QMessageBox.question(
            self, "删除会话",
            f"删除「{title}」？\n记录文件会一起删掉，不能撤回。",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
        )
        if ok != QMessageBox.Yes:
            return

        store.delete(sid)
        self._metas = [m for m in self._metas if m["id"] != sid]
        if sid == self.agent.session.id:
            self.agent.use_session(Session())   # 先换内存，免得又被存回去
            self._reset_view()
        self._refresh_sidebar()
        self._refresh_status()

    def closeEvent(self, event) -> None:
        if getattr(self, "scheduler", None):
            self.scheduler.stop()
        if self._busy():
            self.agent.stop()
            self.worker.wait(3000)
        if getattr(self, "mcp", None):
            try:
                self.mcp.close()
            except Exception:                 # noqa: BLE001  关窗口别为了它报错
                pass
        self._save_session()
        super().closeEvent(event)

    def ask_about_job(self, text: str) -> None:
        """失败提示上点了「让它查这个错」——把整理好的那段话直接发给它。

        为什么不是自动发：自动发等于「跑挂一次就烧一次 token、还替你决定要它插手」。
        由人点一下才发生，这才是「监控」和「自己动手」的分界线。
        """
        body = str(text or "").strip()
        if not body:
            return
        if self._busy():
            self.chat.append_notice("正在忙，等这一轮说完再点。", ok=False)
            return
        self._send_text(body)

    def _send(self):
        if self._busy():
            return
        text = self.input.toPlainText().strip()
        if not text and not self._atts:      # 光贴一张图不发字也算数
            return

        self._probe_served()                 # 开工前对一次账：8686 上现在是谁

        self.input.clear()
        atts = list(self._atts)
        self._atts = []
        self._render_atts()
        self._send_text(text, atts)

    def _send_text(self, text: str, images: list = None) -> None:
        self.chat.append_user(text, images)
        self.flow.reset()
        self.flow_panel.set_badge("")
        self._call_count = 0

        self.agent.add_user(text, images)
        self._save_session()        # 先落盘，模型那边挂了提问也不丢
        self._spawn_worker()

    def _spawn_worker(self) -> None:
        """起一个执行线程跑 agent.run()。发新消息和断点续跑共用这一段。"""
        self.worker = AgentWorker(self.agent, self)
        self.agent.emit = self.worker.event.emit
        self.worker.event.connect(self._on_event)
        self.worker.finished.connect(self._on_finished)
        self.worker.start()

        self.send_btn.setEnabled(False)
        self.stop_btn.setEnabled(True)

    def _pickup_run(self) -> None:
        """开机时看看有没有没跑完的一轮，有就接着跑。

        这是"能放手"的那一半：夜里跑长任务，程序被关掉/崩了/机器睡了，
        第二天打开它自己接着干，而不是让你重发一遍——重发一遍对
        run_shell 这类有副作用的工具是有风险的（删两次、发两遍）。
        """
        if self._busy():
            return
        if not (self.cfg.get("resume_auto", True)):
            return
        rec = journal.load(self.agent.session.id)
        if not journal.usable(rec, self.agent.session):
            journal.clear(self.agent.session.id)     # 对不上就扔掉，别拿旧账套新问题
            return

        log(f"开机接上断点：{journal.summary(rec)}")
        # 提示由 agent 那边发（NOTE 事件），它还会同时记进会话；
        # 这里不再自己加一条，免得屏幕上出现两行一模一样的话
        self.flow.reset()
        self.flow_panel.set_badge("")
        self._call_count = 0
        self._spawn_worker()

    def _cut_from_user(self, text: str):
        """把这个用户回合（含之后的回复）从会话里砍掉，返回 (位置, 那轮的图)。"""
        msgs = self.agent.session.messages
        for i in range(len(msgs) - 1, -1, -1):
            if (msgs[i].get("role") == "user"
                    and (msgs[i].get("content") or "").strip() == text):
                imgs = list(msgs[i].get("images") or [])
                del msgs[i:]
                return i, imgs
        return -1, []

    def _retry(self, text: str) -> None:
        if self._busy() or not text:
            return
        i, imgs = self._cut_from_user(text)
        if i < 0:
            return
        self.chat.render_history(self.agent.session.messages)
        self._refresh_sidebar()
        self._send_text(text, imgs)       # 重走一遍，等于是"再问一次"
        self._render_atts()

    def _edit(self, text: str) -> None:
        if self._busy() or not text:
            return
        i, imgs = self._cut_from_user(text)
        if i < 0:
            return
        self.chat.render_history(self.agent.session.messages)
        self._save_session()
        self._refresh_sidebar()
        self._refresh_status()
        self.input.setPlainText(text)
        self.input.moveCursor(QTextCursor.End)
        self.input.setFocus()

    def _fit_input(self) -> None:
        """输入框随内容长高，最多 200px 再出滚动条。

        注意 QPlainTextEdit 的 document().size() 给的是行数不是像素，
        所以按 blockCount × 行距算。
        """
        fm = self.input.fontMetrics()
        rows = self.input.document().blockCount()
        h = rows * fm.lineSpacing() + 22
        self.input.setFixedHeight(max(76, min(200, h)))

    # ---------- 图片附件 ----------

    def _on_image_pasted(self, img: QImage) -> None:
        buf = QBuffer()
        buf.open(QIODevice.WriteOnly)
        if not img.save(buf, "PNG"):
            return
        self._add_att(attach.save_bytes(bytes(buf.data()), ".png"))

    def _add_att(self, att_id: str) -> None:
        if att_id and att_id not in self._atts:
            self._atts.append(att_id)
            self._render_atts()

    def _del_att(self, att_id: str) -> None:
        if att_id in self._atts:
            self._atts.remove(att_id)
            self._render_atts()

    def _render_atts(self) -> None:
        while self._att_row.count():
            it = self._att_row.takeAt(0)
            w = it.widget()
            if w is not None:
                w.deleteLater()
        for att_id in self._atts:
            self._att_row.addWidget(self._att_chip(att_id))
        if self._atts:
            self._att_row.addStretch(1)      # 预览靠左堆，右边留白
        self.att_bar.setVisible(bool(self._atts))

    def _att_chip(self, att_id: str) -> QWidget:
        box = QWidget()
        box.setObjectName("attChip")
        h = QHBoxLayout(box)
        h.setContentsMargins(4, 4, 4, 4)
        h.setSpacing(2)

        path = attach.local_path(att_id)
        thumb = QLabel()
        thumb.setObjectName("attThumb")
        pm = QPixmap(path) if path else QPixmap()
        if not pm.isNull():
            thumb.setPixmap(pm.scaled(76, 52, Qt.KeepAspectRatio,
                                      Qt.SmoothTransformation))
        else:
            thumb.setText("图")
        thumb.setToolTip(path or "（文件已不在）")
        h.addWidget(thumb)

        x = QPushButton("×")
        x.setObjectName("tiny")
        x.setFixedSize(18, 18)
        x.setCursor(Qt.PointingHandCursor)
        x.setToolTip("不发这张")
        x.clicked.connect(lambda _=False, a=att_id: self._del_att(a))
        h.addWidget(x)
        return box

    def _on_files_dropped(self, paths: list) -> None:
        """拖进来的东西分两路：图片进附件条，其余照旧当路径写进输入框。"""
        imgs = [p for p in paths if attach.is_image(p)]
        rest = [p for p in paths if not attach.is_image(p)]
        for p in imgs:
            try:
                self._add_att(attach.save_file(p))
            except Exception:                 # noqa: BLE001
                rest.append(p)                # 读不了就当普通路径给他
        if rest:
            text = "\n".join(rest)
            cur = self.input.toPlainText().strip()
            self.input.setPlainText(f"{cur}\n{text}" if cur else text)
        self.input.moveCursor(QTextCursor.End)
        self.input.setFocus()

    def dragEnterEvent(self, event) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            super().dragEnterEvent(event)

    def dropEvent(self, event) -> None:
        paths = [u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()]
        if paths:
            self._on_files_dropped(paths)
            event.acceptProposedAction()
        else:
            super().dropEvent(event)

    def _stop(self):
        self.agent.stop()
        self.status.setText("正在停止…")

    def _on_finished(self):
        self.send_btn.setEnabled(True)
        self.stop_btn.setEnabled(False)

    # ---------- 事件分发 ----------

    def _on_event(self, ev: dict):
        t = ev.get("type")

        if t == events.APPROVAL:
            self.status.setText(f"等你确认 · {ev.get('name', '')}")
            self._ask_approval(ev)
            return

        if t == events.QUESTION:
            self.status.setText("等你选一个")
            self.chat.append_question(
                ev.get("call_id", ""), ev.get("question", ""),
                ev.get("options") or [], bool(ev.get("multi")),
                ev.get("hint") or "")
            return

        if t == events.REASONING:
            self.chat.append_reasoning(ev.get("text", ""))
            return

        if t == events.PLAN:
            self.plan.set_steps(ev.get("steps") or [], ev.get("progress", ""),
                                ev.get("note", ""))
            self.plan_panel.set_badge(self.plan.progress_text())
            if not self.plan_panel.is_expanded():
                self.plan_panel.set_expanded(True)     # 有计划就摊开，别让用户去点
            self.status.setText("计划已更新")
            return

        if t == events.STATUS:
            self.status.setText(ev["text"])
        elif t == events.NOTE:
            # 自检结论：留在对话里的一条事实，也跟着会话存盘
            self.chat.append_notice(ev.get("text", ""), ok=bool(ev.get("ok", True)))
            self.status.setText(ev.get("text", ""))
        elif t == events.USAGE:
            self._update_info()
        elif t == events.CONTEXT:
            self._ctx = ev
            self._update_info()
            if ev.get("dropped"):
                self.status.setText(
                    f"上下文超预算 · 本次省略最早 {ev['dropped']} 条（原话都还在）")
        elif t == events.METRICS:
            # 这一轮的速度账。流式里一直来，界面就地覆盖同一行。
            # 只给数字，不给结论——T/s 是估的就标「（估）」，不装作精确。
            act = self._active()
            self.chat.append_metrics({
                "model": config.short_model(act.get("model") or ""),
                "where": "本地" if self._is_local(act) else "云端",
                "ttft": ev.get("ttft"), "tps": ev.get("tps"),
                "completion": ev.get("completion"),
                "elapsed": ev.get("elapsed"),
                "estimated": ev.get("estimated"),
            })
        elif t == events.DELTA:
            self.chat.append_delta(ev["text"])
        elif t == events.TOOL_CALL:
            self._call_count += 1
            self.flow_panel.set_badge(str(self._call_count))
            self.flow.add_call(ev["name"], ev.get("args") or {}, ev["call_id"])
            self.chat.append_step(ev["name"], ev.get("args") or {}, ev["call_id"])
        elif t == events.PROGRESS:
            # 工具中途的进度（下载百分比、传了多少）。只占状态栏，不进对话：
            # 模型看不到这一路，人看得见——这就是它的全部用途。
            self.status.setText(ev.get("text") or "进行中…")
        elif t == events.TOOL_RESULT:
            self.flow.finish(ev["call_id"], ev.get("ok", False),
                             ev.get("output", ""), ev.get("elapsed", 0.0))
            self.chat.finish_step(ev["call_id"], ev.get("ok", False),
                                  ev.get("elapsed", 0.0))
        elif t == events.ARTIFACT:
            # 文件真的落盘了：对话流里出一张能点的卡，别让人去文件夹里翻
            self.chat.append_artifact(ev.get("path", ""), ev.get("name", ""),
                                      int(ev.get("size") or 0))
        elif t == events.DONE:
            self.chat.close_message()
            self.chat.finish_questions()
            self._save_session()
            self._refresh_sidebar()
            self._refresh_status()
            self.status.setText(f"结束 · {ev.get('reason', '')}")
        elif t == events.ERROR:
            self.chat.append_error(ev.get("message", ""))
            self.chat.finish_questions()
            self._save_session()
            self._refresh_sidebar()
            self.status.setText("出错了")

    def _ask_approval(self, ev: dict) -> None:
        """危险操作的人工闸门：模态弹窗，工作线程在那边等结果。"""
        name = ev.get("name", "?")
        dlg = build_approval(self, name, ev.get("args") or {})
        dlg.exec()
        self.agent.resolve_approval(ev.get("call_id", ""), dlg.allowed)
        print(f"[审批] {name} {'允许' if dlg.allowed else '拒绝'}")

    def _on_answer(self, call_id: str, picks: list) -> None:
        """用户在提问卡片上选完了，叫醒还在等的执行线程。"""
        self.agent.resolve_answer(call_id, picks)
        self.status.setText("已提交你的选择：" + "、".join(picks))


def main():
    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import QApplication

    app = QApplication(sys.argv)
    app.setStyle("Fusion")

    from ui import i18n

    i18n.install(app)

    ico = config.ROOT / "assets" / "app.ico"
    if ico.exists():
        app.setWindowIcon(QIcon(str(ico)))

    w = MainWindow()
    w.show()
    sys.exit(app.exec())
