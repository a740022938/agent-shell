"""引擎中心：壳自己管的引擎（装了几版、怎么跑）+ 别人的启动器（只替你点一下）。

这一页在 S7m-2c-3 分成上下两段，因为它们**不是一类东西**：

* **自管引擎**——壳下载/切版/起停的那几台（llama-server、sd-server）。有版本、
  有参数、有激活指针；「启动」是壳自己 `Popen` 起、留句柄、`stop` 时握句柄关。
* **外部启动器**——桌面上那些 `.vbs/.bat/.lnk`（Strata 之类）。壳只负责「交给系统跑」，
  不握句柄；起没起来看端点，停只能按端口找监听者关（`core.launchers.close`）。

以前这两摊挤在插件页顶上（`LauncherBar`），于是「我起了一个进程」和
「我给了 Agent 一双手」在同一块里，谁都不完整。S7m-2a 起就在往这一页收，2c-3 补齐了
上半段（卡片、版本、参数、探活、计时）。

**这页只做「管」，不做「装」**：下载/升级是 2c-4 的事（要 release 清单与镜像），
所以「还没装」的卡上是灰色的「启动」加一句「往 engines/<name>/ 里放一版」——
不摆一颗按不动的按钮骗人。
"""
from __future__ import annotations

import os
import threading
import time
from pathlib import Path

from PySide6.QtCore import Qt, QThread, QTimer, Signal
from PySide6.QtWidgets import (QDialog, QFrame, QLabel, QMessageBox,
                               QScrollArea, QVBoxLayout, QWidget)

from core import componsetup as cs
from core import launchers, tokens
from core.infra import config, engine, sources
from core.infra.engine import overview as ov
from core.infra.engine import modelpack as mp
from core.infra.engine import ready as rdy
from core.infra.engine import release as rl
from core.infra.engine import tiers
from ui.widgets import kit
from ui.widgets.engine_card import EngineCard, hms
from ui.widgets.launch_bar import LauncherBar

PROBE_MS = 2000          # 探活间隔：跟顶栏那盏灯一个节奏
TICK_MS = 1000           # 计时刷新
KEEP_VERSIONS = 2        # 装新版时留几版：当前版 + 上一版，再旧的自动清（一版小则 750MB）

# 引擎真变了（装好 / 卸完 / 切版）在总线上喊一声（S7m-2c-13q）。出图页、出视频页
# 订阅它，于是「装完还得关掉重开才看见」这种蠢事不会发生——那条路在打包版里
# 最招骂：装了半天，人切回去仍写着「还没装引擎包」。
ENGINE_EVENT = "engine.changed"


def _notify_changed(name: str, what: str) -> None:
    """广播一条引擎变化。总线没装配（纯页面自测）就当没这回事，不许影响安装结果。"""
    try:
        from core.runtime import BUS
        BUS.publish({"type": ENGINE_EVENT, "name": str(name or ""), "what": str(what or "")})
    except Exception:                               # silent-ok: 广播失败不该把装好的结果变成失败
        return


def match_preset(manifest, values: dict) -> str:
    """现在这套值正好等于某一档预设吗？是就把它认出来（2c-10）。

    `preset.txt` 只是「上次点了哪一档」，手改参数、或者从别处拷来的 params.json
    都会让它对不上。值本身能对上就当那一档——不然卡片会一直写「自定义（手调过）」，
    明明和 Q4_K_M 那套一模一样（真件上一眼就看出来了）。
    """
    from core.infra.engine import params as pm
    ps = getattr(manifest, "presets", None) or {}
    if not ps:
        return ""
    now = pm.normalize(manifest.params, values or {})
    for k in ps:
        if pm.normalize(manifest.params, manifest.preset(k)) == now:
            return k
    return ""


class _Probe(QThread):
    """后台探一遍所有自管引擎。界面不等端口，起没起来由它回填。"""

    done = Signal(dict)                 # {name: (state, detail)}

    def __init__(self, rows: list, parent=None):
        super().__init__(parent)
        self.rows = list(rows or ())
        # 关页/退出时别硬撑到最后一台（S8-1 #8）：health 不可中断，最坏一台 1 s，
        # 所以只在**台与台之间**看这个开关——3 台齐探要 3 s，正好把关页的等待卡满。
        self.stop = threading.Event()

    def run(self) -> None:
        if self.stop.is_set():
            return                          # 一上来就被叫停：别再白探一轮
        out = {}
        for name, url in self.rows:
            if self.stop.is_set():
                return                  # 已经丢下的探活没有意义，让关页先走
            if not url:
                out[name] = ("down", "没配端口")
                continue
            h = engine.health(url, timeout=1.0)
            st = str(h.get("state") or "down")
            detail = str(h.get("detail") or "")
            out[name] = (st, detail)
        self.done.emit(out)


class _CheckReleases(QThread):
    """问一遍上游「每台的最新是哪版」。GitHub 未认证只有 60 次/小时，
    所以只在开页时问一次、或用户手动点「检查更新」——别跟着探活的 2s 心跳跑。"""

    done = Signal(dict)

    def __init__(self, rows: list, manager, parent=None):
        super().__init__(parent)
        self.rows = list(rows or ())        # [(name, Release, binary)]
        self.mgr = manager
        # 关页/退出时别为「版本号」把关窗卡住（S8-1 #8）：`latest` 超时是 10 s/台
        # 且不可中断，只能在台与台之间看这个开关；这次问不到，下次开页再问。
        self.stop = threading.Event()

    def run(self) -> None:
        if self.stop.is_set():
            return                          # 还没开问就被叫停了：一个版本号不值得再问
        out = {}
        for name, rel, _binary in self.rows:
            if self.stop.is_set():
                return
            try:
                info = rl.latest(rel, timeout=10.0)
                cur = self.mgr.current_version(name)
                info["newer"] = rl.newer(info["tag"], cur[0] if cur else None)
                want = rel.version_dir_name(info["tag"])
                info["have_it"] = any(v["dir"] == want for v in self.mgr.versions(name))
            except Exception as e:          # silent-ok: 问不到就记账，卡上显示「问不到 + 重试」
                info = {"error": str(e)}
            out[name] = info
        self.done.emit(out)


class _Install(QThread):
    """装一版。下载与解压都在这个线程里，界面只收进度。"""

    progress = Signal(str, int, int, float, str)     # name, done, total, speed, asset
    done = Signal(str, bool, str, str)               # name, ok, detail, tag

    def __init__(self, rel, manager, name: str, info: dict, binary: str, parent=None):
        super().__init__(parent)
        self.rel = rel
        self.mgr = manager
        self.name = name
        self.info = dict(info or {})
        self.binary = binary
        self.stop = threading.Event()

    def run(self) -> None:
        try:
            got = rl.install(self.rel, self.mgr, self.name, self.info,
                             binary=self.binary, on_progress=self._tick,
                             stop_event=self.stop)
            self.done.emit(self.name, True, "", str(got.get("tag") or ""))
        except Exception as e:              # silent-ok: 装失败由界面显性告知，这里只上报
            self.done.emit(self.name, False, str(e), "")

    def _tick(self, done, total, speed, asset="") -> None:
        self.progress.emit(self.name, int(done or 0), int(total or 0),
                           float(speed or 0), str(asset or ""))


