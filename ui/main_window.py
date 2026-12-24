"""主窗口：三栏布局（导航 / 工作区 / 面板区），只做组装与事件分发。

右侧四个面板可折叠、可增删——加功能面板时在这里 addWidget 一行，
其余逻辑不用动。
"""
import sys

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication, QComboBox, QHBoxLayout, QLabel, QMainWindow, QPushButton,
    QScrollArea, QSplitter, QStackedWidget, QVBoxLayout, QWidget,
)

from core import config, jobs, searxng, store, tools
from core.agent import Agent
from core.phone import PhoneServer, netutil
from core.session import Session
from ui import theme
from ui.controller import Controller
from ui.panels.autonomous import AutonomousPanel
from ui.panels.info import InfoPanel
from ui.panels.jobs import JobsPanel
from ui.panels.plan import PlanPanel
from ui.sidebar import Sidebar
from ui.widgets import chat_view
from ui.widgets.chat_view import ChatView
from ui.widgets.observer import ObserverWindow
from ui.widgets.panel import Panel
from ui.widgets.preview import PreviewPanel
from ui.widgets.top_bar import TopBar
from ui.window.controls import (
    ACCESS_ITEMS, MAX_W, MIN_CENTER_W, RIGHT_W, THINK_ITEMS,
    _Composer, _ColBox, _FitScroll, _tiny,
)
from ui.window.attach import AttachMixin
from ui.window.common import CommonMixin
from ui.window.events import EventsMixin
from ui.window.modelmenu import ModelMenuMixin
from ui.window.notes import NoteMixin
from ui.window.probes import ProbesMixin
from ui.window.rightpane import RightPaneMixin
from ui.window.runner import RunnerMixin
from ui.window.settings import SettingsMixin
from ui.window.sessions import SessionMixin
from ui.window.status import StatusMixin
from ui.window.tray import TrayMixin
from ui.worker import AgentWorker

# 界面常量、名字工具与内嵌控件统一在 `ui.window.controls`，上面已 re-export。
# AgentWorker 留在本模块命名空间：测试用 MW.AgentWorker 替换成假线程。


