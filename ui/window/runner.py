"""发送与执行线程、重发/编辑、停止收尾、输入自增高，以及自治长程任务。

执行线程跑 agent.run()；发新消息和断点续跑共用 `_spawn_worker`。自治任务是
独立会话，规划→验收→回炉直到收工，跑在独立的 AutonomousWorker 上。
"""
import time

from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import QInputDialog, QMessageBox

from core import attach, journal, store
from core.autonomous import task as auto_task
from core.logging import log
from core.session import Session

from ui.autonomous_worker import AutonomousWorker

# 状态文案（与面板口径一致），恢复选择框 / 确认框共用。
_AUTO_STATE_TEXT = {
    auto_task.IDLE: "待启动", auto_task.PLANNING: "规划中",
    auto_task.AWAITING: "等你确认验收标准", auto_task.RUNNING: "执行中",
    auto_task.CHECKING: "验收中", auto_task.REWORK: "回炉修复",
    auto_task.DONE: "验收通过", auto_task.BLOCKED: "已拦截",
    auto_task.STOPPED: "已停止", auto_task.FAILED: "异常终止",
}


class RunnerMixin:
    # ---------- 自治长程任务 ----------

    def _start_autonomous(self):
        """左侧入口：有未完成任务时先选「恢复 / 删除 / 新建」，否则直接开新任务。"""
        if self._busy():
            return
        active = auto_task.list_active()
        if active:
            choice = self._pick_resume_target(active)
            if choice is None:
                return
            if choice:                      # 非空 tid → 恢复或删除已有任务
                action = self._confirm_resume_or_delete(choice)
                if action == "cancel":
                    return
                if action == "delete":
                    self._delete_autonomous(choice)
                    return
                self._resume_autonomous(choice)
                return
            # 空串 → 落到新建
        self._open_new_autonomous()

    def _confirm_resume_or_delete(self, tid: str) -> str:
        """选中一条已有任务后：恢复 / 删除 / 取消。返回 resume/delete/cancel。"""
        ans = QMessageBox.question(
            self, "自治任务",
            "这条未完成任务要接着恢复，还是直接删掉？",
            QMessageBox.Yes | QMessageBox.No | QMessageBox.Cancel, QMessageBox.Cancel)
        if ans == QMessageBox.Yes:
            return "resume"
        if ans == QMessageBox.No:
            return "delete"
        return "cancel"

    def _delete_autonomous(self, tid: str) -> None:
        """删除一条自治任务账并刷新面板 / 侧边栏 / 状态栏。"""
        self.ctl.delete_autonomous(tid)
        self.auto_panel.update_task(self.ctl.runtime_task())
        # 账已不存在：计划步骤与进度徽标不能接着挂着上一条旧任务的残留。
        self.plan.clear()
        self.progress_panel.set_badge("")
        self._save_session()
        self._refresh_sidebar()
        self._refresh_status()
        self.status.setText("自治任务已删除")

    def _on_panel_delete_auto(self) -> None:
        """面板「停止并删除」按钮：作用于当前加载的那条自治任务。"""
        task = self.ctl.runtime_task()
        if task and task.get("id"):
            self._delete_autonomous(task["id"])

    def _pick_resume_target(self, active: list) -> str | None:
        """弹选择框：「新建自治任务」或某条未完成任务。返回 tid / "" / None（取消）。"""
        labels = ["＋ 新建自治任务"]
        label_of: dict[str, str] = {}
        for m in active:
            lab = (f"{m['title']} · {_AUTO_STATE_TEXT.get(m['state'], m['state'])}"
                   f" · 第 {m['round']} 轮")
            labels.append(lab)
            label_of[lab] = m["id"]
        label, ok = QInputDialog.getItem(
            self, "未完成的自治任务",
            "上次有未完成任务，选一个恢复，或新建：",
            labels, 0, False)
        if not ok:
            return None
        return label_of.get(label, "")

    def _open_new_autonomous(self):
        """开一个独立自治会话，自动规划→验收→回炉直到收工。"""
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
        self._start_auto_worker(rt)
        self._reset_view()
        self.auto_panel_box.show()
        self.auto_panel_box.set_expanded(True)
        self.auto_panel.update_task(self.ctl.runtime_task())
        self._refresh_sidebar()
        self._refresh_status()
        self.status.setText("自治任务已启动 · 规划中")
        self._open_observer()

    def _resume_autonomous(self, tid: str) -> None:
        """从存盘账恢复一条未完成任务（4.1）。

        先按 session_id 找回原会话（找不回开新会话兜底），装账 + 现场核对，
        弹核对结果交人确认；确认后才起线程，不自动重发初始目标。
        """
        if self._busy():
            return
        try:
            saved = auto_task.load(tid)
        except Exception as e:                    # noqa: BLE001
            self.chat.append_error(f"任务载入失败：{e}")
            return

        sid = saved.get("session_id") or ""
        sess = None
        if sid:
            try:
                sess = store.load(sid)
            except Exception:                    # noqa: BLE001
                sess = None
        if sess is None:
            sess = Session()
        self._save_session()
        self.ctl.load_session(sess)
        self._last_error = ""

        try:
            rt = self.ctl.resume_autonomous(tid)
        except Exception as e:                    # noqa: BLE001
            # controller 层二次装账 / 终态 / 非法 id / 坏账抛异常：友好回落，
            # 不起线程、不挂半成品 Runtime；账仍留面板，下次可再进来。
            self.ctl.runtime = None
            self.chat.append_error(f"任务恢复失败：{e}")
            self.auto_panel_box.show()
            self.auto_panel.update_task(saved)
            self._refresh_sidebar()
            self._refresh_status()
            self.status.setText("自治任务恢复失败 · 未推进")
            return

        task = rt.task
        chk = rt.resume_check or {}
        present = chk.get("present") or []
        missing = chk.get("missing") or []
        miss_lines = [f"· {m.get('path', '')}（{m.get('reason', '')}）"
                      for m in missing[:5]]
        msg = (f"已恢复任务：{task['title']}\n"
               f"状态：{_AUTO_STATE_TEXT.get(task['state'], task['state'])} · "
               f"第 {task['round']} 轮 · 回炉 {task['rework']} 次\n"
               f"现场核对：产物 {len(present)} 个在 / {len(missing)} 个缺")
        if miss_lines:
            msg += "\n\n缺失：\n" + "\n".join(miss_lines)
        msg += "\n\n从上次断点接着推进？（不会重发初始目标）"

        go = QMessageBox.question(
            self, "恢复自治任务", msg,
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if go != QMessageBox.Yes:
            # 取消：留账在面板，不起线程；下次点自治任务还能再进来。
            self.auto_panel_box.show()
            self.auto_panel.update_task(task)
            self._sync_plan_from_task(task)
            self._refresh_sidebar()
            self._refresh_status()
            self.status.setText("自治任务已挂起 · 未推进")
            return

        self._start_auto_worker(rt)
        self._reset_view()
        self.auto_panel_box.show()
        self.auto_panel_box.set_expanded(True)
        self.auto_panel.update_task(task)
        self._sync_plan_from_task(task)
        self._refresh_sidebar()
        self._refresh_status()
        self.status.setText("自治任务已恢复 · 接着推进")
        self._open_observer()
        # 规划轮事件不重发：从任务账回填观察窗计划树，状态取执行轮回写后的最新值。
        self.observer.set_plan(task.get("plan") or [])

    def _start_auto_worker(self, rt) -> None:
        """把自治运行时挂上后台线程并接好事件信号（新建 / 恢复共用）。"""
        self.auto_worker = AutonomousWorker(rt, self)
        rt.emit = self.auto_worker.event.emit
        # 过程事件（思考 / 工具步 / 正文 / 产物）走的是 agent.emit，不是 rt.emit。
        # 这里必须把 agent.emit 也接到本线程信号，否则它落到旧普通 worker 的
        # 信号（已 finished 断连），主区和观察窗都收不到自治轮的过程流水。
        self.agent.emit = self.auto_worker.event.emit
        self.auto_worker.event.connect(self._on_event)
        self.auto_worker.finished_task.connect(self._on_auto_finished)
        self.auto_worker.start()

    def _ask_acceptance(self) -> None:
        """规划结束、等用户确认验收标准。确认后沿用，回炉不放宽。"""
        if not self.ctl.runtime:
            return
        cmd, ok = QInputDialog.getMultiLineText(
            self, "确认验收标准",
            "这条命令在本轮专用目录跑通、只收集本轮专属测试且全绿，才算完成（可改）。"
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
            # 收尾口径和普通一轮一致：记上次调用结果、清错误标记与顶栏步骤行
            self._on_finished()
            self.status.setText(f"自治任务 · {task['state']}")
            self._push_notification("auto", "自治任务结束",
                                    task.get("result", {}).get("summary") or task["state"])

    # ---------- 发送 / 执行线程 ----------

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
        self.worker = self._build_worker(self.agent)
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

    def _pickup_autonomous(self) -> None:
        """开机扫一眼有没有未完成的自治任务。

        只提示、不自动续跑：自治轮里可能有副作用操作，自动重放风险大，
        必须由人点「自治任务」进来选目标、看过现场核对结果后再推进。
        """
        if self._busy():
            return
        if not (self.cfg.get("resume_auto", True)):
            return
        active = auto_task.list_active()
        if not active:
            return
        line = f"上次有 {len(active)} 个未完成自治任务，点 🤖 自治任务选择恢复"
        log(line)
        self.status.setText(line)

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

    # ---------- 停止 / 收尾 ----------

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