class _ModelInstall(QThread):
    """补齐某台引擎缺的模型（S7m-2c-13r）。一条一条下，进度按清单里的 size 加权。

    和引擎包那条（`_Install`）分开走：一条装的是「引擎」，一条装的是「权重」，
    落点、校验、重试的说法都不一样；挤进同一条线程，以后谁也说不清是哪个在跑。
    """

    # 注意 done/total 用 object 而不是 int：Qt 的 int 是 32 位，一台引擎要的模型加起来
    # 28G（30,816,159,936 字节）当场 OverflowError、进度条一格都不动。字节数必须走
    # Python 的整数（真踩过：13r 的自测第一遍就是这么红的）。
    progress = Signal(str, object, object, float, str)   # name, done, total, speed, label
    done = Signal(str, list)                          # name, [(ok, 文件名, 说明)]

    def __init__(self, items, cfg, name: str, parent=None):
        super().__init__(parent)
        self.items = list(items or ())
        self.cfg = dict(cfg or {})
        self.name = name
        self.stop = threading.Event()

    def run(self) -> None:
        def on_progress(done, total, speed, label=""):
            self.progress.emit(self.name, int(done or 0), int(total or 0),
                               float(speed or 0.0), str(label or ""))

        try:
            out = mp.install_many(self.items, self.cfg, on_progress=on_progress,
                                  stop_event=self.stop)
        except Exception as e:              # noqa: BLE001 下不动要说清是哪一条、为什么
            out = [(False, it.get("name") or "", f"{type(e).__name__}: {e}")
                   for it in self.items]
        self.done.emit(self.name, out)


class _Restart(QThread):
    """后台重启一台引擎（切版/切完新装之后用）。`done(name, ok, detail)`。"""

    done = Signal(str, bool, str)

    def __init__(self, host, name: str, parent=None):
        super().__init__(parent)
        self.host = host
        self.name = name

    def run(self) -> None:
        try:
            r = self.host.restart(self.name)
            self.done.emit(self.name, bool(r.ok), "" if r.ok else (r.error or "起不来"))
        except Exception as e:          # noqa: BLE001
            self.done.emit(self.name, False, str(e))


class _Uninstall(QThread):
    """整台卸载：版本目录 + 下载暂存 + 激活指针一起删，腾出磁盘。

    参数（`params.json`）默认留着——重装同一台之后不用再调一遍。删盘要几百毫秒到几秒
    （一版 785MB），所以放后台；进程由调用方先停（文件被握着删不掉）。
    """

    done = Signal(str, bool, str, int)      # name, ok, detail, freed

    def __init__(self, manager, name: str, parent=None):
        super().__init__(parent)
        self.mgr = manager
        self.name = name

    def run(self) -> None:
        try:
            got = self.mgr.uninstall(self.name)
        except Exception as e:              # noqa: BLE001
            self.done.emit(self.name, False, str(e), 0)
            return
        freed = int(got.get("freed") or 0)
        left = list(got.get("left") or [])
        if left:
            self.done.emit(self.name, False,
                           "有文件删不掉（可能还被别的程序用着）：" + "、".join(left[:4]),
                           freed)
            return
        self.done.emit(self.name, True, "", freed)


class _Sizing(QThread):
    """把「这一版占多大」挪出 UI 线程（S7c-9）。

    几万个小文件的 `os.walk` 在真机上要几分钟；开引擎中心那一秒被它堵住的时候，
    用户看到的就是「点了没反应」。签名在扫**之前**取：扫的过程中目录若被写，签名
    就对不上，下次自然重扫——宁可多算一遍，也不能把算到一半的数当准数存下来。
    """

    done = Signal(dict)                  # {path: {"sig": [...], "size": 字节}}

    def __init__(self, paths, parent=None):
        super().__init__(parent)
        self._paths = [str(p) for p in paths]
        self.stop = threading.Event()

    def run(self) -> None:
        book = {}
        for p in self._paths:
            if self.stop.is_set():       # 关页/退出时别硬撑：目录之间就能收工
                return
            sig = ov.dir_sig(p)
            book[p] = {"sig": sig, "size": ov.dir_bytes(p)}
        self.done.emit(book)


class _AfterInstall(QThread):
    """装完之后的三件事：**切过去 → 清旧版 → 若在跑就重启**（S7m-2c-6）。

    为什么放进线程：`prune` 要删掉几百 MB 的目录、`restart` 要等旧进程退干净——
    这两件放在主线程里就是「装完之后界面卡一下」。切指针是一次原子写，很快，
    但它必须在 prune 之前：prune 靠「当前激活版」来避免把正要用的那版删掉。
    """

    done = Signal(str, dict)             # name, {tag, activated, dropped, restarted, was_running, error}

    def __init__(self, manager, host, name: str, tag: str, variant: str, binary: str,
                 was_running: bool, keep: int = 2, parent=None):
        super().__init__(parent)
        self.mgr = manager
        self.host = host
        self.name = name
        self.tag = str(tag or "")
        self.variant = str(variant or "")
        self.binary = str(binary or "")
        self.was_running = bool(was_running)
        self.keep = int(keep or 2)

    def run(self) -> None:
        out = {"tag": self.tag, "activated": False, "dropped": [], "restarted": False,
               "was_running": self.was_running, "error": ""}
        try:
            self.mgr.activate(self.name, self.tag, self.variant, self.binary)
            out["activated"] = True
        except Exception as e:          # noqa: BLE001
            out["error"] = f"写激活指针失败：{e}"
            self.done.emit(self.name, out)
            return
        try:
            out["dropped"] = self.mgr.prune(self.name, keep=self.keep)
        except Exception as e:          # silent-ok: 删旧版失败只占盘，不能把「已经切好了」说成失败
            out["prune_error"] = str(e)
        if self.was_running:
            try:
                r = self.host.restart(self.name)
                out["restarted"] = bool(r.ok)
                if not r.ok:
                    out["error"] = r.error or "起不来"
            except Exception as e:      # noqa: BLE001
                out["error"] = str(e)
        self.done.emit(self.name, out)


