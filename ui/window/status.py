"""顶栏 / 状态条 / 运行信息 / 任务面板同步。

灯答「能不能发消息」，中间行答「这一轮跑到哪」；运行信息面板退休但对象留着，
方法照常写。任务面板只在任务表 / 流程目录指纹变了才重建。
"""
from core import config, flows, jobs, ocr, tools
from ui import theme

from ui.window.controls import _tiny


class StatusMixin:
    # ---------- 控制条 / 顶栏 ----------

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
        ui = self.cfg.get("ui") or {}
        if "thinking" not in ui:
            key = "off"
        elif ui["thinking"] in ("auto", None):
            key = "auto"
        elif ui["thinking"]:
            key = "on"
        else:
            key = "off"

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

    # ---------- 状态条 / 运行信息 ----------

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
