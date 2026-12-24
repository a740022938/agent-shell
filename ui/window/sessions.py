"""会话管理：新建 / 切换 / 删除、视图重置、会话元数据与侧栏刷新。

换场必须清干净：草稿、附件、提示、预览、上下文账都不跨场留；删除会话只认
data\\artifacts\\<会话id> 这个专用目录，目录外的文件一个不碰。
"""
from PySide6.QtWidgets import QMessageBox

from core import artifacts, store

from ui.window.controls import _human_size


class SessionMixin:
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
        # 观察窗是常驻浮窗、实例复用：换场时把上一条自治任务的流水 / 概览 /
        # 计划树一并复位，避免两条任务串在同一个窗里（清画面不清任务账）。
        obs = getattr(self, "observer", None)
        if obs is not None:
            obs.reset_session()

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