class EngineCenter(QDialog):
    """引擎中心。`cfg` 是设置里那份（读 models_dir / launchers）。"""

    def __init__(self, cfg: dict = None, parent=None, on_switch=None,
                 manager=None, host=None):
        super().__init__(parent)
        self.setWindowTitle("引擎中心")
        self.setMinimumSize(820, 560)
        self.resize(1000, 820)

        self.cfg = cfg if isinstance(cfg, dict) else {}
        self.on_switch = on_switch
        self.mgr = manager or engine.EngineManager()
        models = self.cfg.get("models_dir") or config.DEFAULTS["models_dir"]
        # 句柄不在这页里：页只是窗口，关它不该把模型带下去（2c-5）。
        # 测试/临时 manager 的场景自建一台 host，别把全局单例搅了。
        if host is None:
            if manager is not None:
                from core.infra.engine.host import EngineHost
                host = EngineHost(manager=self.mgr, registry=engine.load(models=models))
            else:
                from core.infra.engine.host import host as engine_host
                host = engine_host(models=models)
        self.host = host
        self.reg = host.reg if host.reg is not None else engine.load(models=models)
        self._states: dict = {}         # name -> (state, detail)
        self._was_up: set = set()       # 起过又掉下来的那几台：掉下来的那一刻说一句原因
        self.cards: dict = {}
        self._items: list = []          # 上次重建的总览：探活与指标都读它，别每 2s 重扫磁盘
        self._urls: dict = {}           # name -> 探活地址（只收装上版本的那几台）
        self._releases: dict = {}       # name -> 上游问回来的那一份（含 error/have_it）
        self._chk = None                # 问上游的线程
        self._dl = None                 # 正在装的那一台
        self._mdl = None                # 正在补模型的那一台（S7m-2c-13r）
        self._pull = None               # 手填仓库下模型的那个框（#55）
        self._after = None              # 装完在后台切/清/重启
        self._probe = None
        self._sz = None                 # 算目录大小的线程（S7c-9）：开页不许被几万个小文件堵住
        self._closing = False

        self._draw()
        self._rebuild()
        self._probe_now()

        self._timer = QTimer(self)
        self._timer.timeout.connect(self._probe_now)
        self._timer.start(PROBE_MS)
        self._tick = QTimer(self)
        self._tick.timeout.connect(self._paint_uptime)
        self._tick.start(TICK_MS)
        # 上游只问一次（开页时）；之后靠顶部那颗「检查更新」手动问，别刷 API 限额
        QTimer.singleShot(0, self._check_releases)

    # ---------- 画 ----------

    def _draw(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(tokens.SPACE["md"], tokens.SPACE["md"],
                                tokens.SPACE["md"], tokens.SPACE["md"])
        root.setSpacing(tokens.SPACE["md"])

        top = kit.Band(spacing=8)
        top.add(self._title())
        top.stretch()
        self.update_btn = kit.button("检查更新", "ghost")
        self.update_btn.clicked.connect(self._check_releases)
        top.add(self.update_btn)
        self.check_btn = kit.button("环境自检", "ghost")
        self.check_btn.clicked.connect(self._selfcheck)
        top.add(self.check_btn)
        self.dir_btn = kit.button("打开引擎目录", "ghost")
        self.dir_btn.clicked.connect(self._open_root)
        top.add(self.dir_btn)
        self.dl_btn = kit.button("下载队列", "ghost")
        self.dl_btn.clicked.connect(self._downloads)
        top.add(self.dl_btn)
        root.addWidget(top)

        # 安装包勾了、机器上还没有的，直接摆在这一页顶上：用户要装的正是这几台，
        # 装法就在下面那几张卡上，不另开「组件」页。
        self.comp_note = QLabel("")
        self.comp_note.setObjectName("kitMuted")
        self.comp_note.setWordWrap(True)
        root.addWidget(self.comp_note)
        self._say_components()

        root.addWidget(self._muted(
            "下载、切版、回滚、起停都在这页；模型权重仍放 "
            f"{self.cfg.get('models_dir') or config.DEFAULTS['models_dir']}，"
            f"引擎自己住 {self._root_hint()}。"))

        self.stats = kit.Band(spacing=10)
        self.stat_cards = []
        for cap in ("在跑 / 已装", "版本占用", "版本份数", "本机来源（引擎+外部）"):
            sc = kit.StatCard("—", cap)
            sc.setFixedHeight(84)
            self.stat_cards.append(sc)
            self.stats.add(sc, 1)
        root.addWidget(self.stats)

        # 滚动区：引擎卡有几台就多长，不挤在一屏里
        holder = QWidget()
        holder.setObjectName("kitPlain")
        hv = QVBoxLayout(holder)
        hv.setContentsMargins(0, 0, tokens.SPACE["sm"], 0)
        hv.setSpacing(tokens.SPACE["md"])

        self.eng_head = kit.Band(spacing=8)
        self.eng_head.add(self._group("自管引擎"))
        self.eng_head.stretch()
        self.eng_note = self._muted("版本 / 参数 / 起停都在这儿", wrap=False)
        self.eng_head.add(self.eng_note)
        hv.addWidget(self.eng_head)

        self.cards_box = QVBoxLayout()
        self.cards_box.setSpacing(tokens.SPACE["md"])
        hv.addLayout(self.cards_box)
        self.empty = self._muted("manifests 里一台引擎都没有：往 core/infra/engine/manifests/ 扔一份 json。")
        hv.addWidget(self.empty)

        # —— 外部来源：别人的进程，壳只替你点一下 ——
        #   和上面的卡片同在一张清单里：用户要的是「这台机器上跑模型的都有谁」，
        #   而不是「自管的归一段、别人的归另一段」。
        self.launch_head = kit.Band(spacing=8)
        self.launch_head.add(self._group("外部来源 · 别人的进程"))
        self.launch_head.stretch()
        self.launch_head.add(self._muted("点了就交给系统跑，壳不握句柄", wrap=False))
        hv.addWidget(self.launch_head)
        self.ext_note = self._muted("", wrap=True)
        hv.addWidget(self.ext_note)

        self.bar = LauncherBar(self.cfg, self, on_switch=self.on_switch)
        hv.addWidget(self.bar)
        hv.addStretch(1)

        self.scroll = QScrollArea()
        self.scroll.setObjectName("mcpScroll")
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setWidget(holder)
        root.addWidget(self.scroll, 1)

        foot = kit.Band(spacing=8)
        self.say = self._muted("", wrap=False)
        foot.add(self.say, 1)               # 让它吃掉整条剩余宽度：不然一句人话被折成两行
        foot.stretch()
        close = kit.button("关闭", "ghost")
        close.clicked.connect(self.accept)
        foot.add(close)
        root.addWidget(foot)

    def _say_components(self) -> None:
        """「安装时勾了、本机还没有」翻成人话摆顶上；都齐了就隐身。

        只做提示、不下载：装法跟下面每张卡一致（下载 / 切版仍归这页自己）。
        """
        try:
            lack = cs.missing()
        except Exception:      # noqa: BLE001 silent-ok: 纯提示，读不出来不该让这一页打不开
            lack = []
        if not lack:
            self.comp_note.setText("")
            self.comp_note.setVisible(False)
            return
        names = "、".join(f"{m['label']}（约 {m['size_mb']} MB）" for m in lack)
        self.comp_note.setText(f"安装时勾选、但本机还没有：{names}。装法跟下面这几张卡一样。")
        self.comp_note.setVisible(True)

    def _title(self) -> QLabel:
        lab = QLabel("引擎中心")
        lab.setObjectName("dlgTitle")
        return lab

    @staticmethod
    def _muted(text: str, wrap: bool = True) -> QLabel:
        lab = QLabel(text)
        lab.setObjectName("muted")
        lab.setWordWrap(wrap)
        return lab

    @staticmethod
    def _group(text: str) -> QLabel:
        lab = QLabel(text)
        lab.setObjectName("groupTitle")
        lab.setProperty("strong", "true")
        return lab

    def _root_hint(self) -> str:
        return str(self.mgr.root)

    def _say(self, text: str) -> None:
        self.say.setText(text)

    # ---------- 重建 ----------

    def _briefs(self, cache=None, scan=True) -> list:
        items = ov.describe_all(self.reg, self.mgr, cache, scan)
        for d in items:
            d["values"] = self.mgr.load_params(d["name"])
            e = self.reg.get(d["name"])
            mf = e.manifest if e is not None else None
            d["manifest_path"] = getattr(mf, "path", "") if mf else ""
            # 预设（S7m-2c-10）：清单里有几档、现在在哪一档
            d["presets"] = [{"key": k, "label": v["label"], "note": v["note"]}
                            for k, v in ((getattr(mf, "presets", {}) or {}).items())]
            d["preset"] = self.mgr.load_preset(d["name"]) if mf else ""
            if mf and d["preset"] not in (getattr(mf, "presets", {}) or {}):
                d["preset"] = match_preset(mf, d["values"]) or ""
            # 这台要的权重在不在位（S7m-2c-13r）。账本在 model_packs.json：清单里
            # 没有这台引擎的条目时，卡上那一段整段不出现。
            d["models"] = mp.status(d["name"], self.cfg)
        return items

    def _rebuild(self, scan: bool = False) -> None:
        """重建一页卡片。

        `scan=False` 时目录大小只读缓存、拿不到就写「算着…」——开页这一下一次都
        不许走进 `os.walk`：一版引擎里的 CUDA 包几万个小文件，能把 UI 线程堵几分钟
        （S7c-9）。算过的一版只要签名没变就永远命中，所以正常开页是瞬时的；没算过
        的交给 `_size_now` 后台补，补完回主线程再重构一次（那时全命中，很快）。
        """
        while self.cards_box.count():
            it = self.cards_box.takeAt(0)
            w = it.widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()
        self.cards = {}
        cache = ov.load_cache(self._cache_file())
        items = self._briefs(cache=cache, scan=scan)
        ov.save_cache(self._cache_file(), cache)
        self._items = items
        # 探活只探「装上了版本」的那几台：没装的连端口都没人听，探了纯等着超时
        self._urls = {d["name"]: d["url"] for d in items if d.get("installed") and d.get("url")}
        for d in items:
            name = d["name"]
            card = EngineCard(d, ctl={
                "start": lambda n=name: self._start(n),
                "stop": lambda n=name: self._stop(n),
                "params": lambda n=name: self._params(n),
                "open_dir": lambda n=name: self._open_dir(n),
                "switch": lambda d_, n=name: self._switch(n, d_),
                "delete": lambda d_, n=name: self._delete(n, d_),
                "install": lambda n=name: self._install(n),
                "uninstall": lambda n=name: self._uninstall(n),
                "preset": lambda k, n=name: self._preset(n, k),
                "env_install": lambda n=name: self._env_install(n),
                "open_src": lambda n=name: self._open_src(n),
                "models_install": lambda n=name: self._models_install(n),
                "models_pull": lambda n=name: self._models_pull(n),
            })
            card.set_release(self._releases.get(name))
            st, detail = self._states.get(name, ("down", ""))
            card.set_state(st, detail, self._uptime(name))
            self.cards[name] = card
            self.cards_box.addWidget(card)
        self.empty.setVisible(not items)
        # 三类来源合成一份（S7m-2c-10）：统计与「还有谁在本机跑」都读它，别各数各的。
        # 缓存与「这趟不许扫盘」一并带上（S8-1 #9）：不带就是每一次重建都真 walk
        # 整个引擎目录，装完/切版/删版本回来都要白等 2.5 s。统计只用到台数与在位数，
        # 跟大小无关，所以 scan=False 不会让顶上那几颗数变错。
        self._src = sources.collect(self.reg, self.mgr, self.cfg, cache, scan)
        # 「另有 N 个本机端点」以前只报个数：用户看着这句「另有 1 个」却不知道是哪个，
        # 只能自己去翻设置。这里把名字与地址念出来；挂了启动器的那条顺手说明是同一个人。
        provs = list(self._src.get("providers") or [])
        if provs:
            bound = {r.get("provider") for r in (self._src.get("launchers") or [])}
            parts = []
            for r in provs:
                line = f"{r.get('label') or r.get('name')} → {r.get('url') or '地址没填'}"
                if str(r.get("name") or "") in bound:
                    line += "（起法见下面那行启动器）"
                parts.append(line)
            self.ext_note.setText(
                f"另有 {len(provs)} 个其它本机端点，壳只连不管：{'；'.join(parts)}")
        else:
            self.ext_note.setText(
                "没有其它本机端点——想接别处起的服务，去设置里加一条 provider 或一个启动器。")
        self._paint_stats(items)
        # 只在**真露脸之后**才算大小：构造里就算，测试和「只建来取数」的场景会跟着扫真盘
        if self.isVisible() and any(d.get("sizing") for d in items):
            self._size_now()

    def showEvent(self, e) -> None:             # noqa: N802
        super().showEvent(e)
        if any(d.get("sizing") for d in self._items):
            self._size_now()

    def _cache_file(self) -> str:
        """目录大小缓存落 `var/cache`（engines 的兄弟目录，跟日志一个地方）。"""
        return str(Path(str(self.mgr.root)).parent / "var" / "cache" / "dirsize.json")

    def _size_now(self) -> None:
        """把没算过的大小交后台补：UI 线程一次都不碰那几万个文件。"""
        if self._closing:
            return
        if self._sz is not None and self._sz.isRunning():
            return                       # 上一批还在算，别叠着起
        paths = [str(r["path"]) for d in self._items for r in (d.get("versions") or [])]
        if not paths:
            return
        self._sz = _Sizing(paths, self)
        self._sz.done.connect(self._on_sized)
        self._sz.start()

    def _on_sized(self, book: dict) -> None:
        """后台算完：并进缓存落盘，再重构一页（此时全命中，不会再起线程）。"""
        if self._closing:
            return
        cache = ov.load_cache(self._cache_file())
        cache.update(book or {})
        ov.save_cache(self._cache_file(), cache)
        self._rebuild()

    def _paint_stats(self, items) -> None:
        t = ov.totals(items)
        running = sum(1 for n, (st, _) in self._states.items() if st == "ok")
        src = (getattr(self, "_src", None) or {}).get("totals") or {}
        installed = src.get("installed", t["installed"])
        self.stat_cards[0].set_value(f"{running} / {installed}")
        self.stat_cards[1].set_value(ov.fmt_size(t["used"]))
        self.stat_cards[2].set_value(str(t["versions"]))
        self.stat_cards[3].set_value(
            str(src.get("sources", len(launchers.entries(self.cfg)))))

    def _uptime(self, name: str) -> str:
        s = self.host.uptime(name)
        return hms(s) if s else ""

    def _paint_uptime(self) -> None:
        """每秒只动那一行字：卡片别整张重建（重建会把鼠标悬停和滚动位置打断）。"""
        for name, card in self.cards.items():
            if self._states.get(name, ("down", ""))[0] == "ok":
                card.uptime.setText(self._uptime(name))

    # ---------- 探活 ----------

    def _probe_now(self) -> None:
        if self._closing:
            return
        if self._probe is not None and self._probe.isRunning():
            return                       # 上一轮还没回来，别叠着起
        rows = list(self._urls.items())
        if not rows:
            return
        self._probe = _Probe(rows, self)
        self._probe.done.connect(self._on_probed)
        self._probe.start()

    def _on_probed(self, res: dict) -> None:
        if self._closing:
            return
        changed = False
        for name, (st, detail) in (res or {}).items():
            was = (self._states.get(name) or ("", ""))[0]
            if st in ("ok", "loading"):
                self._was_up.add(name)
            elif was in ("ok", "loading") and name in self._was_up:
                self._was_up.discard(name)
                self._say_gone(name)
            if self._states.get(name) != (st, detail):
                self._states[name] = (st, detail)
                changed = True
            if st == "ok" and was != "ok" and tiers.has_tiers(name):
                # 旁路起起来的（参数页改了档、外人手动拉起的 bat）也要对账：
                # 真起在哪一档，配置里的模型名就写哪一档（#78）
                self._sync_tier_name(name)
            card = self.cards.get(name)
            if card is not None:
                card.set_state(st, detail, self._uptime(name))
        if changed:
            self._paint_stats(self._items)

    def _sync_tier_name(self, name: str) -> None:
        """引擎真起来了：把配置里的模型名对齐到 `params.json` 里那一档（#78）。"""
        e = self.reg.get(name)
        if e is None:
            return
        try:
            fam, tier = tiers.of_params(self.mgr.load_params(name), e.manifest)
            got = tiers.sync_provider_file(name, fam, tier)
        except Exception as exc:      # silent-ok: 对账失败不该把引擎页整页带崩，日志里说一声
            from core.infra.logging import log
            log(f"[engine-center] 模型名对账失败 {name}: {exc}")
            return
        if got:
            self.cfg = config.load()
            self._say(f"「{name}」已起来（{tier}），配置里的模型名对上「{got}」。")

    def _say_gone(self, name: str) -> None:
        """起过又掉了：把上游自己最后说的那句顶上去，别只说「未运行」。"""
        tail = self.host.tail(name, 1) if self.host.has(name) else []
        why = f"：{tail[-1][:180]}" if tail else ""
        self._say(f"「{name}」自己退了{why}")

    # ---------- 动 ----------

    def _start(self, name: str) -> None:
        e = self.reg.get(name)
        if e is None:
            self._say(f"没有名叫 {name} 的引擎")
            return
        if not self.host.has(name):
            self._say(f"「{name}」的清单没挂进宿主——重启 Halm 再试")
            return
        proc = self.host.process(name)
        cmd = proc.command() if proc is not None else None
        if not cmd:
            self._say(f"「{name}」起不来：这一版没装（或 exe 不在）——"
                      f"先把引擎包放进 {self.mgr.engine_dir(name)}/<tag>-<variant>/")
            return
        r = self.host.start(name)
        if not r.ok:
            self._say(f"「{name}」起不来：{r.error or '未知原因'}")
            return
        self._states[name] = ("loading", "正在起")
        card = self.cards.get(name)
        if card is not None:
            card.set_state("loading", "正在起")
        self._say(f"「{name}」已交给它自己起（{os.path.basename(str(cmd[0]))}），"
                  f"正等 {e.manifest.url() or '端口'} 应答…")
        self._probe_now()

    def _stop(self, name: str) -> None:
        if not self.host.has(name):
            self._say(f"「{name}」不是自管引擎：去它自己的进程里关")
            return
        if not self.host.alive(name):
            # 句柄死了但端口可能还挂着（上一次异常退出）——让 host 走一遍 stop 先把账平了
            self.host.stop(name)
            self._states[name] = ("down", "")
            card = self.cards.get(name)
            if card is not None:
                card.set_state("down", "")
            self._say(f"「{name}」没有活着的句柄：端口若还占着，去任务管理器收一下。")
            self._probe_now()
            return
        self.host.stop(name)
        mf = self.reg.get(name).manifest
        self._states[name] = ("down", "")
        card = self.cards.get(name)
        if card is not None:
            card.set_state("down", "")
        self._say(f"「{name}」已停（端口 {mf.port or '—'} 让出来）。")
        self._probe_now()

    def _params(self, name: str) -> None:
        e = self.reg.get(name)
        if e is None:
            return
        mf = e.manifest
        ps = mf.params
        if not ps and not getattr(mf, "runtime", None):
            self._say(f"「{name}」的清单里没写 params：这台不开放参数")
            return
        brief = next((d for d in self._items if d["name"] == name), {})
        from ui.dialogs.engine_params import ParamsDialog
        page = ParamsDialog(brief, ps, self.mgr.load_params(name), self,
                            roots=self.model_roots(), on_add_root=self._add_model_root,
                            manager=self.mgr)
        if not kit.exec_modal(page):
            # 只装了环境、没改参数：也要刷新（卡上的提示可能变了）
            self._rebuild()
            return
        vals = page.values()
        was = dict(self.mgr.load_params(name))
        self.mgr.save_params(name, vals)
        # 换档口子（#78）：参数页也能改 family/档位。引擎正在跑的时候还没换过去，
        # 此处不能先改配置（那又是「界面先撒谎」）——留给 `_on_probed` 真起来时对账；
        # 引擎没在跑就当场把配置里的模型名和上下文窗口对上，下次启动即是新档。
        tail = ""
        changed_tier = (str(was.get(tiers.FAMILY_KEY) or ""), str(was.get(tiers.TIER_KEY) or "")) \
            != (str(vals.get(tiers.FAMILY_KEY) or ""), str(vals.get(tiers.TIER_KEY) or ""))
        if tiers.has_tiers(name) and changed_tier:
            if self._states.get(name, ("down", ""))[0] == "ok":
                tail = ("档位也改了：现在跑的仍是老档，点「停止」再「启动」；"
                        "起来之后模型名会自己对上。")
            else:
                fam, tier = tiers.of_params(vals, mf)
                if not tiers.model_id(name, fam, tier):
                    # 清单里能选、但线上这一档叫什么没登记：不猜，也不改配置，直说
                    tail = (f"「{fam} / {tier}」这一档没登记线上名，配置里的模型名没动"
                            "（手机上那四档是验过的组合）。")
                else:
                    got = tiers.sync_provider_file(name, fam, tier)
                    if got:
                        tail = f"档位改了，配置里的模型名已对上「{got}」。"
        self._rebuild()
        if tail:
            self._say(f"「{name}」的参数存下了。{tail}")
        else:
            self._say(f"「{name}」的参数存下了。"
                      f"{'这几项要重启引擎才生效——点「停止」再「启动」。' if self._states.get(name, ('down',''))[0] == 'ok' else '下次启动就按新参数跑。'}")

    def _env_install(self, name: str) -> None:
        """卡上「安装环境」（S7m-2c-13）：Python 引擎那一颗按钮。"""
        e = self.reg.get(name)
        if e is None:
            return
        rt = getattr(e.manifest, "runtime", None)
        if not rt:
            self._say(f"「{name}」是单 exe 引擎，不需要 Python 环境")
            return
        from ui.dialogs.env_install import EnvInstallDialog
        dlg = EnvInstallDialog(self.mgr, name, rt,
                               label=e.manifest.label or name, parent=self)
        dlg.installed.connect(lambda _ok: self._rebuild())
        kit.exec_modal(dlg)
        self._rebuild()

    def model_roots(self) -> list:
        """模型根（首根是配置里的 models_dir，后面是用户加的盘）。"""
        from core.infra.engine import models as md
        try:
            return md.roots(self.cfg)
        except Exception:                # silent-ok: 配置读不出来就当只有 models_dir，页面照样能开
            return md.roots()

    def _add_model_root(self, path: str) -> list:
        """把一个目录加进 `config.model_roots` 并落盘，返回新的根列表（S7m-2c-9）。"""
        cfg = dict(self.cfg or {})
        keep = [str(r) for r in (cfg.get("model_roots") or [])
                if str(r) and str(r) != str(cfg.get("models_dir") or "")]
        if str(path) not in keep:
            keep.append(str(path))
        cfg["model_roots"] = keep
        try:
            config.save(cfg)
            self.cfg = config.load()
        except Exception as e:            # silent-ok: 存不下就只在本次会话里用，页面不炸
            self._say(f"没能写进配置（{e}），这一页里先用着。")
        return self.model_roots()

    def _open_dir(self, name: str) -> None:
        # #50：mkdir 也必须在 try 里。引擎根可能配在别的盘上，建不出来时
        # Qt 会把槽里的异常吞掉，按钮就成了「点了没反应」。
        d = self.mgr.engine_dir(name)
        try:
            d.mkdir(parents=True, exist_ok=True)
            os.startfile(str(d))        # noqa: S606 用户点开的目录，不是执行
        except OSError as e:
            self._say(f"打不开 {d}：{e}")

    def _open_src(self, name: str) -> None:
        """环境型引擎的「打开源码」（S7m-2c-13）：落到 engines/<名>/src/。"""
        d = self.mgr.engine_dir(name) / "src"
        try:
            d.mkdir(parents=True, exist_ok=True)
            os.startfile(str(d))        # noqa: S606 用户点开的目录，不是执行
        except OSError as e:
            self._say(f"打不开 {d}：{e}")

    def _open_root(self) -> None:
        try:
            self.mgr.root.mkdir(parents=True, exist_ok=True)
            os.startfile(str(self.mgr.root))     # noqa: S606 同上
        except OSError as e:
            self._say(f"打不开 {self.mgr.root}：{e}")

    def _preset(self, name: str, key: str) -> None:
        """换到某一档预设（S7m-2c-10）：存那一组值 + 记住是哪一档，不自动重启。

        重启交给人点——本机 Q4_K_M 冷启动 60 秒，替人重启等于让人干等 60 秒
        还不知道发生了什么。口径和「调整参数」完全一致。
        """
        e = self.reg.get(name)
        if e is None or not (e.manifest.presets or {}).get(key):
            self._say(f"「{name}」没有这一档预设：{key}")
            return
        vals = self.mgr.apply_preset(e.manifest, name, key)
        if not vals:
            self._say(f"这一档摊出来的值是空的，没动：{key}")
            return
        self._rebuild()
        label = (e.manifest.presets[key].get("label") or key)
        running = self._states.get(name, ("down", ""))[0] in ("ok", "loading")
        self._say(f"「{name}」换到「{label}」了。"
                  + ("要重启引擎才生效——点「停止」再「启动」。" if running
                     else "下次启动就按这一档跑。"))

    def _downloads(self) -> None:
        """开下载队列（S7m-2c-10）。关掉这一页不打断下载：任务在有自己线程的那页上。"""
        from ui.dialogs.engine_downloads import EngineDownloads
        if getattr(self, "_dlg", None) is not None and self._dlg.isVisible():
            self._dlg.raise_()
            self._dlg.activateWindow()
            return
        self._dlg = EngineDownloads(self.cfg, self)
        self._dlg.finished.connect(self._on_downloads_closed)
        self._dlg.show()

    def _on_downloads_closed(self, _code: int = 0) -> None:
        dlg = getattr(self, "_dlg", None)
        if dlg is not None:
            dlg.shutdown()
        self._dlg = None

    def _switch(self, name: str, ver_dir: str) -> None:
        tag, variant = ov.parse_dir(ver_dir)
        if not tag:
            self._say(f"「{ver_dir}」不是 <tag>-<variant> 形状的版本目录")
            return
        e = self.reg.get(name)
        try:
            self.mgr.activate(name, tag, variant, e.manifest.binary if e else "")
        except engine.EngineManagerError as er:
            self._say(f"切不过去：{er}")
            return
        self._rebuild()
        running = self.host.alive(name) or self._states.get(name, ("down", ""))[0] == "ok"
        if not running:
            self._say(f"「{name}」已切到 {ver_dir}，下次「启动」就按这一版跑。")
            return
        # 在跑就顺手重启：切完还要人点两次「停止 / 启动」，等于没切
        self._say(f"「{name}」已切到 {ver_dir}，正在重启引擎…")
        self._restart_now(name)

    def _restart_now(self, name: str) -> None:
        """后台重启一台：旧进程可能要等几秒才退干净，别把界面吊在那儿。"""
        if self._after is not None and self._after.isRunning():
            self._say("上一件后台活还没完，等它收尾。")
            return
        self._after = _Restart(self.host, name, parent=self)
        self._after.done.connect(self._on_restarted)
        self._after.start()
        self._states[name] = ("loading", "正在换")
        card = self.cards.get(name)
        if card is not None:
            card.set_state("loading", "正在换")

    def _on_restarted(self, name: str, ok: bool, detail: str) -> None:
        if self._closing:
            return
        if not ok:
            self._states[name] = ("down", "")
            card = self.cards.get(name)
            if card is not None:
                card.set_state("down", "")
            self._say(f"「{name}」重启没成功：{detail}")
            return
        self._states[name] = ("loading", "正在起")
        card = self.cards.get(name)
        if card is not None:
            card.set_state("loading", "正在起")
        self._say(f"「{name}」重启好了，正等端口应答…")
        self._probe_now()

    def _delete(self, name: str, ver_dir: str) -> None:
        tag, variant = ov.parse_dir(ver_dir)
        if not tag:
            return
        ask = QMessageBox.question(
            self, "删掉这一版？",
            f"「{name}」的 {ver_dir} 会从磁盘删掉（不可恢复）。\n"
            f"当前激活的那一版删不动——先切走再删。")
        if ask != QMessageBox.StandardButton.Yes:
            return
        try:
            gone = self.mgr.remove_version(name, tag, variant)
        except engine.EngineManagerError as er:
            self._say(str(er))
            return
        self._rebuild()
        self._say(f"删掉 {ver_dir}。" if gone else f"{ver_dir} 本来就不在了。")

    def _uninstall(self, name: str) -> None:
        """整台卸载：确认 → 在跑先停 → 后台删盘。重装就是再点「安装」。"""
        e = self.reg.get(name)
        if e is None:
            self._say(f"没有名叫 {name} 的引擎")
            return
        brief = next((d for d in self._briefs() if d["name"] == name), {})
        n_ver = len(brief.get("versions") or [])
        if not n_ver:
            self._say(f"「{name}」现在没装任何版本，没东西可卸。")
            return
        used = ov.fmt_size(int(brief.get("used") or 0))
        running = self.host.alive(name)
        ask = QMessageBox.question(
            self, f"卸载「{e.manifest.label or name}」？",
            f"{n_ver} 版引擎会从磁盘删掉，腾出约 {used}（不可恢复）。"
            f"{'　它现在在跑，会先停掉。' if running else ''}\n\n"
            f"调过的参数留着，重装之后不用再调一遍。清单（json）不动，随时能装回来。")
        if ask != QMessageBox.StandardButton.Yes:
            return
        if running:
            self.host.stop(name)
            self._say(f"「{name}」先停了，正在删…")
        self._un = _Uninstall(self.mgr, name, self)
        self._un.done.connect(self._on_uninstalled)
        self._un.start()
        if not running:
            self._say(f"正在卸载「{name}」（{used}）…")

    def _on_uninstalled(self, name: str, ok: bool, detail: str, freed: int) -> None:
        if self._closing:
            return
        self._rebuild()
        if not ok:
            self._say(f"「{name}」没卸干净：{detail}")
            return
        _notify_changed(name, "uninstall")
        self._say(f"「{name}」已卸载，腾出 {ov.fmt_size(freed)}。"
                  f"想装回来，点这张卡上的「安装」。")

    def _selfcheck(self) -> None:
        """环境自检：把「起不来最常见的那几件事」一次说清，别让人自己猜。

        S7m-2c-13n 起多查一层**模型就位**：引擎装好、exe 也在、端口也通，但模型
        缺一个——sd-server 是「起得快、权重首次请求才加载」，这种缺口以前只在
        出图那一刻炸出来，最容易被当成「壳坏了」。
        """
        lines = []
        root = self.mgr.root
        lines.append(f"引擎目录：{root}　{'在' if root.is_dir() else '还没有（第一次用会建）'}")
        models = self.cfg.get("models_dir") or config.DEFAULTS["models_dir"]
        mp = Path(str(models))
        lines.append(f"模型目录：{mp}　{'在' if mp.is_dir() else '不在这台机器上'}")
        # 用已经建好的那张表：重建一次要给每台量目录大小（ComfyUI 的 venv 几万文件），
        # 自检不该为了一句「有没有装」把界面挂住。
        items = self._items or self._briefs()
        for d in items:
            cur = d.get("current") or {}
            if not d["installed"]:
                lines.append(f"· {d['label']}：没装版本")
            elif not cur:
                lines.append(f"· {d['label']}：装了 {len(d['versions'])} 版，但还没选当前版")
            elif not cur.get("server_ok"):
                lines.append(f"· {d['label']}：当前 {cur['dir']}，但 exe 不在——"
                             f"这一版解压不完整")
            else:
                st = self._states.get(d["name"], ("down", ""))[0]
                lines.append(f"· {d['label']}：当前 {cur['dir']}，"
                             f"端口 {d['port'] or '—'}，{ '在跑' if st == 'ok' else '没起'}")
            r = rdy.check(d["name"], self.mgr, self.reg)
            if r["files"]:
                bad = len(r["missing"])
                lines.append("　　└ 模型"
                             + (f" {len(r['files']) - bad}/{len(r['files'])} 就位"
                                if bad else f" {len(r['files'])}/{len(r['files'])} 就位")
                             + (f"，缺：{r['missing_text']}" if bad else ""))
            else:
                lines.append("　　└ 模型：这台清单没写文件型参数（模型归它自己管）")
        msgs = self.reg.errors()
        if msgs:
            lines.append("清单有错：")
            lines.extend("　" + m for m in msgs)
        QMessageBox.information(self, "环境自检", "\n".join(lines))

    # ---------- 上游与安装（S7m-2c-4b） ----------

    def _check_releases(self) -> None:
        if self._closing:
            return
        if self._chk is not None and self._chk.isRunning():
            return
        rows = []
        for e in self.reg.all():
            rel = e.manifest.release
            if rel is not None:
                rows.append((e.name, rel, e.manifest.binary))
        if not rows:
            self._say("两份清单都没配发布源：引擎包只能手工放进 engines/ 里。")
            return
        for name, _rel, _b in rows:
            card = self.cards.get(name)
            if card is not None:
                card.set_release(None)          # 先回到「正在问…」
        self._chk = _CheckReleases(rows, self.mgr, self)
        self._chk.done.connect(self._on_releases)
        self._chk.start()
        self._say("正在问上游…（GitHub 每小时限量，别连点）")

    def _on_releases(self, res: dict) -> None:
        if self._closing:
            return
        n_new = 0
        for name, info in (res or {}).items():
            if isinstance(info, dict) and not info.get("error") and info.get("newer"):
                n_new += 1
            self._releases[name] = info
            card = self.cards.get(name)
            if card is not None:
                card.set_release(info)
        self._say(f"{n_new} 台有新版本，点「安装」就下。" if n_new
                  else "上游问回来了：都是最新的。")

    def _install(self, name: str) -> None:
        e = self.reg.get(name)
        if e is None or e.manifest.release is None:
            self._say(f"「{name}」的清单里没写 release：只能手工放包")
            return
        info = self._releases.get(name) or {}
        if info.get("error") or not info.get("tag"):
            self._releases.pop(name, None)
            card = self.cards.get(name)
            if card is not None:
                card.set_release({"error": "", "tag": ""})
            self._check_releases()              # 「重试」＝再问一次
            return
        if info.get("have_it"):
            self._say(f"「{name}」{info['tag']} 已经在磁盘上了：点「切换版本…」切过去。")
            return
        if self._dl is not None and self._dl.isRunning():
            self._say("上一台还在装，等它下完再点。")
            return
        self._dl = _Install(e.manifest.release, self.mgr, name, info, e.manifest.binary, self)
        self._dl.progress.connect(self._on_dl_progress)
        self._dl.done.connect(self._on_installed)
        card = self.cards.get(name)
        if card is not None:
            card.set_progress(0, int(info.get("total") or 1), 0, "")
        self._dl.start()
        self._say(f"开始装「{name}」{info['tag']}：共 {ov.fmt_size(info.get('total'))}，"
                  f"从镜像下（原生太慢）。装完自动切过去、顺手清掉更旧的版本。")

    def _on_dl_progress(self, name, done, total, speed, asset) -> None:
        if self._closing:
            return
        card = self.cards.get(name)
        if card is not None:
            card.set_progress(done, total, speed, asset)

    def _on_installed(self, name, ok, detail, tag) -> None:
        if self._closing:
            return
        card = self.cards.get(name)
        if not ok:
            if card is not None:
                card.set_install_failed(detail)
            self._say(f"「{name}」没装成：{detail}")
            return
        old = dict(self._releases.get(name) or {})
        old.update({"tag": tag, "newer": False, "have_it": True})
        old.pop("error", None)
        self._releases[name] = old
        if card is not None:
            card.set_install_done(tag)
        # 装完就切、顺手清旧版、在跑就重启——三件事都在后台做（要删几百 MB 目录）
        e = self.reg.get(name)
        rel = e.manifest.release if e is not None else None
        variant = rel.variant if rel is not None else ""
        running = self.host.alive(name) or self._states.get(name, ("down", ""))[0] == "ok"
        self._after = _AfterInstall(self.mgr, self.host, name, tag, variant,
                                    e.manifest.binary if e is not None else "",
                                    running, keep=KEEP_VERSIONS, parent=self)
        self._after.done.connect(self._on_after_install)
        self._after.start()
        self._say(f"「{name}」{tag} 装好了（{ov.fmt_size(old.get('total'))}）："
                  f"正在切过去{'、清旧版、重启引擎' if running else '、清旧版'}…")

    def _on_after_install(self, name, res: dict) -> None:
        if self._closing:
            return
        res = res or {}
        err = res.get("error") or ""
        if not res.get("activated"):
            self._say(f"「{name}」装好了但没切过去：{err or '指针没写成功'}")
            return
        self._rebuild()
        _notify_changed(name, "install")
        bits = [f"「{name}」已切到 {res.get('tag')}"]
        dropped = res.get("dropped") or []
        if dropped:
            bits.append(f"清掉旧版 {len(dropped)} 个（{', '.join(dropped)}）")
        if res.get("restarted"):
            bits.append("引擎重启好了，等端口应答")
        elif res.get("was_running") and err:
            bits.append(f"重启没成功：{err}")
        elif res.get("was_running"):
            bits.append("重启好了")
        else:
            bits.append("下次「启动」就按这一版跑")
        self._say("；".join(bits) + "。")
        if res.get("restarted"):
            self._probe_now()

    # ---------- 模型补齐（S7m-2c-13r） ----------

    def _models_install(self, name: str) -> None:
        """卡上「补齐」：把这台缺的那几个权重按清单下到 models_dir 里。

        单开一条线程（`_ModelInstall`）而不是塞进下载队列那页：那一页是「我自己贴
        直链」用的，任务要人自己加；这里是「清单里写死了哪一份」，点一下就该会自己跑。
        下完广播 `engine.changed`，出图页 / 出视频页那边当场消掉红字。
        """
        if self._mdl is not None and self._mdl.isRunning():
            self._say("上一台的模型还在下，等它下完再点。")
            return
        st = mp.status(name, self.cfg)
        need = st.get("need") or []
        if not need:
            self._say(f"「{name}」要的模型都在位（{st.get('size_text')}）。")
            self._rebuild()
            return
        total = sum(int(i.get("size") or 0) for i in need)
        card = self.cards.get(name)
        if card is not None:
            card.set_models_progress(0, total, 0, "")
        self._mdl = _ModelInstall(need, self.cfg, name, self)
        self._mdl.progress.connect(self._on_models_progress)
        self._mdl.done.connect(self._on_models_done)
        self._mdl.start()
        self._say(f"开始给「{name}」补 {len(need)} 个模型（{ov.fmt_size(total)}）："
                  f"一条一条下，镜像优先，下完按大小与 sha256 校验。")

    def _models_pull(self, name: str) -> None:
        """卡上「填仓库下模型」：清单里没有这台引擎的条目时，人自己去 HF 拿一份。

        #55：`model_packs.json` 的 files 清空之后（#52 的口径是「只认扫到的」），
        「补齐」这条路没有可补的东西了。所以另一颗按钮：手填仓库名 → 列出里面的
        权重与体积 → 挑一份下到模型目录。下完直接重建卡片，模型那一行当场有值。
        """
        if self._pull is not None and getattr(self._pull, "isVisible", lambda: False)():
            self._pull.raise_()
            self._pull.activateWindow()
            return
        from ui.dialogs.model_pull import ModelPullDialog
        dlg = ModelPullDialog(self.cfg, self, why=(
            f"「{name}」要一个 .gguf 才能跑，而模型目录里还没有。"
            "填一个 HF 仓库名（镜像先、官方兜底），下面会列出里面的权重，挑一份下。"))
        self._pull = dlg
        try:
            kit.exec_modal(dlg)
        finally:
            dlg.shutdown()
            self._pull = None
        if not self._closing:
            self._rebuild()

    def _on_models_progress(self, name, done, total, speed, label) -> None:
        if self._closing:
            return
        card = self.cards.get(name)
        if card is not None:
            card.set_models_progress(done, total, speed, label)

    def _on_models_done(self, name, out) -> None:
        if self._closing:
            return
        rows = list(out or ())
        bad = [r for r in rows if not r[0]]
        self._rebuild()                     # 重算在位/缺：卡片换了一张新的
        card = self.cards.get(name)
        if bad:
            ok_n = len(rows) - len(bad)
            if card is not None:
                card.set_models_failed(f"{bad[0][2] or '下载失败'}")
            self._say(f"「{name}」补模型：{ok_n} 个成了、{len(bad)} 个没成——"
                      f"{bad[0][1]}：{bad[0][2]}。点「重试」再来一次，已下完的不会重下。")
            return
        _notify_changed(name, "models")     # 让出图页/出视频页当场重算
        st = mp.status(name, self.cfg)
        left = st.get("need") or []
        self._say(f"「{name}」的模型补齐了（{len(rows)} 个，{st.get('size_text')}）。"
                  + (f"清单里还有 {len(left)} 个没到位（{st.get('need_size_text')}）。"
                     if left else "现在点「启动」就能出活。"))

    # ---------- 收工 ----------

    def shutdown(self, ms: int = 3000, quick_ms: int = 800) -> None:
        """关页/退出前把后台线程叫住：线程还在跑就被析构，Qt 会把整个进程带走。

        两档等（S8-1 #8）：`quick_ms` 给「丢了也无所谓」的那类——探活、问上游
        版本、算目录大小，下次开页自会重来，没必要为它们把关窗卡几秒；`ms` 留给
        真在动盘的那类（装引擎 / 补模型 / 切换 / 卸载），等不到就交给退出链路兜底
        （下载可续传，半个文件不会白下）。
        """
        self._closing = True
        for t in (getattr(self, "_timer", None), getattr(self, "_tick", None)):
            if t is not None:
                t.stop()
        for t in (self._probe, self._chk, getattr(self, "_sz", None)):
            if t is not None and t.isRunning():
                if hasattr(t, "stop"):
                    t.stop.set()                 # 台与台之间就会收，不必等满超时
                t.wait(quick_ms)
        for t in (self._dl, self._mdl, self._after, getattr(self, "_un", None)):
            if t is not None and t.isRunning():
                if hasattr(t, "stop"):
                    t.stop.set()                 # 让它自己收尾，别硬 kill
                t.wait(ms)
        if getattr(self, "bar", None) is not None:
            self.bar.shutdown()
        # 下载队列那页有自己的线程：关这一页时给它一个收尾的机会（任务本身不会被杀）
        dlg = getattr(self, "_dlg", None)
        if dlg is not None:
            dlg.shutdown()
            self._dlg = None
        # 引擎不在这里关：句柄在 EngineHost（进程级），关页只关自己的线程。
        # 壳真退出时才由 MainWindow.closeEvent 调 host.shutdown()。

    def closeEvent(self, e) -> None:            # noqa: N802
        self.shutdown()
        super().closeEvent(e)


def open_engine_center(cfg: dict, parent=None, on_switch=None) -> "EngineCenter":
    """开一页，别模态：起完引擎还得回来看顶栏那盏灯。"""
    dlg = EngineCenter(cfg, parent, on_switch=on_switch)
    dlg.setAttribute(Qt.WA_DeleteOnClose, True)
    dlg.show()
    return dlg


__all__ = ["EngineCenter", "open_engine_center"]
