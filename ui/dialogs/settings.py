"""设置对话框：服务商切换 / 新建 / 删除 + 各自参数 + 工作目录 + 危险开关。

服务商是数据驱动的——providers 里有几项，下拉就有几项；
新建走预设模板（地址、常用模型、认不认 thinking 都填好），不用手改配置文件。
"""
import copy
import json
import urllib.request
from pathlib import Path

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox,
    QDoubleSpinBox, QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
    QMessageBox, QPlainTextEdit, QProgressDialog, QPushButton, QSpinBox,
    QTabWidget, QVBoxLayout, QWidget,
)

from core import config, discover
from core.client import LLMClient
from ui.dialogs.mcp_manage import McpDialog
from ui.dialogs.new_provider import NewProviderDialog
from ui.panels.storage import StoragePanel
from ui.panels.tool_settings import ToolSettingsPanel


def _is_download_dir(p) -> bool:
    """data\\downloads 是内部例外目录（浏览器下完东西得读得到），
    不该摆进界面让用户以为是自己加的。"""
    try:
        return Path(str(p)).resolve() == (config.DATA_DIR / "downloads").resolve()
    except (OSError, ValueError):
        return False


# 正在跑的探针。QThread 还活着的时候对象被回收，进程会直接崩，
# 所以拿一个模块级集合钉住，跑完（finished）再放手。
_PROBING = set()


class _Probe(QThread):
    """后台敲一下 /models。

    放主线程的话，地址不可达（防火墙丢包、模型还在加载）时整个窗口要僵到超时（10 秒），
    Windows 上直接显示「未响应」——只是问一句通不通，不该把界面钉住。
    """

    done = Signal(bool, object)          # (连通?, 模型名列表 或 错误话)

    def __init__(self, url: str, key: str, parent=None):
        super().__init__(parent)
        self._url = url
        self._key = key

    def run(self) -> None:                                  # noqa: D401
        try:
            req = urllib.request.Request(
                self._url, headers={"Authorization": f"Bearer {self._key}"})
            # 本机端点直连绕代理；外部端点走默认代理。
            from core import httpopener  # noqa: E402
            with httpopener.open(self._url, req, 10) as r:
                data = json.loads(r.read().decode("utf-8", "replace"))
            self.done.emit(True, [m.get("id", "?") for m in (data.get("data") or [])])
        except Exception as e:                              # noqa: BLE001
            self.done.emit(False, str(e) or type(e).__name__)


def _collect_models(combo: QComboBox, current: str) -> list:
    """候选模型 = 当前填的 + 下拉里列过的，去重保序（当前那个排第一）。

    下拉里显示的是短名（llama.cpp 的 id 是整条 gguf 路径），
    所以真值要问 itemData，不能拿显示文字当模型名存下来。
    """
    out = []
    for m in [current] + [combo.itemData(i) or combo.itemText(i)
                          for i in range(combo.count())]:
        m = (m or "").strip()
        if m and m not in out:
            out.append(m)
    return out[:40]