class MainWindow(CommonMixin, NoteMixin, ProbesMixin, TrayMixin, StatusMixin,
                RightPaneMixin, ModelMenuMixin, SettingsMixin, SessionMixin,
                RunnerMixin, AttachMixin, EventsMixin, QMainWindow):
    web_ready = Signal(bool, str)       # 本地搜索预热结果（ok, 说明）
    mcp_ready = Signal(int, list)       # MCP 工具数 + 错误列表
    served_ready = Signal(str, str)     # base_url + 服务端实跑模型的短说明
    models_ready = Signal(str, list)     # 服务商名 + 接口探测到的模型名清单
    job_done = Signal(str, str, str)    # 后台任务有结果：kind / 标题 / 正文
    health_ready = Signal(dict)         # 本地端口的探活结果（见 engine.health）
    ext_ready = Signal(str, dict)       # 外部端点后台探活结果：端点名 + health dict

    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"{config.APP_NAME} v{config.APP_VERSION}")
        self.resize(*self._window_size())

        self.cfg = config.load()
        self.load_errors = {}
        self._ctx = {}
        # 服务端实跑模型：_build_ui 里就会渲染模型名，所以这两样必须先生好
        self._served = {}               # base_url → "IQ2_XS · 32K · 纯文本"
        self._served_probing = False
        self._health = {}               # 最近一次本地探活结果
        self._health_probing = False
        self._ext_probing = False       # 外部端点后台验活进行中
        self._ext_pending = ""          # 正在验活的端点名（回来核对是否已切走）
        self._probe_models = {}         # 接口探测到的模型名：provider → [名]，手动刷新才填
        self._last_call = None          # 云端灯只能说这个：(成没成, 几点, 为什么)
        self._last_error = ""
        # 右栏这一轮归谁：False=系统可以自己切到预览；True=用户自己点了进度/关了预览，
        # 这一轮不再抢他的视线。每问一句重置一次（见 _send_text）。
        self._preview_pinned = False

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
        self.ctl = Controller(self.agent)
        self.phone_server = None
        self.phone_url = ""
        try:
            if (self.cfg.get("phone") or {}).get("enabled", False):
                self.phone_server = PhoneServer(self.cfg)
                self.phone_server.start()
                self.phone_url = self.phone_server.page_url()
        except Exception as e:  # noqa: BLE001  手机接入起不来不挡桌面主流程
            self.phone_server = None
            print(f"[手机接入] 启动失败：{e}")
        self.worker = None
        self.auto_worker = None
        self.observer = None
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
        self.models_ready.connect(self._on_models_ready)

        # 顶栏那个灯：本地隔 5 秒真探一次端口。云端不探（要花钱），只报上次调用结果
        self.health_ready.connect(self._on_health)
        self.ext_ready.connect(self._on_external_ready)
        self.health_timer = QTimer(self)
        self.health_timer.timeout.connect(self._probe_health)
        self.health_timer.start(5000)
        QTimer.singleShot(900, self._probe_health)

        # MCP：拉 server 进程也要时间，同样丢后台，拉完再刷工具面板
        self.mcp_ready.connect(self._on_mcp_ready)
        QTimer.singleShot(400, self._warm_mcp)

        # 断点续跑：开机先看一眼上次有没有跑了一半的一轮。
        # 等一会儿再查——工具得先注册齐、本地服务也得有时间起来
        QTimer.singleShot(3000, self._pickup_run)
        # 自治任务恢复：只扫未完成任务并提示，不自动续跑（交人确认）
        QTimer.singleShot(3000, self._pickup_autonomous)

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

        # 托盘驻留：关窗不退出，后台任务继续跑、能弹气泡；真退出走托盘菜单
        self._quitting = False
        self._setup_tray()

    # worker 构造留在本模块：测试用 MW.AgentWorker 打桩假线程，
    # 方法运行时查本模块命名空间才能命中（见 tests/test_attach.py）。
    def _build_worker(self, agent):
        return AgentWorker(agent, self)

    # ---------- 独立观察窗 ----------

    def _open_observer(self) -> None:
        """懒建独立观察窗并抬到前台。隐藏后再开复用同一实例，不重建流水。"""
        if self.observer is None:
            self.observer = ObserverWindow(self)
        act = self._active()
        self.observer.set_model(config.short_model(act.get("model") or ""))
        task = self.ctl.runtime_task()
        self.observer.set_title((task or {}).get("title") or "")
        self.observer.show()
        self.observer.raise_()
        self.observer.activateWindow()

    # ---------- 配置 ----------

    def _window_size(self):
        size = (config.load().get("ui") or {}).get("window") or [1240, 780]
        return int(size[0]), int(size[1])

    def apply_config(self, cfg: dict, reload_tools: bool = False) -> None:
        self.cfg = cfg
        from ui.widgets import tts as _tts
        _voice = cfg.get("voice") or {}
        _tts.set_rate_level(_voice.get("rate", "normal"))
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

    # ---------- 布局 ----------

    def _build_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        outer = QVBoxLayout(central)
        outer.setContentsMargins(12, 10, 12, 12)
        outer.setSpacing(8)

        # 顶上那一条：灯答「能不能干活」，中间那行答「在干什么」。
        # 状态是定语、内容是主语，所以模型在左、进度在中。
        self.topbar = TopBar()
        self.topbar.stopped.connect(self._stop)
        self.topbar.picked.connect(self._model_menu)
        outer.addWidget(self.topbar)

        split = QSplitter(Qt.Horizontal)
        split.setHandleWidth(6)
        # 右栏能一路拖到 0：它是「制品区」，平时可以完全让出屏幕，
        # 将来代码/图片/视频要预览了再拖出来，不画"待放内容"的空框。
        split.setChildrenCollapsible(True)
        outer.addWidget(split, 1)
        self.split = split

        split.addWidget(self._build_sidebar())
        split.addWidget(self._build_center())
        split.addWidget(self._build_panels())

        # 右栏默认 380：一列中文放得下 20 来字，够说清「第 2 步 · 打包成…」，
        # 也够放一张竖图的小样。宽度仍归鼠标（见上：能拖到 0），
        # 拖成多宽就记多宽——下次开还在那儿，别让人每次重拖（第八十一刀）。
        ui = self.cfg.get("ui") or {}
        rw = ui.get("right_width", RIGHT_W)
        try:
            rw = max(0, min(MAX_W, int(rw)))
        except (TypeError, ValueError):
            rw = RIGHT_W
        split.setSizes([190, 700, rw])
        split.setStretchFactor(0, 0)
        split.setStretchFactor(1, 1)
        split.setStretchFactor(2, 0)

        # 拖动结束才写盘（拖的过程中每像素都写一次 config.json 太浪费）
        self._width_timer = QTimer(self)
        self._width_timer.setSingleShot(True)
        self._width_timer.setInterval(400)
        self._width_timer.timeout.connect(self._remember_width)
        split.splitterMoved.connect(lambda *_: self._width_timer.start())

        # 双击中间那根把手 = 右栏回默认宽（收着的时候顺手把它拉出来）。
        # 拖偏了的人不用去猜「原来是多少」，一下回到 380。
        self._right_handle = split.handle(1)        # 0 号是导航/对话之间那根
        self._right_handle.setToolTip("双击：右栏回到默认宽")
        self._right_handle.installEventFilter(self)

        # 底下一行小字：工作目录 · 权限 · 工具数，进度事件也写这儿。
        # 以前挂在 QStatusBar 上——那条东西不吃外面的 12px 边距，字从窗口最左边
        # 起笔，和上面的三栏错开一截，看着像忘了对齐。挪进同一个布局就齐了。
        status_row = QWidget()
        sl = QHBoxLayout(status_row)
        sl.setContentsMargins(0, 0, 0, 0)
        sl.setSpacing(8)
        self.status = QLabel("")
        self.status.setObjectName("statusText")
        sl.addWidget(self.status, 1)
        self.phone_btn = QPushButton("手机")
        self.phone_btn.setObjectName("phoneBadge")
        self.phone_btn.setCursor(Qt.PointingHandCursor)
        self.phone_btn.setFixedHeight(20)
        self.phone_btn.setToolTip("手机扫码连接本机 Agent（同一局域网）")
        self.phone_btn.clicked.connect(self._show_phone)
        if not self.phone_url:
            self.phone_btn.hide()
        sl.addWidget(self.phone_btn, 0, Qt.AlignRight)
        # 角标：右栏被预览占着的时候，「进度」还剩这么一颗小方块在地上。
        # 它同时是「进度没丢」的凭据和回进度的门——不然预览一开，人以为进度没了。
        self.plan_badge = QPushButton("")
        self.plan_badge.setObjectName("planBadge")
        self.plan_badge.setCursor(Qt.PointingHandCursor)
        self.plan_badge.setFixedHeight(20)
        self.plan_badge.setToolTip("回到进度（计划 / 任务 / 流程）")
        self.plan_badge.clicked.connect(lambda: self._show_progress())
        self.plan_badge.hide()
        sl.addWidget(self.plan_badge, 0, Qt.AlignRight)
        outer.addWidget(status_row)

        self.chat.render_history(self.ctl.session_messages())
        self._refresh_sidebar()
        self._refresh_status()
        self._sync_topbar()

    def _build_sidebar(self) -> QWidget:
        self.sidebar = Sidebar()
        self.sidebar.new_session.connect(self._new_session)
        self.sidebar.settings.connect(self._settings)
        self.sidebar.mcp_manage.connect(self._mcp_manage)
        self.sidebar.session_selected.connect(self._switch_session)
        self.sidebar.session_delete.connect(self._delete_session)
        self.sidebar.autonomous_new.connect(self._start_autonomous)
        return self.sidebar

    def _build_center(self) -> QWidget:
        center = QWidget()
        # 对话区能被挤窄，但不该被它自己的内容定死：QWidget 的 minimumSizeHint
        # 是「按内容算出来的最小宽」，一条长路径/长代码就能把它顶到 900，
        # 于是右栏拖到一半就撞墙——鼠标还在拖，宽度不动，像卡住了（第八十一刀）。
        # 显式给一条底线，让「自由大小」真的自由。
        center.setMinimumWidth(MIN_CENTER_W)
        cv = QVBoxLayout(center)
        cv.setContentsMargins(0, 0, 0, 0)
        cv.setSpacing(8)

        self.chat = ChatView()
        self.chat.retry_requested.connect(self._retry)
        self.chat.edit_requested.connect(self._edit)
        self.chat.files_dropped.connect(self._on_files_dropped)
        self.chat.preview_requested.connect(self._preview_artifact)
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

        # 发送和停止是同一个动作的两种状态：空闲写「发送」，跑起来变「停止」。
        # 拆成两个常驻按钮，等于一半时间摆着个灰的，还白占输入框右边的地方。
        self.run_btn = QPushButton("发送")
        self.run_btn.setObjectName("runBtn")
        self.run_btn.setFixedHeight(76)
        self.run_btn.setCursor(Qt.PointingHandCursor)
        self.run_btn.clicked.connect(self._on_run_btn)
        row.addWidget(self.run_btn)

        # 输入框这一条必须和正文同宽、同位置。上面居中、下面拉满整屏，
        # 看着就是排版错版——"书页"得从顶到底都是同一条边。
        self._bottom = _ColBox()
        self._bottom.resized.connect(self._sync_bottom_col)
        bh = QHBoxLayout(self._bottom)
        bh.setContentsMargins(0, 0, 0, 0)
        bh.setSpacing(0)
        self._bcol = QWidget()
        bc = QVBoxLayout(self._bcol)
        bc.setContentsMargins(20, 0, 20, 0)   # 和 ChatView 的列内边距对齐
        bc.setSpacing(8)
        bc.addWidget(self.att_bar)
        bc.addLayout(row)
        bc.addWidget(self._build_bar())
        bh.addStretch(1)
        bh.addWidget(self._bcol)
        bh.addStretch(1)
        cv.addWidget(self._bottom)
        return center

    def _sync_bottom_col(self) -> None:
        """把输入区收到和正文一样宽，两处用同一个上限。"""
        if not hasattr(self, "_bcol"):
            return
        avail = max(360, self._bottom.width() - 8)
        want = min(avail, ChatView.MAX_COL)
        if self._bcol.width() != want:
            self._bcol.setFixedWidth(want)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._sync_bottom_col()
        self._fit_plan_view()       # 栏变窄 → 计划换行变多，身高得重量

    def _build_bar(self) -> QWidget:
        """输入框下面那一行。整条只有两个文字下拉和一个提示位，没有彩色开关。

        思考做成三态（开 / 关 / 自动）用**文字**，不用三种颜色：
        颜色在这套界面里只表示「状态」，拿颜色表示「模式」会和引擎灯撞车，
        最后谁都不知道那个黄点是"在准备"还是"选了自动"。

        模型不在这儿——它在顶栏，和灯挨着。原来这里既有一个模型下拉、
        又有一个「⚡ 本地服务」，看着像两件事，实际上是一件事的两层
        （先要有服务在跑，再要在这家名下选个名字），
        结果就长出了「我只是换个模型，怎么把引擎启动了」这种误会。
        """
        bar = QWidget()
        bar.setObjectName("composerBar")
        h = QHBoxLayout(bar)
        h.setContentsMargins(2, 0, 2, 0)
        h.setSpacing(8)

        self.think_box = QComboBox()
        self.think_box.setObjectName("modeBox")
        for key, label in THINK_ITEMS:
            self.think_box.addItem(label, key)
        self.think_box.setToolTip(
            "开：先推理再回答，慢一些但更稳，过程显示在回复上方\n"
            "关：直接答，最快\n"
            "自动：不发这个参数，交给模型自己判断")
        self.think_box.currentIndexChanged.connect(self._on_think_changed)
        h.addWidget(self.think_box)

        self.access_box = QComboBox()
        self.access_box.setObjectName("modeBox")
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

        h.addStretch(1)

        # 唯一的常驻提示位。平时空着，有事才亮一个黄点加一句话。
        # 常驻一行教程（「Enter 发送」）最后一定会被无视，还白白占着最右边。
        self.composer_hint = QLabel("")
        self.composer_hint.setObjectName("composerHint")
        self.composer_hint.hide()
        h.addWidget(self.composer_hint)

        self._sync_bar()        # 启动时 apply_config 跑在 bar 建出来之前，这里补一次
        return bar

    # ---------- 控制条 ----------

    def _build_panels(self) -> QWidget:
        right = QWidget()
        rv = QVBoxLayout(right)
        rv.setContentsMargins(0, 0, 0, 0)
        rv.setSpacing(8)

        # ① 进度 = 计划 + 任务。它们答的是同一个问题「这活儿走到哪了」：
        #    计划是模型自己排的步骤，任务是后台在跑的活。分成两个面板，
        #    等于让用户在两个都关着的盒子里找同一件事。
        self.plan = PlanPanel()
        self.plan.changed.connect(self._fit_plan_view)
        self.plan.changed.connect(self._sync_plan_badge)
        self.plan_view = _FitScroll()
        self.plan_view.resized.connect(self._fit_plan_view)
        self.plan_view.setWidgetResizable(True)
        self.plan_view.setFrameShape(QScrollArea.NoFrame)
        self.plan_view.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.plan_view.setWidget(self.plan)
        self.plan_view.setMaximumHeight(150)

        self.task_list = JobsPanel()
        self.task_list.changed.connect(self._on_tasks_changed)
        self.task_list.ask_model.connect(self.ask_about_job)
        self.task_view = QScrollArea()
        self.task_view.setWidgetResizable(True)
        self.task_view.setFrameShape(QScrollArea.NoFrame)
        self.task_view.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.task_view.setWidget(self.task_list)

        self.progress_box = QWidget()
        pv = QVBoxLayout(self.progress_box)
        pv.setContentsMargins(0, 0, 0, 0)
        pv.setSpacing(6)
        pv.addWidget(self.plan_view, 0)
        pv.addWidget(self.task_view, 1)
        self.auto_panel = AutonomousPanel()
        self.auto_panel.delete_requested.connect(self._on_panel_delete_auto)
        self.auto_panel.open_observer.connect(self._open_observer)
        self.auto_panel_box = Panel("自治任务", self.auto_panel, expanded=False)
        self.auto_panel_box.hide()      # 平时右栏只剩进度；开自治任务时再摊出来
        pv.addWidget(self.auto_panel_box, 0)
        self.progress_panel = Panel("进度", self.progress_box, expanded=True)

        # 右栏一场两用（第七十七刀）：
        #   平时  —— 进度（计划 + 任务 + 流程），地标在这儿，用户认这个位置
        #   出制品 —— 换成预览：点对话里哪张卡就看哪张，✕ 回进度
        # 为什么不两栏并排：右栏本来就只有 380px，竖着再切一半，图和字都看不清；
        # 而且「正在排队干活」和「这件东西长什么样」从来不是同时要看的两件事。
        self.preview = PreviewPanel()
        self.preview.closed.connect(self._show_progress)
        # 全场只许一处出声（第八十三刀）：对话里那张卡开始播时，把右栏这台按停。
        # 反方向不用挂——右栏 load 时自己会 _hush(None)。
        chat_view.set_hush_hook(self.preview.stop_media)

        # 回到看过的那一件（第七十九刀）：产物卡一滚出屏幕，就再没有入口回预览了。
        # 这行只在「进度的页面上、而且右栏确实记得一件」时出现——
        # 它回答的是「你刚才在看什么」，所以摆在进度页的题头上，不占底栏。
        self.last_seen = QPushButton("")
        self.last_seen.setObjectName("lastSeen")
        self.last_seen.setCursor(Qt.PointingHandCursor)
        self.last_seen.setToolTip("回到刚才那件的预览")
        self.last_seen.clicked.connect(lambda: self._back_to_preview())
        self.last_seen.hide()

        self.progress_page = QWidget()
        pg = QVBoxLayout(self.progress_page)
        pg.setContentsMargins(0, 0, 0, 0)
        pg.setSpacing(4)
        pg.addWidget(self.last_seen, 0)
        pg.addWidget(self.progress_panel, 1)

        self.right_stack = QStackedWidget()
        self.right_stack.addWidget(self.progress_page)
        self.right_stack.addWidget(self.preview)
        rv.addWidget(self.right_stack, 1)

        # ② 运行信息：退休。Token / 上下文 / 工具数属于「要查才查」的东西，
        #    不值得常驻一列——真正随时要看的（模型、能不能用）已经在顶栏了。
        #    对象留着不删：`_update_info` 照常写，将来想恢复一行 show() 就行。
        self.info = InfoPanel()
        self.info_panel = Panel("运行信息", self.info, expanded=False)
        self.info_panel.hide()

        self._fit_plan_view()
        return right

    def _show_phone(self) -> None:
        """手机连接对话框：二维码 + 地址，同一局域网扫码进入。"""
        from PySide6.QtWidgets import QDialog, QLabel, QPushButton, QVBoxLayout
        from PySide6.QtWidgets import QApplication
        dlg = QDialog(self)
        dlg.setWindowTitle("手机连接")
        lay = QVBoxLayout(dlg)
        url = self.phone_url
        png = netutil.qr_png_bytes(url)
        if png:
            from PySide6.QtGui import QPixmap
            pix = QPixmap()
            pix.loadFromData(png)
            img = QLabel()
            img.setPixmap(pix.scaled(220, 220))
            lay.addWidget(img, alignment=Qt.AlignCenter)
        else:
            lay.addWidget(QLabel("未装 qrcode 库，扫不了码，在手机浏览器手动打开下面地址"))
        link = QLabel(url)
        link.setWordWrap(True)
        lay.addWidget(link)
        note = QLabel("手机和电脑需连同一个 WiFi；地址带令牌，别发给别人")
        note.setWordWrap(True)
        lay.addWidget(note)
        copy = QPushButton("复制地址")
        copy.clicked.connect(lambda: QApplication.clipboard().setText(url))
        lay.addWidget(copy)
        dlg.exec()

    def _ask_close_choice(self) -> str:
        """点 X 时的三选：退出程序 / 系统托盘 / 取消。返回 quit / tray / cancel。"""
        from PySide6.QtWidgets import QMessageBox

        box = QMessageBox(self)
        box.setIcon(QMessageBox.Question)
        box.setWindowTitle("退出 Agent Shell？")
        box.setText("要直接退出程序（连同后台进程一起关掉），还是先缩到系统托盘？")
        b_quit = box.addButton("退出程序", QMessageBox.ButtonRole.AcceptRole)
        b_tray = box.addButton("系统托盘", QMessageBox.ButtonRole.ActionRole)
        b_cancel = box.addButton("取消", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(b_cancel)
        box.exec()
        if box.clickedButton() is b_quit:
            return "quit"
        if box.clickedButton() is b_tray:
            return "tray"
        return "cancel"

    def _close_confirmable(self) -> bool:
        """只有窗口确实对用户可见、且建起了托盘，点 X 才弹三选。

        回归测试里直接构造 MainWindow() 但不 show()，w.close() 是程序内部收口，
        不该弹模态框；真机 main() 会 w.show()，用户点 X 时窗口可见才确认。
        """
        return bool(getattr(self, "tray", None)) and self.isVisible()

    def closeEvent(self, event) -> None:
        # 托盘驻留：真实 GUI 先弹三选（退出 / 托盘 / 取消）；无头测试或无托盘
        # 直接走下面的退出收口，行为与原来一致。
        if not getattr(self, "_quitting", False) and self._close_confirmable():
            choice = self._ask_close_choice()
            if choice == "cancel":
                event.ignore()
                return
            if choice == "tray":
                event.ignore()
                self.hide()
                return
            self._quitting = True
        # 关窗前把右栏宽度落一次：拖完 400ms 内就关掉的话，那次拖动本来会丢
        if getattr(self, "_width_timer", None):
            self._width_timer.stop()
        self._remember_width()
        if getattr(self, "scheduler", None):
            self.scheduler.stop()
        if self._busy():
            self.ctl.stop()
            if self.worker:
                self.worker.wait(3000)
            if self.auto_worker:
                self.auto_worker.wait(3000)
        if getattr(self, "mcp", None):
            try:
                self.mcp.close()
            except Exception:                 # noqa: BLE001  关窗口别为了它报错
                pass
        if getattr(self, "phone_server", None):
            try:
                self.phone_server.stop()
            except Exception:                 # noqa: BLE001
                pass
        try:
            searxng.stop(self.cfg)
        except Exception:                 # noqa: BLE001  关窗口别为了它报错
            pass
        self._save_session()
        if getattr(self, "tray", None):
            self.tray.hide()
        super().closeEvent(event)

def main():
    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import QApplication

    app = QApplication(sys.argv)
    app.setStyle("Fusion")

    from ui import i18n

    i18n.install(app)

    # 外观偏好要在建窗之前装进去：窗口构造里那次 theme.apply() 会读它决定配色，
    # 装晚了就先闪一下系统的颜色再跳过去。
    from ui import theme as _theme
    _theme.set_pref((config.load().get("ui") or {}).get("theme") or "auto")

    ico = config.ROOT / "assets" / "app.ico"
    if ico.exists():
        app.setWindowIcon(QIcon(str(ico)))

    w = MainWindow()
    w.show()
    sys.exit(app.exec())

