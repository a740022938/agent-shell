"""发送与执行线程、重发/编辑、停止收尾、输入自增高，以及自治长程任务。

执行线程跑 agent.run()；发新消息和断点续跑共用 `_spawn_worker`。自治任务是
独立会话，规划→验收→回炉直到收工，跑在独立的 AutonomousWorker 上。
"""
import time

from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import QInputDialog

from core import attach, journal
from core.autonomous import task as auto_task
from core.logging import log
from core.session import Session

from ui.autonomous_worker import AutonomousWorker


class RunnerMixin:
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