class SettingsDialog(QDialog):
    def __init__(self, cfg: dict, parent=None, on_tool_toggle=None,
                 on_tool_bulk=None):
        super().__init__(parent)
        self.setWindowTitle("设置")
        self.setMinimumWidth(820)
        self.setMinimumHeight(600)
        self.cfg = copy.deepcopy(cfg)
        self._loading = False
        self._on_tool_toggle = on_tool_toggle
        self._on_tool_bulk = on_tool_bulk

        self.tabs = QTabWidget(self)
        page_model = QWidget()
        form = QFormLayout(page_model)

        # --- 服务商 ---
        self.combo = QComboBox()
        self._fill_combo(self.cfg.get("provider"))
        self.combo.currentIndexChanged.connect(self._on_provider_changed)

        add = QPushButton("＋")
        add.setObjectName("tiny")
        add.setFixedWidth(30)
        add.setToolTip("新建一个服务商（OpenAI / Ollama / 自定义…）")
        add.clicked.connect(self._new_provider)

        rm = QPushButton("－")
        rm.setObjectName("tiny")
        rm.setFixedWidth(30)
        rm.setToolTip("删掉当前这个服务商")
        rm.clicked.connect(self._del_provider)

        prow = QHBoxLayout()
        prow.setContentsMargins(0, 0, 0, 0)
        prow.setSpacing(6)
        prow.addWidget(self.combo, 1)
        prow.addWidget(add)
        prow.addWidget(rm)
        pwrap = QWidget()
        pwrap.setLayout(prow)
        form.addRow("服务商", pwrap)

        self.base = QLineEdit()
        self.model = QComboBox()
        self.model.setEditable(True)          # 既能选，也能直接敲一个新模型名
        self.model.setInsertPolicy(QComboBox.NoInsert)
        self.model.setToolTip("这家下面常用的模型。可以直接输入新的模型名，保存后进候选列表")
        self.model.currentTextChanged.connect(self._on_model_text)
        self.key = QLineEdit()
        self.key.setEchoMode(QLineEdit.Password)
        self.key.setPlaceholderText("留空则读环境变量，如 DEEPSEEK_API_KEY")

        self.temp = QDoubleSpinBox()
        self.temp.setRange(0.0, 2.0)
        self.temp.setSingleStep(0.1)

        self.timeout = QSpinBox()
        self.timeout.setRange(10, 1800)
        self.timeout.setSuffix(" 秒")

        form.addRow("接口地址", self.base)
        form.addRow("模型名", self.model)
        form.addRow("API Key", self.key)
        form.addRow("温度", self.temp)
        form.addRow("超时", self.timeout)

        # --- 能力：按模型记，不支持就别让它假装能 ---
        self.cap_tools = QCheckBox("支持工具调用（function calling）")
        self.cap_tools.setToolTip(
            "不支持就别勾。这类模型不会真的返回 tool_calls，却会用文字描述"
            "「我看了目录/我删了文件」，比报错更难查")
        self.cap_json = QCheckBox("支持 JSON 模式")
        self.cap_json.setToolTip("response_format=json_object；很多本地服务商不认")
        self.cap_vision = QCheckBox("能看图（vision）")
        self.cap_vision.setToolTip("能接收图片输入；纯文本模型塞图进去多半直接报错")

        capbox = QWidget()
        cv = QVBoxLayout(capbox)
        cv.setContentsMargins(0, 0, 0, 0)
        cv.setSpacing(4)
        for w in (self.cap_tools, self.cap_json, self.cap_vision):
            cv.addWidget(w)
        form.addRow("能力", capbox)

        self.cap_hint = QLabel("按模型记。不确定「支持工具调用」就点下面「探测」，让它自己证明一下。")
        self.cap_hint.setObjectName("muted")
        self.cap_hint.setWordWrap(True)
        form.addRow("", self.cap_hint)

        # --- 可访问目录：第一行是主目录，后面几行跟它一样能读写 ---
        roots = [str(self.cfg.get("work_dir") or "")]
        roots += [str(x) for x in (self.cfg.get("extra_roots") or [])
                  if not _is_download_dir(x)]
        self.roots = QPlainTextEdit("\n".join(r for r in roots if r))
        self.roots.setFixedHeight(92)
        self.roots.setPlaceholderText(
            "第一行：主目录（文件工具的相对路径按它算）\n"
            r"后面几行：额外放行，比如 C:\Users\你\Desktop")
        self.roots.setToolTip(
            "第一行就是工作目录：相对路径、run_shell 的当前目录都按它算。\n"
            "后面几行是额外放行，读、写、列目录都认。\n"
            "「完全」权限只管能不能做，不管能碰哪儿——读不到桌面，就在这里加一行")
        add_root = QPushButton("加目录…")
        add_root.setObjectName("ghost")
        add_root.setToolTip("往列表末尾追加一个目录（不覆盖已有的）")
        add_root.clicked.connect(self._pick_extra)
        set_main = QPushButton("换主目录…")
        set_main.setObjectName("ghost")
        set_main.setToolTip("把第一行（主目录）换成别的；后面的行不动")
        set_main.clicked.connect(self._pick_dir)
        rbtns = QVBoxLayout()
        rbtns.setContentsMargins(0, 0, 0, 0)
        rbtns.setSpacing(4)
        rbtns.addWidget(add_root)
        rbtns.addWidget(set_main)
        rbtns.addStretch(1)
        rrow = QHBoxLayout()
        rrow.setContentsMargins(0, 0, 0, 0)
        rrow.setSpacing(6)
        rrow.addWidget(self.roots, 1)
        rrow.addLayout(rbtns, 0)
        rwrap = QWidget()
        rwrap.setLayout(rrow)

        roots_hint = QLabel("第一行是主目录；加进来的目录读、写、列目录都认。"
                            "「完全」权限管能不能做，不管能碰哪儿。")
        roots_hint.setObjectName("muted")
        roots_hint.setWordWrap(True)

        self.max_steps = QSpinBox()
        self.max_steps.setRange(1, 30)
        self.max_steps.setValue(int(self.cfg.get("max_steps", 8)))

        self.shell = QCheckBox("允许 run_shell（在可访问目录里执行 PowerShell）")
        self.shell.setChecked(bool(self.cfg.get("enable_shell")))
        self.shell.setToolTip(
            "开了它，模型才看得见 run_shell 这个工具。\n"
            "标准档下每次执行都会问你；完全档直接跑")

        notify = self.cfg.get("notify") or {}
        self.notify_tray = QCheckBox("后台任务弹托盘气泡")
        self.notify_tray.setChecked(bool(notify.get("tray", True)))
        self.notify_sound = QCheckBox("后台任务提示音")
        self.notify_sound.setChecked(bool(notify.get("sound", True)))
        self.notify_sound.setToolTip("跑完 / 失败 / 盯出结论时响一声；不想被叮就关掉")

        self.speak_rate = QComboBox()
        for key, label in (("slow", "慢"), ("normal", "正常"), ("fast", "快")):
            self.speak_rate.addItem(label, key)
        _voice = self.cfg.get("voice") or {}
        self.speak_rate.setCurrentIndex(
            max(0, self.speak_rate.findData(_voice.get("rate", "normal"))))
        self.speak_rate.setToolTip("朗读回复时的语速；只影响桌面端朗读，不影响配音合成")

        ctx = self.cfg.get("context") or {}
        self.ctx_max = QSpinBox()
        self.ctx_max.setRange(8, 512)
        self.ctx_max.setSuffix(" K")
        self.ctx_max.setValue(int(ctx.get("max_tokens", 60000)) // 1000)
        self.ctx_max.setToolTip("模型窗口有多大就填多大：DeepSeek 64K，本地 Qwen 看你启动参数。\n"
                                "这个数按模型记，切到别的模型会换成它自己的")

        self.ctx_reserve = QSpinBox()
        self.ctx_reserve.setRange(1, 64)
        self.ctx_reserve.setSuffix(" K")
        self.ctx_reserve.setValue(int(ctx.get("reserve", 8000)) // 1000)
        self.ctx_reserve.setToolTip("留给模型写回复的余量，别把窗口塞满")

        self.ctx_hint = QLabel("")
        self.ctx_hint.setObjectName("muted")
        self.ctx_hint.setWordWrap(True)

        # --- 跨会话记忆：直接决定 system prompt 里放不放历史 ---
        #     按服务商分存，所以提示里写清现在给谁设；不然会以为改的是另一套
        self.mem_mode = QComboBox()
        for key in config.MEMORY_MODES:
            self.mem_mode.addItem(config.MEMORY_MODE_LABELS[key], key)
        idx = self.mem_mode.findData(config.memory_mode(self.cfg))
        self.mem_mode.setCurrentIndex(max(0, idx))
        self.mem_mode.setToolTip(
            "每次开工要不要把 data\\memory.md 的结论、以及最近几个会话的索引\n"
            "自动塞进上下文。关掉只是不自动带，recall / find_sessions 照样查得到。\n"
            "实测：8800 字的前缀冷启动 5.4 秒，之后每一步只补 4 个 token（约 90ms）——\n"
            "贵在前缀第一次建立，不是每轮都重付。所以「嫌慢」多半该关的是别的东西。")

        _mem_prov = ((self.cfg.get("providers") or {}).get(
            self.cfg.get("provider") or "local") or {})
        mem_hint = QLabel(
            f"正在设置「{_mem_prov.get('label') or (self.cfg.get('provider') or 'local')}」"
            f"这一档：{config.MEMORY_MODE_LABELS[config.memory_mode(self.cfg)]}。"
            "换服务商会换成它自己的档。")
        mem_hint.setObjectName("muted")
        mem_hint.setWordWrap(True)

        # --- 额外目录已并进上面的列表，这里只留最大步数往后 ---
        form.addRow("可访问目录", rwrap)
        form.addRow("", roots_hint)
        form.addRow("最大步数", self.max_steps)
        form.addRow("上下文窗口", self.ctx_max)
        form.addRow("预留回复", self.ctx_reserve)
        form.addRow("", self.ctx_hint)
        form.addRow("跨会话记忆", self.mem_mode)
        form.addRow("", mem_hint)
        form.addRow("", self.shell)
        form.addRow("托盘气泡", self.notify_tray)
        form.addRow("提示音", self.notify_sound)
        form.addRow("朗读语速", self.speak_rate)

        # --- 模型页专属的动作：接管 / 探测 / 测试，留在这一页里 ---
        #     放页签外面会在「工具」页也杵着，跟那一页毫无关系
        acts = QHBoxLayout()
        acts.setContentsMargins(0, 0, 0, 0)
        acts.setSpacing(6)

        self.takeover_btn = QPushButton("一键接管")
        self.takeover_btn.setObjectName("ghost")
        self.takeover_btn.setToolTip(
            "拉这个服务商的模型清单、问服务端窗口、实测一次工具调用，\n"
            "然后把模型清单/窗口/能力一次填好——不用一个个手敲")
        self.takeover_btn.clicked.connect(self._takeover)
        acts.addWidget(self.takeover_btn)

        self.probe_btn = QPushButton("探测工具调用")
        self.probe_btn.setObjectName("ghost")
        self.probe_btn.setToolTip(
            "给它一个必须调工具才能回答的问题，看它到底会不会返回 tool_calls。\n"
            "会花一次极小的请求额度")
        self.probe_btn.clicked.connect(self._probe)
        acts.addWidget(self.probe_btn)

        self.test_btn = QPushButton("测试连接")
        self.test_btn.setObjectName("ghost")
        self.test_btn.clicked.connect(self._test)
        acts.addWidget(self.test_btn)
        acts.addStretch(1)
        actwrap = QWidget()
        actwrap.setLayout(acts)
        form.addRow("", actwrap)

        # --- 保存 / 取消：钉在页签下面，三页共用 ---
        btns = QDialogButtonBox(
            QDialogButtonBox.Ok | QDialogButtonBox.Cancel
        )
        btns.accepted.connect(self._ok)
        btns.rejected.connect(self.reject)
        btns.button(QDialogButtonBox.Ok).setText("保存")
        btns.button(QDialogButtonBox.Cancel).setText("取消")

        # --- 工具页：分类在左、卡片在右，拨一下立即生效 ---
        # 标题带上当前这档的名字：开关是按服务商分存的，不写清在给谁设
        # 就会出现「我在云端页关了一堆、其实改的是本地那套」的糊涂账。
        _prov = cfg.get("provider") or "local"
        _label = ((cfg.get("providers") or {}).get(_prov) or {}).get("label") or _prov
        self.tools_page = ToolSettingsPanel(
            on_toggle=on_tool_toggle, on_bulk=on_tool_bulk, provider_label=_label)
        # --- 插头页：一个插头 = 一个外挂进程 = 一组工具 ---
        # 它自己管增删改，保存时机交给下面那排按钮统一管（flush 不过就不许关）
        # 「启动器」那块也在这一页最上面；它要的「切过去」只动上面那个服务商下拉，
        # 点「保存」才真换端点——不在对话框里背后替人切。
        self.plug_page = McpDialog(cfg, self, embed=True,
                                   on_switch=self._launch_switch)
        self.mcp_changed = False
        # --- 存储页：只回答「占了多少、能不能清」，清的是删会话后没人认领的附件 ---
        # 放在最后一页：它是低频维护，不该抢「模型」那页的位置。
        self.storage_page = StoragePanel()
        self.tabs.addTab(page_model, "模型")
        self.tabs.addTab(self.tools_page, "工具")
        self.tabs.addTab(self.plug_page, "插头")
        self.tabs.addTab(self.storage_page, "存储")
        # 标题跟随当前页签：直达「插头」页时，窗口名别还停在「设置」
        self.tabs.currentChanged.connect(self._sync_title)
        self._sync_title()

        outer = QVBoxLayout(self)
        outer.setContentsMargins(12, 12, 12, 12)
        outer.setSpacing(8)
        outer.addWidget(self.tabs, 1)
        outer.addWidget(btns)

        self._load_provider()

    # ---------- 服务商 ----------

    def _sync_title(self, *_):
        """窗口标题随当前页签走：设置 · 模型 / 工具 / 插头 / 存储。"""
        self.setWindowTitle(f"设置 · {self.tabs.tabText(self.tabs.currentIndex())}")

    def _launch_switch(self, name: str) -> bool:
        """启动器那块点「切过去」：只把上面的服务商下拉换过去。

        换完不自动保存——设置页一直的规矩是「点保存才生效」，
        在这儿偷偷存盘等于绕过了用户那一下确认。
        """
        idx = self.combo.findData(name)
        if idx < 0:
            return False
        self.combo.setCurrentIndex(idx)
        return True

    def _ok(self) -> None:
        """保存：先把插头页收摊（校验不过就留在原地），再关窗。"""
        if not self.plug_page.flush():
            return
        # 插头清单真动过才让主窗口重连，只翻一页点保存不该白拉一遍进程
        self.mcp_changed = getattr(self.plug_page, "mcp_changed", False)
        self.accept()

    def _fill_combo(self, select=None) -> None:
        """按 cfg.providers 重建下拉，尽量选回原来那个。"""
        self.combo.blockSignals(True)
        self.combo.clear()
        for name, p in (self.cfg.get("providers") or {}).items():
            self.combo.addItem(p.get("label") or name, name)
        idx = self.combo.findData(select)
        self.combo.setCurrentIndex(max(0, idx))
        self.combo.blockSignals(False)

    def _load_provider(self) -> None:
        name = self.combo.currentData()
        self._loaded = name
        p = (self.cfg.get("providers") or {}).get(name) or {}
        self._loading = True
        self.base.setText(p.get("base_url", ""))
        self.model.clear()
        cur = str(p.get("model", ""))
        for m in [cur] + [x for x in (p.get("models") or []) if x != cur]:
            if m:
                self.model.addItem(config.short_model(m), m)
        self.model.setEditText(config.short_model(cur))
        self.key.setText(p.get("api_key", ""))
        self.temp.setValue(float(p.get("temperature", 0.6)))
        self.timeout.setValue(int(p.get("request_timeout", 600)))
        self._loading = False
        self._fill_ctx(name, cur)
        self._fill_caps(name, cur)

    def _fill_caps(self, name: str, model: str) -> None:
        caps = config.model_caps(self.cfg, name, model)
        self._loading = True
        self.cap_tools.setChecked(bool(caps.get("tools")))
        self.cap_json.setChecked(bool(caps.get("json")))
        self.cap_vision.setChecked(bool(caps.get("vision")))
        self._loading = False

    def _model_value(self) -> str:
        """界面上现在指向哪个模型（全名）。

        选中下拉项时 itemData 里是服务端认的真名，编辑框里显示的是短名；
        用户自己敲了个新名字时 currentText 就不是那个短名了，按敲的算。
        """
        data = self.model.currentData()
        txt = self.model.currentText().strip()
        if data and txt == config.short_model(data):
            return data
        return txt

    def _fill_ctx(self, name: str, model: str) -> None:
        """把这个模型的窗口填到控件里；没记过就先按全局值显示。"""
        self._ctx_model = model
        rec = config.model_ctx(self.cfg, name, model)
        ctx = self.cfg.get("context") or {}
        mx = int(rec.get("max_tokens") or ctx.get("max_tokens") or 60000)
        rs = int(rec.get("reserve") or ctx.get("reserve") or 8000)
        self._loading = True
        self.ctx_max.setValue(max(8, min(512, mx // 1000)))
        self.ctx_reserve.setValue(max(1, min(64, rs // 1000)))
        self._loading = False
        short = config.short_model(model)
        if not model:
            self.ctx_hint.setText("")
        elif rec:
            self.ctx_hint.setText(f"{short}：已按 {mx // 1000}K 记着，改这里会更新这一档")
        else:
            self.ctx_hint.setText(f"{short}：还没记过窗口，暂用全局 {mx // 1000}K；"
                                  "改动会记到它名下")

    def _on_model_text(self, text: str) -> None:
        """在设置里换了模型名：先把刚改的窗口/能力记到上一个模型名下，再换成新那一档。"""
        if self._loading:
            return
        new = self._model_value()
        prev = getattr(self, "_ctx_model", "")
        if prev and prev != new:
            config.set_model_ctx(self.cfg, self.combo.currentData(), prev,
                                 self.ctx_max.value() * 1000,
                                 self.ctx_reserve.value() * 1000)
            config.set_model_caps(self.cfg, self.combo.currentData(), prev, {
                "tools": self.cap_tools.isChecked(),
                "json": self.cap_json.isChecked(),
                "vision": self.cap_vision.isChecked(),
            })
        self._fill_ctx(self.combo.currentData(), new)
        self._fill_caps(self.combo.currentData(), new)

    def _store_provider(self, name=None) -> None:
        """把界面上的字段写回 cfg。切服务商前后、保存前、测试前都走这一处。"""
        name = name or self.combo.currentData()
        if not name:
            return
        p = self.cfg.setdefault("providers", {}).setdefault(name, {})
        p["base_url"] = self.base.text().strip().rstrip("/")
        cur = self._model_value()
        p["model"] = cur
        p["models"] = _collect_models(self.model, cur)
        p["api_key"] = self.key.text().strip()
        p["temperature"] = round(self.temp.value(), 2)
        p["request_timeout"] = self.timeout.value()
        # 窗口按模型各自记一档，切模型时才能自动套
        if cur:
            config.set_model_ctx(self.cfg, name, cur,
                                 self.ctx_max.value() * 1000,
                                 self.ctx_reserve.value() * 1000)
            config.set_model_caps(self.cfg, name, cur, {
                "tools": self.cap_tools.isChecked(),
                "json": self.cap_json.isChecked(),
                "vision": self.cap_vision.isChecked(),
            })

    def _on_provider_changed(self, _idx) -> None:
        if self._loading:
            return
        prev = getattr(self, "_loaded", None)
        if prev:
            self._store_provider(prev)
        self._load_provider()

    def _new_provider(self) -> None:
        names = set(self.cfg.get("providers") or {})
        dlg = NewProviderDialog(names, self)
        if not dlg.exec():
            return
        name = dlg.provider_name()
        self._store_provider()                       # 先把当前这家的编辑落下
        self.cfg.setdefault("providers", {})[name] = dlg.provider_data()
        self._fill_combo(name)
        self._load_provider()

    def _del_provider(self) -> None:
        name = self.combo.currentData()
        providers = self.cfg.get("providers") or {}
        if not name:
            return
        if len(providers) <= 1:
            QMessageBox.information(self, "至少留一个", "只剩一个服务商了，不能再删。")
            return
        label = providers.get(name, {}).get("label") or name
        ok = QMessageBox.question(
            self, "删掉服务商",
            f"确定删掉「{label}」？地址、Key 这些配置会一起消失。",
        )
        if ok != QMessageBox.Yes:
            return
        providers.pop(name, None)
        if self.cfg.get("provider") == name or not self.cfg.get("provider"):
            self.cfg["provider"] = next(iter(providers))
        self._fill_combo(self.cfg["provider"])
        self._load_provider()

    # ---------- 测试 ----------

    def _takeover(self) -> None:
        """一键接管：模型清单 + 窗口 + 能力，一次问清楚。"""
        self._store_provider()
        name = self.combo.currentData()
        base = self.base.text().strip().rstrip("/")
        if not base:
            QMessageBox.information(self, "先填地址", "接口地址是空的，填完再接管。")
            return
        key = self.key.text().strip()
        cur_model = self._model_value()

        ok = QMessageBox.question(
            self, "一键接管",
            f"服务商：{name}\n地址：{base}\n\n"
            "会做三件事：\n"
            "1. 拉模型清单（1 次请求）\n"
            "2. 问服务端窗口（llama.cpp / Ollama 能直接报，云端的按知识表猜）\n"
            f"3. 对当前模型 {cur_model or '（未填）'} 实测一次工具调用"
            "（几十 token）\n\n"
            "结果先给你看，确认后才写入。继续？")
        if ok != QMessageBox.Yes:
            return

        prog = QProgressDialog("准备扫描…", "", 0, 0, self)
        prog.setWindowTitle("一键接管")
        prog.setMinimumWidth(380)
        prog.setCancelButton(None)
        prog.setWindowModality(Qt.WindowModal)
        prog.show()

        def on_step(msg: str) -> None:
            prog.setLabelText(msg)
            QApplication.processEvents()

        try:
            # 先只拉清单（便宜），才好决定对哪个模型做工具实测
            names = discover.list_models(base, key)
            on_step(f"拿到 {len(names)} 个模型，开始探测…")
            # 配置里那个模型可能已经改名下线，那就实测清单里的第一个
            target = cur_model if cur_model in names else (names[0] if names else "")
            report = discover.survey(
                base, key,
                models=names, probe_ctx=True,
                probe_tool_for=[target] if target else [],
                on_step=on_step)
        except Exception as e:
            prog.close()
            QMessageBox.warning(
                self, "接管失败",
                f"{base}\n\n{e}\n\n"
                "常见原因：地址少了 /v1、服务没起、Key 不对。\n"
                "可以先点「测试连接」确认基础连通性。")
            return
        finally:
            prog.close()

        # 汇总给用户看，别偷偷改配置
        lines = [f"发现 {len(report['models'])} 个模型：", ""]
        for m in report["models"][:12]:
            caps = report["caps"].get(m) or {}
            tag = "能调工具" if caps.get("tools") else "不能调工具"
            if caps.get("vision"):
                tag += " · 能看图"
            mark = "  ← 当前配置" if m == cur_model else ""
            lines.append(f"· {m}\n  {report['ctx'][m] // 1000}K · {tag}"
                         f" · 窗口来源：{report['ctx_src'][m]}{mark}")
        if len(report["models"]) > 12:
            lines.append(f"… 还有 {len(report['models']) - 12} 个")
        if cur_model and cur_model not in report["models"]:
            lines += ["", f"⚠ 你现在配的「{cur_model}」不在服务端清单里"
                          "（可能改名或下线了）。",
                      f"应用后会切到 {report['models'][0]}。"]
        why = next((c.get("_why") for c in report["caps"].values() if c.get("_why")), "")
        if why:
            lines += ["", f"工具实测（{target}）：{why}"]
        lines += ["", "应用后会写入模型清单、每个模型的窗口，以及能力标记。"]

        if QMessageBox.question(self, "接管结果", "\n".join(lines) + "\n\n写入配置？") \
                != QMessageBox.Yes:
            return
        self._apply_report(name, report)

    def _apply_report(self, name: str, rep: dict) -> None:
        p = self.cfg.setdefault("providers", {}).setdefault(name, {})
        p["models"] = list(rep["models"])[:40]
        for m in rep["models"]:
            ctx = int(rep["ctx"][m])
            config.set_model_ctx(self.cfg, name, m, ctx,
                                 max(1024, min(ctx // 8, 16384)))
            config.set_model_caps(self.cfg, name, m, rep["caps"][m])
        if p.get("model") not in p["models"]:
            p["model"] = p["models"][0]
        self._fill_combo(name)
        self._load_provider()
        QMessageBox.information(
            self, "接管完成",
            f"已写入 {len(rep['models'])} 个模型、各自的窗口和能力标记。\n"
            "别忘了点「保存」让它生效。")

    def _probe(self) -> None:
        """给模型一个必须调工具的问题，看它到底会不会返回 tool_calls。

        这是把"本地模型不调工具"这件事从猜变成证据的唯一办法——
        服务端没开 --jinja、模板不带 tool 段、模型本身不支持，表现全都是"它就是不调"。
        """
        self._store_provider()
        name = self.combo.currentData()
        cfg = copy.deepcopy(self.cfg)
        cfg["provider"] = name
        prov = cfg.setdefault("providers", {}).setdefault(name, {})
        prov["request_timeout"] = min(int(prov.get("request_timeout") or 60), 60)

        client = LLMClient(cfg)
        probe = [{
            "type": "function",
            "function": {
                "name": "get_time",
                "description": "获取当前时间",
                "parameters": {"type": "object", "properties": {}, "required": []},
            },
        }]
        msgs = [{"role": "user",
                 "content": "现在几点了？必须调用 get_time 工具查，不要直接猜。"}]

        self.probe_btn.setEnabled(False)
        self.probe_btn.setText("探测中…")
        QApplication.setOverrideCursor(Qt.WaitCursor)
        text, calls, err = "", [], None
        try:
            text, calls = client.stream(msgs, probe, thinking=False)
        except Exception as e:                       # 有些服务直接 400 说不认 tools
            err = str(e)
        finally:
            QApplication.restoreOverrideCursor()
            self.probe_btn.setEnabled(True)
            self.probe_btn.setText("探测工具调用")

        model = (prov.get("model") or name)
        if calls:
            self.cap_tools.setChecked(True)
            names = "、".join((c.get("function") or {}).get("name") or "?" for c in calls)
            QMessageBox.information(
                self, "会调工具",
                f"{model} 返回了 tool_calls：{names}\n\n已勾上「支持工具调用」。")
            return

        self.cap_tools.setChecked(False)
        why = f"请求直接失败：{err}" if err else \
              f"它没调工具，只回了话：\n{(text or '（空）')[:160]}"
        QMessageBox.warning(
            self, "不会调工具",
            f"{model}\n\n{why}\n\n"
            "常见原因：\n"
            "· llama.cpp 启动时没加 --jinja（工具模板不生效）\n"
            "· 模型/模板本身不支持 function calling\n"
            "· 服务商不认 tools 字段\n\n"
            "已取消勾选「支持工具调用」——保存后，用这个模型就只能纯对话，"
            "不会再假装读了文件或跑了命令。")

    def _test(self) -> None:
        """问一句通不通。**请求在后台跑**，按钮在这期间换成「正在测试…」——
        以前是在界面线程里直接 urlopen，地址不通就僵满 10 秒，窗口显示「未响应」。"""
        self._store_provider()
        name = self.combo.currentData()
        p = config.active({**self.cfg, "provider": name})
        url = p["base_url"].rstrip("/") + "/models"

        # 注意：属性名别叫 _probe——那是「会不会调工具」那个按钮的槽，重名会把方法顶掉
        if getattr(self, "_test_probe", None) is not None and self._test_probe.isRunning():
            return                                    # 上一次还在跑，别叠第二个
        self.test_btn.setEnabled(False)
        self.test_btn.setText("正在测试…")

        probe = _Probe(url, p["api_key"] or "sk-local")
        _PROBING.add(probe)
        probe.done.connect(
            lambda ok, payload, p=p, url=url: self._on_tested(ok, payload, p, url))
        probe.finished.connect(lambda pr=probe: _PROBING.discard(pr))
        self._test_probe = probe
        probe.start()

    def _on_tested(self, ok: bool, payload, p: dict, url: str) -> None:
        """后台回来了：先把按钮还原，再照实说结果。"""
        try:
            self.test_btn.setEnabled(True)
            self.test_btn.setText("测试连接")
        except RuntimeError:                   # 对话框已经被关了（C++ 对象没了）
            return
        if not ok:
            QMessageBox.warning(self, "连接失败", f"{p['label']}\n{url}\n\n{payload}")
            return

        names = list(payload or [])
        # 官方返回的模型名直接进候选，省得手敲（显示短名，存的还是全名）
        have = {self.model.itemData(i) or self.model.itemText(i)
                for i in range(self.model.count())}
        added = 0
        for n in names[:40]:
            if n and n not in have:
                self.model.addItem(config.short_model(n), n)
                have.add(n)
                added += 1
        more = f"\n\n已加入候选 {added} 个模型，点「保存」记住。" if added else ""
        QMessageBox.information(
            self, "连接正常",
            f"{p['label']} 可用。\n\n模型列表：\n"
            + ("\n".join(config.short_model(n) for n in names[:12]) or "（空）") + more,
        )

    # ---------- 结果 ----------

    def _lines(self) -> list:
        """列表里的目录，去空行去空白保序去重。第一行是主目录。"""
        out = []
        for ln in self.roots.toPlainText().splitlines():
            ln = ln.strip()
            if ln and ln not in out:
                out.append(ln)
        return out

    def work_dir(self) -> str:
        lines = self._lines()
        return lines[0] if lines else ""

    def _pick_dir(self):
        d = QFileDialog.getExistingDirectory(self, "选择主目录", self.work_dir())
        if not d:
            return
        rest = self._lines()[1:]
        self.roots.setPlainText("\n".join([d] + rest))

    def _pick_extra(self):
        """塞到末尾，不覆盖已有的——追加是这里唯一合理的语义。"""
        d = QFileDialog.getExistingDirectory(
            self, "选一个额外允许访问的目录",
            self.work_dir() or str(Path.home()))
        if not d:
            return
        lines = self._lines()
        try:
            target = Path(d).resolve()
        except (OSError, ValueError):
            target = Path(d)
        for ln in lines:
            try:
                if Path(ln).resolve() == target:
                    return                                 # 已经有了，不重复加
            except (OSError, ValueError):
                continue
        lines.append(d)
        self.roots.setPlainText("\n".join(lines))

    def extra_roots(self) -> list:
        """主目录之外的都要落进 extra_roots。内部下载夹不归这里管，原样留住。"""
        out = self._lines()[1:]
        keep = [x for x in (self.cfg.get("extra_roots") or [])
                if _is_download_dir(x)]
        return out + [x for x in keep if x not in out]

    def values(self) -> dict:
        self._store_provider()
        ctx = dict(self.cfg.get("context") or {})
        ctx["max_tokens"] = self.ctx_max.value() * 1000
        ctx["reserve"] = min(self.ctx_reserve.value() * 1000,
                             ctx["max_tokens"] - 4000)     # 别把预算算成负数
        return {
            "provider": self.combo.currentData(),
            "providers": self.cfg["providers"],
            "work_dir": self.work_dir(),
            "extra_roots": self.extra_roots(),
            "max_steps": self.max_steps.value(),
            "context": ctx,
            "enable_shell": self.shell.isChecked(),
            "notify": {"tray": self.notify_tray.isChecked(),
                       "sound": self.notify_sound.isChecked()},
            "voice": {"rate": self.speak_rate.currentData()},
            "memory": config.set_memory_mode(
                self.cfg, self.mem_mode.currentData(),
                name=self.combo.currentData()),
        }
