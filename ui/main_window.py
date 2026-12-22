"""主窗口：三栏布局（导航 / 工作区 / 面板区），只做组装与事件分发。

右侧四个面板可折叠、可增删——加功能面板时在这里 addWidget 一行，
其余逻辑不用动。
"""
import json
import re
import sys
import threading
import time

from PySide6.QtCore import (QBuffer, QEvent, QIODevice, Qt, QTimer,
                            Signal)
from PySide6.QtGui import (QImage, QKeySequence, QPixmap, QShortcut,
                           QTextCursor)
from PySide6.QtWidgets import (
    QApplication, QComboBox, QDialog, QHBoxLayout, QInputDialog, QLabel,
    QMainWindow,
    QMenu, QMessageBox, QPlainTextEdit, QPushButton, QScrollArea, QSplitter,
    QStackedWidget, QSystemTrayIcon, QVBoxLayout, QWidget,
)

from core import (artifacts, attach, config, discover, engine, events,
                  flows, jobs, journal, mcp, ocr, searxng, store, tools)
from core.agent import Agent
from core.autonomous import task as auto_task
from core.autonomous.runtime import Runtime
from core.logging import log
from core.session import Session
from ui import theme
from ui.autonomous_worker import AutonomousWorker
from ui.controller import Controller
from ui.dialogs.approval import build as build_approval
from ui.dialogs.settings import SettingsDialog
from ui.panels.autonomous import AutonomousPanel
from ui.panels.info import InfoPanel
from ui.panels.jobs import JobsPanel
from ui.panels.plan import PlanPanel
from ui.sidebar import Sidebar
from ui.widgets import chat_view
from ui.widgets.chat_view import ChatView
from ui.widgets.panel import Panel
from ui.widgets.preview import PreviewPanel
from ui.widgets.top_bar import TopBar
from ui.worker import AgentWorker

ACCESS_ITEMS = [
    ("read", "只读"),
    ("standard", "标准"),
    ("full", "完全"),
]

# 思考三态。「自动」不发 thinking 参数，交给服务端自己判断——
# Qwen 官方就是让模型自己决定要不要想，比关键词规则可靠。
THINK_ITEMS = [
    ("on", "思考 · 开"),
    ("off", "思考 · 关"),
    ("auto", "思考 · 自动"),
]

# 顶栏那种「一眼认出是谁」的短名：量化档和 uncensored 这类尾巴都砍掉。
# 完整名字在 tooltip 和菜单里，一个都不少。
_TAIL = re.compile(r"[-_](?:I?Q\d[A-Z0-9_]*|UD|GGUF|gguf)$")

RIGHT_W = 380                  # 右栏默认宽（第一次开、以及没拖过的时候）
MAX_W = 900                    # 记住的上限：再宽就不是「抽屉」了，对话会被挤没
MIN_CENTER_W = 320             # 对话区底线：再窄就没法读，右栏也别想再宽


def _human_size(n: int) -> str:
    """给删除确认弹窗用：1.2 GB / 318 KB / 199 B。"""
    v = float(n or 0)
    for unit in ("B", "KB", "MB", "GB"):
        if v < 1024 or unit == "GB":
            return (f"{int(v)} {unit}" if unit == "B" else f"{v:.1f} {unit}")
        v /= 1024
    return f"{v:.1f} GB"


def _tiny(name: str) -> str:
    s = config.short_model(name or "")
    s = s.replace(".gguf", "")
    for junk in ("-Uncensored", "-uncensored", "-GGUF", "-gguf"):
        i = s.find(junk)
        if i > 0:
            s = s[:i]
    # 尾巴可能不止一层（`-UD-Q4_K_M` 要剥两次才干净），所以剝到剥不动为止
    prev = None
    while prev != s:
        prev = s
        s = _TAIL.sub("", s)
    return s or prev or name


class _ColBox(QWidget):
    """跟着正文列同宽的容器。

    自己一变宽就通知外面重算一次。不能只靠窗口的 resizeEvent：
    左右栏拖拽、面板收起都不会改变窗口尺寸，但都会改变这条的可用宽度。
    """
    resized = Signal()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.resized.emit()


