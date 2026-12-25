"""右栏一场两用：进度 ⇄ 预览，右栏宽度记忆与计划区身高适配。

平时右栏是进度（计划 + 任务 + 自治）；出制品时换成预览，✕ 或角标回进度。
宽度拖完停 400ms 才写盘；计划区按内容收高、封顶 150。
"""
from PySide6.QtCore import QEvent, QTimer

from ui.window.controls import MAX_W, MIN_CENTER_W, RIGHT_W


class RightPaneMixin:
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

            # 引用失效（文件被删 / 移走）就不显示这扇回门，别点进去是断源。
            name = (self.preview.title.text()
                    if self.preview.path and self.preview.exists() else "")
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
        引用已失效就清掉残件、回进度页，不翻断源 / 黑框。
        """
        if not self.preview.path:
            return
        if not self.preview.exists():
            self.preview.clear_reference()
            self._show_progress(manual=False)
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
        sizes[1] = max(MIN_CENTER_W, sizes[1] - RIGHT_W)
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
