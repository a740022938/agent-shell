"""后台预热与探活：MCP、本地搜索、服务端实跑模型、本地端口探活。

全部丢后台线程，子线程只发信号回主线程；信号定义在 MainWindow 类上。
"""
import threading

from core import config, discover, engine, mcp, searxng, tools


class ProbesMixin:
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

    def _probe_served(self) -> None:
        """问一句服务端真跑的是哪个模型。

        必须走后台线程：本地 35B 正在算的时候 /models 也可能等上几百毫秒，
        在主线程里等就是界面白给。规则和 MCP 预热一样，子线程只发信号。
        """
        p = self._active()
        if getattr(self, "_served_probing", False):
            return
        if not self._is_local(p):
            self._served_probing = False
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
            self._health_probing = False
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