class _FitScroll(QScrollArea):
    """会报告「我变尺寸了」的滚动区。

    高度要按内容收，而内容的身高取决于可用宽度（同一句话窄了就换行、变高）。
    宽度是**布局**给的，不是窗口给的：右栏拖一下、确认框关掉、面板折叠，
    窗口尺寸一点没变，计划却已经换过行了——只挂在窗口 resizeEvent 上会漏。
    """

    resized = Signal()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.resized.emit()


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

    def canInsertFromMimeData(self, src) -> bool:
        """粘贴前的闸门：默认实现只认文字 / HTML，纯截图会被判成 False，
        直接拦下——下面的 insertFromMimeData 压根收不到。有图就放行，收图在那边。"""
        if src.hasImage():
            return True
        return super().canInsertFromMimeData(src)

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
    health_ready = Signal(dict)         # 本地端口的探活结果（见 engine.health）

    def __init__(self):
        super().__init__()
        self.setWindowTitle("Agent Shell")
        self.resize(*self._window_size())

        self.cfg = config.load()
        self.load_errors = {}
        self._ctx = {}
        # 服务端实跑模型：_build_ui 里就会渲染模型名，所以这两样必须先生好
        self._served = {}               # base_url → "IQ2_XS · 32K · 纯文本"
        self._served_probing = False
        self._health = {}               # 最近一次本地探活结果
        self._health_probing = False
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
        self.worker = None
        self.auto_worker = None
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

        # 顶栏那个灯：本地隔 5 秒真探一次端口。云端不探（要花钱），只报上次调用结果
        self.health_ready.connect(self._on_health)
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

    # ---------- 托盘 / 外送通知 ----------

    def _setup_tray(self) -> None:
        from PySide6.QtGui import QIcon

        self.tray = None
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        ico = config.ROOT / "assets" / "app.ico"
        icon = QIcon(str(ico)) if ico.exists() else self.windowIcon()
        self.tray = QSystemTrayIcon(icon, self)
        self.tray.setToolTip("Agent Shell · 后台任务在跑")
        menu = QMenu()
        act_show = menu.addAction("显示主窗口")
        act_show.triggered.connect(self._show_from_tray)
        act_quit = menu.addAction("退出")
        act_quit.triggered.connect(self._quit_app)
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self._tray_activated)
        self.tray.show()

    def _tray_activated(self, reason) -> None:
        # 双击（或点托盘图标）把主窗口叫回来
        if reason in (QSystemTrayIcon.DoubleClick, QSystemTrayIcon.Trigger):
            self._show_from_tray()

    def _show_from_tray(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def _notify_cfg(self) -> dict:
        return self.cfg.get("notify") or {}

    def _push_notification(self, kind: str, title: str, body: str) -> None:
        """外送通道：托盘气泡 + 提示音。核心事件已经进了对话，这里只是兜底提醒。"""
        cfg = self._notify_cfg()
        if self.tray is not None and cfg.get("tray", True):
            icon = (QSystemTrayIcon.Warning if kind == "fail"
                    else QSystemTrayIcon.Information)
            self.tray.showMessage(title, body[:200], icon, 4000)
        if cfg.get("sound", True):
            QApplication.beep()

    def _quit_app(self) -> None:
        self._quitting = True
        self.close()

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
            self._note(f"MCP：{len(errs)} 个 server 没连上（{errs[0]}）")
        elif n:
            self._note(f"MCP：{n} 个外部工具已就位")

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
            self._note("本地搜索已就绪")
        else:
            # 别弹窗打断，只在输入框下面说一句，用户要用搜索时自然看得见
            self._note(f"本地搜索没起来：{why}")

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
            self._note(f"服务端实跑 {text.split(' · ')[0]}（与设置不符）")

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
        """配置变了（比如换了服务商）就把控制条和顶栏对齐，别让界面骗人。"""
        if not hasattr(self, "think_box"):
            return
        # 软关思考（no_think）：这家每一步都在 system 里挂 /no_think，思考下拉说了不算。
        # 不置灰的话，用户选「开」、控件亮着、模型照样不推理——界面就成了假账。
        hard_off = config.no_think(self.cfg)
        # 本机引擎走模板变量（chat_template_kwargs），它认这个开关——不能因为
        # providers.local.thinking 那个能力位是 False 就把下拉整个禁掉。
        # 以前这里只看了能力位，本地档下拉直接是灰的，点都点不动。
        supported = (self._is_local(self._active())
                     or bool(self._active().get("thinking"))) and not hard_off
        v = (self.cfg.get("ui") or {}).get("thinking")
        key = "auto" if v == "auto" else ("on" if v else "off")

        self.think_box.blockSignals(True)
        self.think_box.setCurrentIndex(max(0, self.think_box.findData(key)))
        self.think_box.blockSignals(False)
        self.think_box.setEnabled(supported)
        if hard_off:
            self.think_box.setToolTip(
                "这家服务商配了 no_think：system 末尾挂 /no_think，思考已被关掉。\n"
                "Qwen3 默认先写一大段推理再动手，Agent 每步都在等；实测关掉快四倍、"
                "工具调用还更干净。\n想恢复：设置里去掉这家的 no_think")
        elif supported:
            self.think_box.setToolTip(
                "开：先推理再回答，过程显示在回复上方\n"
                "关：直接答，最快\n"
                "自动：不发参数，交给模型自己判断")
        else:
            self.think_box.setToolTip(
                f"{self._active()['label']} 不支持 thinking 参数，换到支持的服务商才有用")

        self.access_box.blockSignals(True)
        self.access_box.setCurrentIndex(
            max(0, self.access_box.findData(self.cfg.get("access") or "standard")))
        self.access_box.blockSignals(False)

        # 不支持工具的模型，输入框就先说实话，别让用户白等
        caps = config.model_caps(self.cfg)
        if hasattr(self, "input"):
            self.input.setPlaceholderText(
                "这个模型不支持工具调用，只能纯对话 · Enter 发送" if not caps.get("tools")
                else "描述任务，Enter 发送 · Shift+Enter 换行 · 拖文件进来也行")

        self._sync_topbar()

    # ---------- 顶栏：谁在跑、能不能用 ----------

    def _sync_topbar(self) -> None:
        """顶栏那个灯和模型名，全窗口只有这一处改。

        灯答「现在能不能发消息」，中间那行答「这一轮跑到哪」。两件事分开写，
        因为合成一句之后，「它在思考」和「它坏了」在屏幕上长得一模一样。
        """
        if not hasattr(self, "topbar"):
            return
        act = self._active()
        local = self._is_local(act)
        name = _tiny(act["model"]) or "（没配模型）"
        self.topbar.set_model(
            f"{name} · {'本地' if local else '云端'}",
            f"{act['label']}\n{act['model'] or '（没配模型）'}\n{act['base_url']}\n"
            "点一下换端点 / 换模型")
        state, tip = self._lamp_for(act)
        self.topbar.set_lamp(state, tip)

    def _lamp_for(self, act: dict):
        """这个灯到底能说什么——说不了的就别说。

        本地：真探端口（`engine.health`），绿/黄/灰/红都是实测。
        云端：探活要花钱，而且云端没有「启动中」这个过程，所以只报**上一次调用**的
              结果，并在 tooltip 里写明是上次的——不装作实时。

        本地灯不亮时只报事实（连不上 / 在加载），不承诺"我能帮你起"：
        启停不归这个程序管，灯只管说实话。
        """
        if not self._is_local(act):
            # 没填 Key 的云端不是「不知道通不通」，是「根本发不出去」。
            # 以前这里只报上一次调用的结果，从没调过就说"不知道通不通"——
            # 灯是灰的、话是含糊的，用户点发送才撞 401。
            if not str(act.get("api_key") or "").strip():
                return "error", (f"{act['label']}：还没填 API Key\n"
                                 "发消息会直接 401，先去设置里填上")
            last = getattr(self, "_last_call", None)
            if not last:
                return "down", (f"{act['label']}：还没调用过，不知道通不通\n"
                                "（云端不主动探活，每探一次都要钱）")
            ok, when, why = last
            return ("ok" if ok else "error",
                    f"{act['label']}：上次调用{'成功' if ok else '失败'}于 {when}"
                    + (f"\n{why}" if why else ""))
        h = getattr(self, "_health", None)
        if not h:
            return "down", "本地端口还没探过（每 5 秒探一次）"
        st = h.get("state")
        return ({"ok": "ok", "loading": "loading", "error": "error"}.get(st, "down"),
                h.get("detail") or "")

    def _show_step(self, text: str) -> None:
        """顶栏中间那行：这一轮跑到哪。和底部状态栏同一句话，只是放进视线里。"""
        if hasattr(self, "topbar"):
            self.topbar.set_step(text or "")

    # ---------- 灯的数据源 ----------

    def _probe_health(self) -> None:
        """隔几秒问一次本地端口还在不在。

        必须丢后台线程：`engine.health` 有 1~2 秒超时，放主线程里每 5 秒卡一次，
        鼠标一顿一顿的，比没有灯还糟。
        """
        if getattr(self, "_health_probing", False):
            return
        act = self._active()
        if not self._is_local(act):
            self._health = {}                 # 云端不探：每探一次都要钱
            self._sync_topbar()
            return
        url = act.get("base_url") or ""
        self._health_probing = True

        def work():
            try:
                h = engine.health(url, timeout=1.5)
            except Exception as e:            # noqa: BLE001  探活不该把界面带崩
                h = {"state": "error", "detail": str(e)}
            self.health_ready.emit(h)

        threading.Thread(target=work, daemon=True).start()

    def _on_health(self, h: dict) -> None:
        self._health = h
        self._health_probing = False
        self._sync_topbar()

    def _on_scheme_changed(self, *args) -> None:
        # 用户按住深色/浅色时，系统怎么换都别动界面——那正是他锁它的原因。
        if not theme.follow_system():
            return
        self._repaint_theme()

    def _repaint_theme(self) -> None:
        """把整套配色重刷一遍。系统换主题和用户手动切都走这里，只此一处。

        只改 QSS 不够：回复正文是富文本、颜色硬编码在 HTML 里，工具时间线
        自己挑调色板画扫光，标题栏是 DWM 画的——这三处 QSS 都够不着。
        """
        app = QApplication.instance()
        if not app:
            return
        theme.apply(app)
        theme.dark_titlebar(self, theme.scheme() == "dark")
        self.chat.restyle()
        for w in (getattr(self, "topbar", None),
                  getattr(self, "tools_list", None)):
            if w is not None and hasattr(w, "restyle"):
                w.restyle()
        self._update_info()

    def _pick_theme(self, name: str) -> None:
        """手动切外观。存进 ui.theme，下次启动照这个来。"""
        name = name if name in ("auto", "dark", "light") else "auto"
        self.cfg.setdefault("ui", {})["theme"] = name
        theme.set_pref(name)
        self._save_cfg()
        self._repaint_theme()
        self._note({"auto": "外观跟随系统", "dark": "外观切到深色",
                    "light": "外观切到浅色"}[name])

    def _theme_menu(self, parent: QMenu) -> None:
        """外观子菜单，挂在换模型那个菜单底下。

        没往设置页塞：那一页本来是四个格子改参数的地方，主题是「随时想切」的，
        不该埋在三级里。菜单上写着当前是哪个，不用点开才知道。
        """
        cur = theme.pref()
        sub = parent.addMenu("外观 · " + {"auto": "跟随系统", "dark": "深色",
                                          "light": "浅色"}[cur])
        for key, label in (("auto", "跟随系统"), ("dark", "深色"), ("light", "浅色")):
            a = sub.addAction(("✓ " if key == cur else "　　") + label)
            a.triggered.connect(lambda _=False, n=key: self._pick_theme(n))

    def showEvent(self, event) -> None:
        super().showEvent(event)
        # 标题栏是系统画的，QSS 管不着。深色界面配一根白标题栏太跳，
        # 交给 DWM 自己刷（非 Windows 静默跳过）。
        theme.dark_titlebar(self, theme.scheme() == "dark")
        # 映射完成前设的那次会被窗口管理器覆盖掉，落定后再补一拍。
        QTimer.singleShot(0, lambda: theme.dark_titlebar(
            self, theme.scheme() == "dark"))
        # 第七十六刀：启动时 _reset_view 先清计划，那时窗口还没显示、viewport 宽度是 0，
        # _apply_plan_fit 直接返回，计划那块就停在默认的 150px 不收了——真机上表现为
        # 空态那句话底下压着一大块空白。窗口真出来了再量一次。
        if hasattr(self, "plan_view"):
            self._fit_plan_view()

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        # 最大化 / 还原会重画非客户区，Win10 上暗色跟着丢。
        # 这是真机截图上验出来的：属性读回是 1，标题栏照样白。
        if event.type() == QEvent.WindowStateChange:
            theme.dark_titlebar(self, theme.scheme() == "dark")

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

    # ---------- 换模型：全窗口只有一个入口 ----------
    # 这个程序只管「连谁」，不管「谁被拉起来」：引擎启停全交给插头和桌面启动器。
    # 于是菜单里只剩两类动作——换到哪个端点（立刻就生效）、在这家名下换哪个模型名
    # （也立刻生效）。没有哪一项会动进程，也就不需要"等一两分钟"这种提示了。

    def _model_menu(self) -> None:
        """点顶栏那个模型名：别的本机端点 / 这一家配过的模型，都在这一个菜单里。"""
        m = self._build_model_menu()
        w = self.topbar.model
        m.exec(w.mapToGlobal(w.rect().bottomLeft()))

    def _build_model_menu(self) -> QMenu:
        """造菜单，不弹。弹的时机归调用方，测试也只造不弹。"""
        act = self._active()
        ext = engine.external_names(self.cfg)

        m = QMenu(self)
        m.addAction(f"现在：{act['label']} · {config.short_model(act['model'])}"
                    ).setEnabled(False)
        # 没 Key 的云端：在换模型这个位置就说清楚，别让人切过去、发一句、
        # 等一个 401 才知道少填了一格。
        if not self._is_local(act) and not str(act.get("api_key") or "").strip():
            fill = m.addAction("还没填 API Key · 发消息会 401（点这里去填）")
            fill.triggered.connect(self._settings)
        m.addSeparator()

        if ext:
            m.addAction("其他本机端点 · 点一下就切，不启停进程").setEnabled(False)
            for name in ext:
                e = (self.cfg.get("providers") or {}).get(name) or {}
                hit = name == (self.cfg.get("provider") or "")
                label = ("✓ " if hit else "　　") + str(e.get("label") or name)
                if e.get("model"):
                    label += "  ·  " + config.short_model(str(e["model"]))
                a = m.addAction(label)
                a.triggered.connect(lambda _=False, n=name: self._pick_external(n))
            m.addSeparator()

        m.addAction("这一家配过的模型 · 立刻生效").setEnabled(False)
        models = act.get("models") or []
        for name in models:
            a = m.addAction(("✓ " if name == act["model"] else "　　")
                            + config.short_model(name))
            a.triggered.connect(lambda _=False, n=name: self._pick_model(n))
        if not models:
            m.addAction("（这一家还没配模型）").setEnabled(False)

        m.addSeparator()
        self._theme_menu(m)
        m.addAction("去设置里改…").triggered.connect(self._settings)
        return m

    def _pick_external(self, name: str) -> None:
        """切到另一个本机端点：只换地址，不碰进程。

        服务活着没，一问就知道——没活就直说它没在跑，别切过去让人发一句才撞墙。
        启动它不归这个程序：那是启动器或插头的事。
        """
        if name == (self.cfg.get("provider") or ""):
            self._note(f"已经在用 {name} 了")
            return
        e = (self.cfg.get("providers") or {}).get(name) or {}
        label = str(e.get("label") or name)
        base = str(e.get("base_url") or "")
        h = engine.health(base)
        if h.get("state") == "down":
            self._note(f"{label} 没在跑（{base} 连不上），先用启动器把它起起来")
            return
        if h.get("state") == "loading":
            self._note(f"{label} 正在加载模型，等它就绪再切")
            return
        self.cfg["provider"] = name
        applied = self._after_switch()
        self._save_cfg()
        self._sync_bar()
        self._refresh_status()
        ctx_k = int((self.cfg.get("context") or {}).get("max_tokens", 0)) // 1000
        tail = f" · 窗口 {ctx_k}K" if applied else ""
        self._note(f"已切到 {label} · 立刻生效{tail}")

    def _note(self, text: str, hold: int = 6000) -> None:
        """控制条右边那个提示位：说一句话，亮一个黄点，到点自己收。

        `hold=0` 表示常驻（要等到有结果的那种话，得一直挂着）。
        常驻的那句不许被随后的一句「顺手报个好消息」顶掉——典型场景：配置写不进去
        先喊了一声，紧接着那句「外观切到深色」就把它盖了，等于白喊。
        """
        if not text:
            self.composer_hint.clear()
            self.composer_hint.hide()
            self._note_sticky = False
            return
        if getattr(self, "_note_sticky", False) and hold:
            return
        self.composer_hint.setText(f"● {text}")
        self.composer_hint.show()
        self._note_sticky = (hold == 0)
        # 每次说话都换一个号：6 秒内又来了新的，旧定时器到点发现号变了，
        # 就什么都不做——不然它会把刚上来的新消息清掉。
        self._note_seq = getattr(self, "_note_seq", 0) + 1
        seq = self._note_seq
        if hold:
            QTimer.singleShot(hold, lambda: self._clear_note(seq))

    def _save_cfg(self, quiet: bool = False) -> bool:
        """落盘配置。写不进去要说话。

        磁盘满、目录只读、config.json 被占用时 save 会抛 OSError。以前 9 处全是裸调用，
        抛出去只在控制台留个堆栈，界面上什么都不说——用户改完一路用着都挺好，重启一看
        设置全回去了，只会以为「这软件记不住事」。所以在这里统一兜住并吭一声。
        """
        try:
            config.save(self.cfg)
            return True
        except OSError as e:
            if not quiet:
                self._note(f"配置没写进去（{e.strerror or e}），这次改动只在本次运行有效", hold=0)
            return False

    def _clear_note(self, seq: int = 0) -> None:
        if seq and seq != getattr(self, "_note_seq", 0):
            return                      # 期间来了新消息，这条定时器作废
        self.composer_hint.clear()
        self.composer_hint.hide()
        self._note_sticky = False

    def _on_think_changed(self, idx: int) -> None:
        key = self.think_box.itemData(idx) or "off"
        v = True if key == "on" else (False if key == "off" else "auto")
        self.cfg.setdefault("ui", {})["thinking"] = v
        self._save_cfg()
        self.ctl.sync_cfg(self.cfg)
        act = self._active()
        # 本机引擎走模板变量（chat_template_kwargs），是认这个开关的；
        # 云端要看服务商自己支不支持（DeepSeek 一系认 thinking 字段）。
        supported = self._is_local(act) or bool(act.get("thinking"))
        if not supported:
            self._note(f"{act['label']} 不认思考开关，这一档对它无效")
        elif key == "auto":
            self._note("思考交给模型自己决定")
        elif key == "on":
            self._note("思考开 · 推理过程显示在回复上方")
        else:
            # 「关」以前是直接清空提示，等于什么都没说。
            # 而这条恰恰最需要回执：用户点完要确认一下它真的关了。
            self._note("思考关 · 直接给结论")

    def _pick_model(self, name: str) -> None:
        """只换模型名，不动进程——换完立刻生效。"""
        act = self._active()
        if not name or name == act["model"]:
            return
        self.cfg.setdefault("providers", {}).setdefault(act["name"], {})["model"] = name
        applied = self._after_switch()
        self._save_cfg()
        ctx_k = int((self.cfg.get("context") or {}).get("max_tokens", 0)) // 1000
        shown = config.short_model(name)
        if not config.model_caps(self.cfg).get("tools"):
            self._note(f"已切到 {shown} · 它不能调工具，只能纯对话")
        elif applied:
            self._note(f"已切到 {shown} · 窗口 {ctx_k}K")
        else:
            self._note(f"已切到 {shown}（这档没记过窗口，仍按 {ctx_k}K 算）")
        self._sync_bar()
        self._refresh_status()

    def _after_switch(self) -> bool:
        """换了服务商或模型：套用那档窗口，并把估算比例换成它自己那一份。

        返回有没有套到专门的窗口（没记过就沿用全局值）。
        """
        p = self._active()
        applied = config.apply_model_ctx(self.cfg, p["name"], p["model"])
        self.ctl.sync_runtime_cfg(self.cfg, p)
        # 工具开关是按服务商分档存的，换了模型就得重新认一遍这档的清单。
        # 不重配的话，界面上说的和模型真能拿到的手里是两套账。
        tools.configure(self.cfg)
        return applied

    def _on_access_changed(self, idx: int) -> None:
        key = self.access_box.itemData(idx) or "standard"
        self.cfg["access"] = key
        self._save_cfg()
        tools.configure(self.cfg)       # 立刻生效，不用重启
        self.ctl.sync_cfg(self.cfg)
        self._note(f"权限已切到「{self.access_box.currentText()}」")
        self._refresh_status()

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

    # ---------- 右栏：一场两用（进度 ⇄ 预览） ----------

    def _sync_plan_badge(self) -> None:
        """底栏角标 + 进度页那行「上次看的」，一起按当前页刷。

        角标 = 「进度被预览挤走了，点这儿回去」；带数写 `▤ 1/3`，没计划写 `▤ 进度`
        （进度页里还有定时任务和流程，门不能因为没计划就不存在）。
        「上次看的」= 反方向的门：产物卡滚出屏幕之后，就靠它回预览。
        """
        # 收尾阶段排到队的这一枪（定时器/信号）会碰上「控件已随窗口拆掉」，
        # 那时不出声地跳过就行——它不是错误，是窗口关了。
        try:
            on_preview = self.right_stack.currentWidget() is self.preview
            p = self.plan.progress_text()
            self.plan_badge.setText(f"▤ {p}" if p else "▤ 进度")
            self.plan_badge.setVisible(on_preview)

            name = self.preview.title.text() if self.preview.path else ""
            self.last_seen.setText(f"上次看的：{name} ›")
            self.last_seen.setVisible(bool(name) and not on_preview)
        except RuntimeError:
            return

    def _show_progress(self, manual: bool = True) -> None:
        """右栏切回进度。manual=用户自己点的（角标 / ✕）。

        顺手收声：预览被换下去了还在响，人第一反应是「关不掉」。
        """
        self.preview.stop_media()
        self.right_stack.setCurrentWidget(self.progress_page)
        self._sync_plan_badge()
        if manual:
            # 他明说了要看进度，这一轮后面的产物就别再把画面抢走
            self._preview_pinned = True

    def _back_to_preview(self) -> None:
        """「上次看的」那行：回到还记着的那一件，不重新加载。

        （音视频是例外：回进度页时收了声、断了源，这儿得重新装上。）
        """
        if not self.preview.path:
            return
        self.preview.resume_media()
        self.right_stack.setCurrentWidget(self.preview)
        self._sync_plan_badge()
        self.preview.setFocus()

    def _preview_artifact(self, path: str, name: str = "", size: int = 0,
                          kind: str = "", auto: bool = False) -> None:
        """把一件东西放进右栏主位。

        auto=True 表示是系统自己切的（工具刚出了个文件），这时要尊重两件事：
        他这一轮手动切回过进度（不再抢）、以及右栏被拖成 0 宽（得先给它让出地儿）。
        """
        if not path:
            return
        if auto and self._preview_pinned:
            return
        self.preview.show_artifact(path, name, int(size or 0), kind)
        self.right_stack.setCurrentWidget(self.preview)
        self._sync_plan_badge()
        if auto:
            self._widen_right()

    def _widen_right(self) -> None:
        """右栏被拖没了的时候，出制品要能自己长回来——否则预览开了也看不见。

        只补到 380（默认宽），不多占：他之前拖窄是有理由的。
        补宽这件事**不**记进配置：那是这一下被抢着用，不是他的选择。
        """
        try:
            sizes = self.split.sizes()
        except RuntimeError:
            return
        if len(sizes) < 3 or sizes[2] >= 200:
            return
        sizes[2] = RIGHT_W
        sizes[1] = max(320, sizes[1] - RIGHT_W)
        self.split.setSizes(sizes)

    def _remember_width(self) -> None:
        """把右栏当前宽度记进配置（拖动停 400ms 后、以及关窗时）。

        只记右栏那一格：左栏导航和中间对话的分配由 Qt 按伸缩比自己算，
        记下来反而会在换分辨率后错位。
        0 也记——「我把右栏收了」是个决定，下次开就该还是收着的。
        """
        try:
            sizes = self.split.sizes()
        except RuntimeError:               # 窗口已经在拆了（关窗时会把兜底调用留在这）
            return
        if len(sizes) < 3:
            return
        w = max(0, min(MAX_W, int(sizes[2])))
        ui = self.cfg.setdefault("ui", {})
        if ui.get("right_width") == w:
            return
        ui["right_width"] = w
        self._save_cfg(quiet=True)      # 只记个宽度，写不进去不值得弹框

    def _reset_right_width(self) -> None:
        """双击把手：右栏回到默认 380，收着的时候顺手把它拉出来。

        这算他的动作（双击是有意的），所以**要**记进配置——
        下次开窗就该是他刚摆好的这个样子。
        """
        try:
            sizes = self.split.sizes()
        except RuntimeError:
            return
        if len(sizes) < 3:
            return
        delta = RIGHT_W - sizes[2]
        sizes[2] = RIGHT_W
        sizes[1] = max(MIN_CENTER_W, sizes[1] - delta)
        self.split.setSizes(sizes)
        self._remember_width()

    def eventFilter(self, obj, event) -> bool:
        """只管一件事：双击右栏那根把手，宽度回默认。"""
        if obj is getattr(self, "_right_handle", None) and \
                event.type() == QEvent.MouseButtonDblClick:
            self._reset_right_width()
            return True
        return super().eventFilter(obj, event)

    def _fit_plan_view(self) -> None:
        """计划这块收到刚好放得下：短计划不留一屏空白，长计划封顶 150 自己滚。

        原来固定给 2/5 高度，三步的计划底下空着一大块——空的地方没人看，
        有内容的地方（任务/流程）反倒被挤到看不见。

        量身高必须等下一轮事件循环：set_steps 常发生在窗口还没显示的时候，
        那时 viewport 宽度是 0，带换行的 QLabel 会按「极窄」算出一个很高的
        身高，量出来比真实需要高一倍（真机截图里就是一大块空白）。
        """
        QTimer.singleShot(0, self._apply_plan_fit)

    def _apply_plan_fit(self) -> None:
        try:
            avail = self.plan_view.viewport().width()
        except RuntimeError:          # 窗口已经关了，排到队的这一枪不用打
            return
        if avail <= 0:
            return
        # 量身高得按「当前实际宽度」算：QLabel 一换行就多一行，sizeHint 给的
        # 是它在最窄宽度下的身高，比真实需要高一大截（之前那一大块空白就是它）。
        lay = self.plan.layout()
        w = self.plan.width() or avail
        hint = lay.heightForWidth(w) if lay is not None else 0
        if hint <= 0:
            hint = self.plan.sizeHint().height()
        h = max(30, min(hint + 6, 150))
        if self.plan_view.height() != h:
            self.plan_view.setFixedHeight(h)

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
        # 模型名、本地还是云端已经在顶栏了，这一行不再重复第二遍
        self.status.setText(
            f"{tools.WORK_DIR}{acc} · 可用工具 {usable}{no_tools}{extra}")
        self._update_info()
        self._sync_topbar()

    def _update_info(self) -> None:
        if not hasattr(self, "info"):
            return
        p = self._active()
        caps = config.model_caps(self.cfg)
        u = self.ctl.session.usage or {}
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
            "消息": f"{len(self.ctl.session_messages())} 条",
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
        self._push_notification(kind, title, body)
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
        self.progress_panel.set_badge(f"{on} 开" if items else "")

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
        self._open_settings()

    def _mcp_manage(self):
        """左栏「插头」直达：开设置并跳到插头页（tab 2）。"""
        self._open_settings(tab=2)

    def _open_settings(self, tab: int | None = None):
        dlg = SettingsDialog(self.cfg, self,
                             on_tool_toggle=self._on_tool_toggle,
                             on_tool_bulk=self._on_tools_bulk)
        if tab is not None:
            dlg.tabs.setCurrentIndex(tab)
        if dlg.exec() == QDialog.Accepted:
            self.cfg.update(dlg.values())
            self._save_cfg()
            self.apply_config(self.cfg)
            self.ctl.sync_cfg(self.cfg)
            self._after_switch()            # 套窗口 + 估算比例按新模型重取
            self._refresh_status()
            if getattr(dlg, "mcp_changed", False):   # 插头清单动过才重连，省得白拉进程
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
        self._save_cfg()
        tools.configure(self.cfg)
        self._refresh_status()

    def _on_tools_bulk(self, disabled) -> None:
        """全开 / 全关：一次写盘。

        走单个 _on_tool_toggle 会写四十多次 config.json——机械盘上能卡半秒，
        而且每写一次都要重新 configure 一遍。
        """
        config.set_tool_switch(self.cfg, set(disabled))
        self._save_cfg()
        tools.configure(self.cfg)
        self._refresh_status()

    # ---------- 会话 ----------

    def _busy(self) -> bool:
        return ((self.worker and self.worker.isRunning())
                or (self.auto_worker and self.auto_worker.isRunning()))

    def _reset_view(self) -> None:
        self.chat.reset()
        self.plan.clear()
        self.progress_panel.set_badge("")
        self._reset_preview()
        self._reset_input_drafts()
        self._ctx = {}

    def _reset_input_drafts(self) -> None:
        """换场时清掉还没发出去的东西：输入草稿、待发附件、控制条提示。

        附件是看得见的待发物，跨会话挂着会被当成这场要发的；半截指令留在
        输入框，下次点发送容易误触发带副作用的工具。文字草稿不跨场保留。
        """
        self._atts = []
        self._render_atts()
        self.input.clear()
        self._clear_note()

    def _reset_preview(self) -> None:
        """右栏回默认态：显示进度、预览清空、这一轮的让位记录也归零。

        会话换了就得清预览：右栏挂着的还是上一场对话的文件，看着像它属于这一场。
        """
        self.preview.path = ""
        self.preview.title.setText("")
        self.preview.info.setText("")
        self._preview_pinned = False
        self._show_progress(manual=False)
        self._sync_plan_badge()

    def _save_session(self) -> None:
        s = self.ctl.session
        if s.is_empty and not s.title:
            return
        try:
            store.save(s)
            self._touch_meta()
        except Exception as e:
            print(f"[会话保存失败] {e}")

    def _touch_meta(self) -> None:
        s = self.ctl.session
        meta = next((m for m in self._metas if m["id"] == s.id), None)
        if meta is None:
            meta = {"id": s.id}
            self._metas.append(meta)
        meta["title"] = s.title or s.make_title()
        meta["updated"] = s.updated
        meta["count"] = len(s.messages)
        self._metas.sort(key=lambda m: m["updated"], reverse=True)

    def _refresh_sidebar(self) -> None:
        s = self.ctl.session
        metas = list(self._metas)
        if s.is_empty and not any(m["id"] == s.id for m in metas):
            metas.insert(0, {"id": s.id, "title": "新会话",
                             "updated": s.updated, "count": 0})
        self.sidebar.set_sessions(metas, s.id)

    def _new_session(self):
        if self._busy():
            return
        self._save_session()
        self.ctl.new_session()
        self._reset_view()
        self._refresh_sidebar()
        self._refresh_status()

    # ---------- 自治长程任务 ----------

    def _start_autonomous(self):
        """左侧入口：开一个独立自治会话，自动规划→验收→回炉直到收工。"""
        if self._busy():
            return
        goal, ok = QInputDialog.getMultiLineText(
            self, "自治任务", "你想让它独立完成什么目标？",
            "", )
        goal = (goal or "").strip()
        if not ok or not goal:
            return

        self._save_session()
        sess = Session()
        sess.mode = "autonomous"
        self.ctl.load_session(sess)
        self._last_error = ""

        rt = self.ctl.start_autonomous(goal, sess.id)
        self.auto_worker = AutonomousWorker(rt, self)
        rt.emit = self.auto_worker.event.emit
        self.auto_worker.event.connect(self._on_event)
        self.auto_worker.finished_task.connect(self._on_auto_finished)

        self.auto_worker.start()

        self._reset_view()
        self.auto_panel_box.show()
        self.auto_panel_box.set_expanded(True)
        self.auto_panel.update_task(self.ctl.runtime_task())
        self._refresh_sidebar()
        self._refresh_status()
        self.status.setText("自治任务已启动 · 规划中")

    def _ask_acceptance(self) -> None:
        """规划结束、等用户确认验收标准。确认后沿用，回炉不放宽。"""
        if not self.ctl.runtime:
            return
        cmd, ok = QInputDialog.getMultiLineText(
            self, "确认验收标准",
            "这条命令在工作目录跑通、收集到本轮测试且全绿，才算完成（可改）。"
            "后续回炉沿用同一套，不放宽。",
            "python -m pytest -q")
        cmd = (cmd or "").strip()
        if not ok or not cmd:
            # 取消：不硬跑，拦在这一步交人
            self.ctl.stop_autonomous()
            return
        acceptance = [{"kind": "tests", "cmd": cmd, "expect": "",
                       "timeout": 120, "note": "用户确认的验收命令"}]
        self.ctl.confirm_acceptance(acceptance)
        self.auto_panel.update_task(self.ctl.runtime_task())
        # 确认后重启线程跑执行轮
        if self.auto_worker and not self.auto_worker.isRunning():
            self.auto_worker.start()

    def _on_auto_finished(self, tid: str) -> None:
        task = self.ctl.runtime_task()
        if not task:
            return
        self.auto_panel.update_task(task)
        self._save_session()
        self._refresh_sidebar()
        self._refresh_status()
        if task["state"] in auto_task.TERMINAL:
            self._set_busy_ui(False)
            self.status.setText(f"自治任务 · {task['state']}")
            self._push_notification("auto", "自治任务结束",
                                    task.get("result", {}).get("summary") or task["state"])

    def _switch_session(self, sid: str) -> None:
        if self._busy() or not sid or sid == self.ctl.session_id():
            return
        self._save_session()
        try:
            s = store.load(sid)
        except Exception as e:
            self.chat.append_error(f"会话载入失败：{e}")
            return
        self.ctl.load_session(s)
        self.chat.render_history(s.messages)
        self.plan.clear()
        self.progress_panel.set_badge("")
        self._reset_preview()
        self._reset_input_drafts()
        self._ctx = {}
        self._refresh_sidebar()
        self._refresh_status()

    def _delete_session(self, sid: str) -> None:
        if self._busy() or not sid:
            return
        meta = next((m for m in self._metas if m["id"] == sid), None)
        title = meta["title"] if meta else sid

        # 这一场生成的东西：只认 data\artifacts\<会话id> 这个目录本身。
        # 规则简单到不会误伤——目录是这场专用的，里面的一律跟着走；
        # 目录外面（工作区、桌面\已处理、另存出去的那份）一个都不碰。
        folder = artifacts.dir_of(sid)
        n, total = artifacts.size_of(folder)

        msg = f"删除「{title}」？\n记录文件会一起删掉，不能撤回。"
        if n:
            msg += (f"\n\n这会真删掉 {n} 个产物（共 {_human_size(total)}）。\n"
                    "另存出去的那份是你的，不会动；你自己放在别处的文件也不动。")
        ok = QMessageBox.question(
            self, "删除会话", msg,
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
        )
        if ok != QMessageBox.Yes:
            return

        store.delete(sid)
        if n:
            artifacts.drop_dir(folder)        # 整块清掉，没记进会话的零碎也不留
        self._metas = [m for m in self._metas if m["id"] != sid]
        if sid == self.ctl.session_id():
            self.ctl.new_session()   # 先换内存，免得又被存回去
            self._reset_view()
        self._refresh_sidebar()
        self._refresh_status()

    def closeEvent(self, event) -> None:
        # 托盘驻留：不是从托盘菜单点「退出」，就只藏窗口不退出——后台任务继续跑、
        # 还能弹托盘气泡。真退出走 _quit_app（置 _quitting）再到这里。
        if not getattr(self, "_quitting", False) and getattr(self, "tray", None):
            event.ignore()
            self.hide()
            return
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
        self._save_session()
        if getattr(self, "tray", None):
            self.tray.hide()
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
        # 复制文件地址粘贴进来的图片路径，在这里抽成附件；抽不走的留在正文
        text, path_atts = attach.extract_attached(text)
        if not text and not self._atts and not path_atts:  # 光贴一张图不发字也算数
            return

        # 云端没 Key：干脆不发。发出去就是 401，白烧一轮上下文，屏幕上还留
        # 一条"我说了它没答"的残局。输入框原样留着，填完 Key 回来直接按发送。
        act = self._active()
        if not self._is_local(act) and not str(act.get("api_key") or "").strip():
            self._note(f"{act['label']} 还没填 API Key · 文字先给你留着，填完直接发")
            self._settings()
            return

        self._probe_served()                 # 开工前对一次账：8686 上现在是谁

        self.input.clear()
        atts = list(self._atts) + path_atts
        self._atts = []
        self._render_atts()
        self._send_text(text, atts)

    def _send_text(self, text: str, images: list = None) -> None:
        self.chat.append_user(text, images)

        # 新一轮开始：右栏的让位重新交给系统决定（上一轮他手动回进度的记性到此为止）
        self._preview_pinned = False
        # 上一轮的错别带到这一轮的状态灯：报错收尾没发结束事件，错误标记会留着
        self._last_error = ""
        self.ctl.send(text, images)
        self._save_session()        # 先落盘，模型那边挂了提问也不丢
        self._spawn_worker()

    def _spawn_worker(self) -> None:
        """起一个执行线程跑 agent.run()。发新消息和断点续跑共用这一段。"""
        self.worker = AgentWorker(self.agent, self)
        self.agent.emit = self.worker.event.emit
        self.worker.event.connect(self._on_event)
        self.worker.finished.connect(self._on_finished)
        self.worker.start()

        self._set_busy_ui(True)

    def _on_run_btn(self) -> None:
        """一颗按钮两种意思：空闲是「发送」，跑起来是「停止」。

        拆成两个常驻按钮，等于一半时间摆着个灰的，还白占输入框右边。
        """
        if self._busy():
            self._stop()
        else:
            self._send()

    def _set_busy_ui(self, on: bool) -> None:
        """「在跑」这件事只在这一处改：按钮文字/颜色、顶栏的停止按钮。"""
        if not hasattr(self, "run_btn"):
            return
        self.run_btn.setText("停止" if on else "发送")
        self.run_btn.setProperty("mode", "stop" if on else "send")
        self.run_btn.style().unpolish(self.run_btn)
        self.run_btn.style().polish(self.run_btn)
        if hasattr(self, "topbar"):
            self.topbar.set_busy(on)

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
        rec = journal.load(self.ctl.session_id())
        if not journal.usable(rec, self.ctl.session):
            journal.clear(self.ctl.session_id())     # 对不上就扔掉，别拿旧账套新问题
            return

        log(f"开机接上断点：{journal.summary(rec)}")
        # 提示由 agent 那边发（NOTE 事件），它还会同时记进会话；
        # 这里不再自己加一条，免得屏幕上出现两行一模一样的话
        self._spawn_worker()

    def _cut_from_user(self, text: str):
        """把这个用户回合（含之后的回复）从会话里砍掉，返回 (位置, 那轮的图)。"""
        msgs = self.ctl.session_messages()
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
        self.chat.render_history(self.ctl.session_messages())
        self._refresh_sidebar()
        self._send_text(text, imgs)       # 重走一遍，等于是"再问一次"
        self._render_atts()

    def _edit(self, text: str) -> None:
        if self._busy() or not text:
            return
        i, imgs = self._cut_from_user(text)
        if i < 0:
            return
        self.chat.render_history(self.ctl.session_messages())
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
        self.ctl.stop()
        self.status.setText("正在停止…")

    def _on_finished(self):
        self._set_busy_ui(False)
        # 云端那个灯只能报「上次调用的结果」，所以收工这一刻要记下来
        why = getattr(self, "_last_error", "")
        self._last_call = (not why, time.strftime("%H:%M"), why)
        if hasattr(self, "topbar"):
            self.topbar.set_step("")
            self._sync_topbar()

    # ---------- 事件分发 ----------

    def _on_event(self, ev: dict):
        t = ev.get("type")

        if t == events.TASK_PHASE:
            if self.ctl.runtime:
                self.auto_panel.update_task(self.ctl.runtime_task())
            note = ev.get("note", "")
            self.status.setText(note or f"自治 · {ev.get('state', '')}")
            if ev.get("state") == auto_task.AWAITING:
                self._ask_acceptance()
            return

        if t == events.ACCEPTANCE:
            if self.ctl.runtime:
                self.auto_panel.update_task(self.ctl.runtime_task())
            return

        if t == events.GUARD:
            self.status.setText(f"护栏 · {ev.get('note', '')}")
            return

        if t == events.TASK_DONE:
            if self.ctl.runtime:
                self.auto_panel.update_task(self.ctl.runtime_task())
            return

        if t == events.APPROVAL:
            self.status.setText(f"等你确认 · {ev.get('name', '')}")
            self._ask_approval(ev)
            return

        if t == events.GRANT:
            self._ask_grant(ev)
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
            self.progress_panel.set_badge(self.plan.progress_text())
            if not self.progress_panel.is_expanded():
                self.progress_panel.set_expanded(True)     # 有计划就摊开，别让用户去点
            self.status.setText("计划已更新")
            return

        if t == events.STATUS:
            self.status.setText(ev["text"])
            self._show_step(ev["text"])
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
            self.chat.append_step(ev["name"], ev.get("args") or {}, ev["call_id"])
        elif t == events.PROGRESS:
            # 工具中途的进度（下载百分比、传了多少）。只占状态栏，不进对话：
            # 模型看不到这一路，人看得见——这就是它的全部用途。
            txt = ev.get("text") or "进行中…"
            self.status.setText(txt)
            self._show_step(txt)
        elif t == events.TOOL_RESULT:
            # 回执直接交给时间线那一步：点开它就该看见真返回，不再有第二个面板
            self.chat.finish_step(ev["call_id"], ev.get("ok", False),
                                  ev.get("elapsed", 0.0), ev.get("output", ""))
        elif t == events.ARTIFACT:
            # 文件真的落盘了：对话流里出一张能点的卡，别让人去文件夹里翻
            self.chat.append_artifact(ev.get("path", ""), ev.get("name", ""),
                                      int(ev.get("size") or 0),
                                      ev.get("kind", ""))
            # 顺手在右栏放大（第七十七刀）。这是「让位」的全部含义：
            # 干活的时候右栏是进度；一旦真出了东西，进度收进角标，画面给它。
            self._preview_artifact(ev.get("path", ""), ev.get("name", ""),
                                   int(ev.get("size") or 0),
                                   ev.get("kind", ""), auto=True)
        elif t == events.DONE:
            self.chat.close_message()
            self.chat.finish_questions()
            self._save_session()
            self._refresh_sidebar()
            self._refresh_status()
            self.status.setText(f"结束 · {ev.get('reason', '')}")
            self._last_error = ""
            self._show_step("")
        elif t == events.ERROR:
            msg = ev.get("message", "")
            self._last_error = msg
            self.chat.append_error(msg)
            self.chat.finish_questions()
            self._save_session()
            self._refresh_sidebar()
            self.status.setText("出错了")
            self._show_step("出错了 · 详情在对话里")

    def _ask_approval(self, ev: dict) -> None:
        """危险操作的人工闸门：模态弹窗，工作线程在那边等结果。"""
        name = ev.get("name", "?")
        dlg = build_approval(self, name, ev.get("args") or {})
        dlg.exec()
        self.ctl.resolve_approval(ev.get("call_id", ""), dlg.allowed)
        print(f"[审批] {name} {'允许' if dlg.allowed else '拒绝'}")

    def _on_answer(self, call_id: str, picks: list) -> None:
        """用户在提问卡片上选完了，叫醒还在等的执行线程。"""
        self.ctl.resolve_answer(call_id, picks)
        self.status.setText("已提交你的选择：" + "、".join(picks))

    def _ask_grant(self, ev: dict) -> None:
        """目录授权确认：复用审批弹窗样式，问是否放行该目录。"""
        action = ev.get("action", "grant")
        path = ev.get("path", "")
        verb = "放行" if action == "grant" else "移除"
        name = f"目录授权 · {verb}"
        dlg = build_approval(self, name, {"path": path, "action": action})
        dlg.exec()
        self.ctl.resolve_grant(ev.get("call_id", ""), dlg.allowed)
        print(f"[授权] {action} {path} {'允许' if dlg.allowed else '拒绝'}")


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

