"""执行线程 / 自治线程事件分发，以及审批、提问、目录授权三类人工闸门。

事件是单向的：内核往这里推，这里只负责把它落到对话流、右栏或状态栏，
不反向改内核状态。需要人工拍板的（危险操作、多选提问、目录放行）走模态弹窗，
工作线程在那边等结果。
"""
from core import artifacts, attach, config, events
from core.autonomous import task as auto_task

from ui.dialogs.approval import build as build_approval


class EventsMixin:
    def _on_event(self, ev: dict):
        t = ev.get("type")
        feed = getattr(self, "_feed_observer", None)
        if callable(feed):
            feed(ev)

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
            self._render_plan(ev.get("steps") or [], ev.get("progress", ""),
                              ev.get("note", ""))
            self.status.setText("计划已更新")
            return

        if t == events.TASK_PLAN:
            # 自治规划步骤：事件带结构化 steps；兜底从任务账取，恢复重发不漏。
            task = self.ctl.runtime_task() if getattr(self, "ctl", None) else None
            steps = ev.get("steps")
            if steps is None and task:
                steps = task.get("plan") or []
            self._render_plan(steps or [], note="规划步骤")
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
        elif t == events.IMAGE:
            # 工具回传图（出图 / 截图 / 抽帧）：聊天流出缩略，顺手在右栏放大。
            self.chat.append_images(ev.get("images") or [])
            for aid in (ev.get("images") or []):
                path = attach.local_path(aid)
                if path:
                    self._preview_artifact(path, attach.name_of(aid),
                                           attach.size_of(aid), "image", auto=True)
                    break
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

    def _render_plan(self, steps: list, progress: str = "", note: str = "") -> None:
        """计划面板共用落盘：填步骤、刷新角标；有计划就摊开进度页。"""
        self.plan.set_steps(steps, progress, note)
        self.progress_panel.set_badge(self.plan.progress_text())
        if not self.progress_panel.is_expanded():
            self.progress_panel.set_expanded(True)

    def _sync_plan_from_task(self, task: dict) -> None:
        """从自治任务账回填计划面板（恢复旧任务时规划轮不会重发 TASK_PLAN）。"""
        if not task:
            return
        steps = task.get("plan") or []
        if steps:
            self._render_plan(steps, note="规划步骤")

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

    def _feed_observer(self, ev: dict) -> None:
        """自治会话过程事件转发到独立观察窗；普通聊天会话不喂。

        不按 runtime 是否存在判断：自治收尾后 runtime 仍持有，新开普通会话
        也可能残留，会话 mode 才是准口径。
        """
        obs = getattr(self, "observer", None)
        if obs is None:
            return
        agent = getattr(self, "agent", None)
        sess = getattr(agent, "session", None) if agent else None
        if sess is None or getattr(sess, "mode", "chat") != "autonomous":
            return
        obs.feed(ev)
