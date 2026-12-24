"""模型 / 服务商 / 权限切换，以及外观主题切换。

模型菜单是全窗口唯一换端点、换模型名的入口；不启停进程。主题分「当前配色」和
「用户偏好」两份，锁定的偏好不被系统换主题冲掉。
"""
import threading

from PySide6.QtCore import QEvent, QTimer
from PySide6.QtWidgets import QApplication, QMenu

from core import config, discover, engine, tools
from ui import theme


class ModelMenuMixin:
    # ---------- 外观 / 主题 ----------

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
        tb = getattr(self, "topbar", None)
        if tb is not None and hasattr(tb, "restyle"):
            tb.restyle()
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

    # ---------- 换模型：全窗口只有一个入口 ----------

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
        handwritten = list(act.get("models") or [])
        probed = (getattr(self, "_probe_models", None) or {}).get(act["name"], [])
        names = discover.merge_models(handwritten, probed)
        probed_set = set(probed)
        m.addAction("⟳ 刷新接口可用模型").triggered.connect(self._refresh_models)
        for name in names:
            label = ("✓ " if name == act["model"] else "　　") + config.short_model(name)
            if name in probed_set and name not in handwritten:
                label += "  ·新"
            a = m.addAction(label)
            a.triggered.connect(lambda _=False, n=name: self._pick_model(n))
        if not names:
            m.addAction("（这一家还没配模型）").setEnabled(False)

        m.addSeparator()
        self._theme_menu(m)
        m.addAction("去设置里改…").triggered.connect(self._settings)
        return m

    def _pick_external(self, name: str) -> None:
        """点菜单切到另一个本机端点：后台探活，不阻塞界面。

        服务活着没一问便知；但 `engine.health` 有 2 秒超时，放主线程点菜单会卡一下，
        所以跟其他探针一样丢后台线程，结果经 `ext_ready` 回主线程再决定切不切。
        启动它不归这个程序：那是启动器或插头的事。
        """
        if name == (self.cfg.get("provider") or ""):
            self._note(f"已经在用 {name} 了")
            return
        if self._ext_probing:
            self._note("正在检查另一个端点，稍等再切")
            return
        e = (self.cfg.get("providers") or {}).get(name) or {}
        label = str(e.get("label") or name)
        base = str(e.get("base_url") or "")
        if not base:
            self._note(f"{label} 没填接口地址，先去设置里填")
            return
        self._ext_probing = True
        self._ext_pending = name
        self._note(f"正在检查 {label} 是否在运行…")

        def work():
            try:
                h = engine.health(base)
            except Exception as e:                      # noqa: BLE001 探活不把界面带崩
                h = {"state": "error", "detail": str(e), "code": 0}
            self.ext_ready.emit(name, h)

        threading.Thread(target=work, daemon=True).start()

    def _on_external_ready(self, name: str, h: dict) -> None:
        """后台探活结果回主线程：按状态决定切不切。"""
        self._ext_probing = False
        if name != self._ext_pending:          # 等待期间又选了别的端点，这次结果作废
            return
        self._ext_pending = ""
        e = (self.cfg.get("providers") or {}).get(name) or {}
        label = str(e.get("label") or name)
        base = str(e.get("base_url") or "")
        state = h.get("state")
        if state == "down":
            self._note(f"{label} 没在跑（{base} 连不上），先用启动器把它起起来")
            return
        if state == "loading":
            self._note(f"{label} 正在加载模型，等它就绪再切")
            return
        if self.cfg.get("provider") == name:
            return
        self.cfg["provider"] = name
        applied = self._after_switch()
        self._save_cfg()
        self._sync_bar()
        self._refresh_status()
        ctx_k = int((self.cfg.get("context") or {}).get("max_tokens", 0)) // 1000
        tail = f" · 窗口 {ctx_k}K" if applied else ""
        self._note(f"已切到 {label} · 立刻生效{tail}")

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
        prov = self.cfg.setdefault("providers", {}).setdefault(act["name"], {})
        models = prov.setdefault("models", [])
        if name not in models:
            models.append(name)      # 探测到的新模型，选中后并入清单，重启后还在
        prov["model"] = name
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

    # ---------- 接口探测模型清单（手动刷新，后台不卡界面） ----------

    def _refresh_models(self) -> None:
        """点菜单里的刷新：问接口自己有哪些模型名，失败回退手写清单。"""
        p = self._active()
        base = str(p.get("base_url") or "")
        if not base:
            self._note("还没填接口地址，先去设置里填")
            return
        key = p.get("api_key") or ""
        name = p["name"]

        def work():
            try:
                names = discover.safe_list_models(base, key)
            except Exception:                          # noqa: BLE001
                names = []
            self.models_ready.emit(name, names)

        threading.Thread(target=work, daemon=True).start()

    def _on_models_ready(self, name: str, names: list) -> None:
        cache = getattr(self, "_probe_models", None) or {}
        cache[name] = list(names or [])
        self._probe_models = cache
        handwritten = ((self.cfg.get("providers") or {}).get(name) or {}).get("models") or []
        if not names:
            self._note("接口没返回模型清单，仍用手写列表（检查地址 / Key / 服务是否在跑）")
            return
        fresh = [n for n in names if n not in handwritten]
        tail = f"，新到 {len(fresh)} 个" if fresh else "，和手写清单一致"
        self._note(f"接口返回 {len(names)} 个模型{tail}，重新点开菜单可见")

    def _after_switch(self) -> bool:
        """换了服务商或模型：套用那档窗口，并把估算比例换成它自己那一份。

        返回有没有套到专门的窗口（没记过就沿用全局值）。
        """
        p = self._active()
        applied = config.apply_model_ctx(self.cfg, p["name"], p["model"])
        self.ctl.sync_runtime_cfg(self.cfg, p)
        # 换了端点：旧探针的防重入标志别带过来，免得新端点再也探不起来
        self._served_probing = False
        self._health_probing = False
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
