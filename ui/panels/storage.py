"""存储页：数据有多大、哪些是可以清的。

用户不是程序员，这一页只回答两个问题——**占了多少**、**能不能清**。
所以只有两块：一块「附件」，一块「浏览器档案」，各自三行数字、一颗按钮。

两块清的东西性质不一样，说法也不一样：
  · 附件——删会话留下的孤儿图，**删了就真没了**（旧对话里那块变成「这张图已经找不到了」）
  · 浏览器缓存——网页缓存/组件包/崩溃现场，**删了浏览器自己重建**，登录态和扩展一个不动

都不自动清、不后台清：这两下都会真删磁盘上的东西，必须本人看过数字再按。

算得慢（附件 0.6 秒、档案 0.6 秒、整个 data 0.3 秒），所以分三步算、算一步画一步，
不然点进这一页会愣住一两秒像卡死。切到这一页才开始算，不预扫。
"""
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QMessageBox,
                               QPushButton, QVBoxLayout, QWidget)

from core import attach, config, profile, store


def _size(n: int) -> str:
    n = max(0, int(n or 0))
    if n >= 1024 ** 3:
        return f"{n / 1024 ** 3:.2f} GB"
    if n >= 1024 ** 2:
        return f"{n / 1024 ** 2:.1f} MB"
    if n >= 1024:
        return f"{n / 1024:.0f} KB"
    return f"{n} B"


def _dir_bytes(p: Path) -> int:
    total = 0
    try:
        for f in p.rglob("*"):
            try:
                if f.is_file():
                    total += f.stat().st_size
            except OSError:
                continue
    except OSError:
        return total
    return total


def _card() -> tuple:
    """一块白底卡片（跟其它页的 panel 一个样）。返回 (frame, layout)。"""
    box = QFrame()
    box.setObjectName("panel")
    lay = QVBoxLayout(box)
    lay.setContentsMargins(12, 10, 12, 10)
    lay.setSpacing(6)
    return box, lay


def _label(text: str, name: str = "muted") -> QLabel:
    lb = QLabel(text)
    lb.setObjectName(name)
    lb.setWordWrap(True)
    return lb


class StoragePanel(QWidget):
    """设置页第四页「存储」。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._info = {"total": 0, "total_bytes": 0, "orphans": 0,
                      "orphan_bytes": 0, "files": []}
        self._prof = {}
        self._n_sess = 0
        self._total_data = 0

        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 14, 14, 14)
        lay.setSpacing(10)

        # ---------- 附件 ----------
        card1, c1 = _card()
        self.where = _label("", "muted")
        self.where.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.big = _label("正在统计…", "panelTitle")
        self.dead = _label("", "muted")
        for w in (self.where, self.big, self.dead):
            c1.addWidget(w)

        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        self.rescan = QPushButton("重新统计")
        self.rescan.setObjectName("ghost")
        self.rescan.clicked.connect(self.refresh)
        self.clean = QPushButton("清掉没人用的")
        self.clean.setObjectName("ghost")
        self.clean.setToolTip("只删「会话都删了、却还占着地方」的附件；在用的一个不动")
        self.clean.clicked.connect(self._clean)
        row.addWidget(self.rescan)
        row.addWidget(self.clean)
        row.addStretch(1)
        c1.addLayout(row)

        self.verdict = _label("", "noticeOk")
        self.verdict.hide()      # 空着也是一条 2px 蓝边（noticeOk 自带左边框），先藏
        c1.addWidget(self.verdict)
        lay.addWidget(card1)

        # ---------- 浏览器档案 ----------
        card2, c2 = _card()
        self.pbig = _label("正在统计…", "panelTitle")
        self.pclear = _label("", "muted")
        self.pkeep = _label("", "muted")
        self.pstate = _label("", "muted")
        for w in (self.pbig, self.pclear, self.pkeep, self.pstate):
            c2.addWidget(w)

        prow = QHBoxLayout()
        prow.setContentsMargins(0, 0, 0, 0)
        prow.setSpacing(8)
        self.pclean = QPushButton("清浏览器缓存")
        self.pclean.setObjectName("ghost")
        self.pclean.setToolTip("只清网页缓存 / 组件包 / 崩溃现场；登录态和扩展一个不动")
        self.pclean.clicked.connect(self._clean_profile)
        prow.addWidget(self.pclean)
        prow.addStretch(1)
        c2.addLayout(prow)

        self.pverdict = _label("", "noticeOk")
        self.pverdict.hide()
        c2.addWidget(self.pverdict)
        lay.addWidget(card2)

        tip = _label(
            "附件：删对话只删聊天记录，图还留在盘上——这里清的就是那些「对话已经没了、"
            "却还占着地方」的图。刚存 24 小时内的不动；清掉后旧对话里会显示"
            "「这张图已经找不到了」，删了找不回来。\n"
            "浏览器档案：这是本程序自己那份（不是你的 Edge）。清的只有缓存，"
            "登录态 / 装过的扩展 / 历史一个不碰；代价只是下次打开网页慢一点。"
        )
        lay.addWidget(tip)
        lay.addStretch(1)

        self._loaded = False

    def showEvent(self, ev):
        super().showEvent(ev)
        if not self._loaded:
            self._loaded = True
            self.refresh()

    # ---------- 算（分三步，算一步画一步，别让界面愣住）----------

    def refresh(self) -> None:
        self.where.setText(f"数据都在这里：{config.data_dir()}")
        self.big.setText("正在统计…")
        self.pbig.setText("正在统计…")
        QTimer.singleShot(0, self._async1)

    def refresh_now(self) -> None:
        """一口气算完（测试与排查用；正常界面走分步，每步之间让界面画一帧）。"""
        self._step1()
        self._step2()
        self._step3()

    def _async1(self) -> None:
        self._step1()
        QTimer.singleShot(0, self._async2)

    def _async2(self) -> None:
        self._step2()
        QTimer.singleShot(0, self._step3)

    def _step1(self) -> None:
        self._info = attach.inventory()
        try:
            self._n_sess = len(store.list_meta(limit=10000))
        except Exception:
            self._n_sess = 0
        self._render_attach()

    def _step2(self) -> None:
        self._prof = profile.stats()
        self._render_profile()

    def _step3(self) -> None:
        self._total_data = _dir_bytes(config.data_dir())
        self._render_total()

    # ---------- 画 ----------

    def _render_attach(self) -> None:
        info = self._info
        # 第一段自己记住，等第三段量完 data 目录再拼到前头（别在旧文本上再拼一次）
        self._attach_line = (
            f"会话 {self._n_sess} 个　·　附件 {_size(info['total_bytes'])}"
            f"（{info['total']} 张）"
        )
        self.big.setText(self._attach_line)
        if info["orphans"]:
            extra = (f"；另有 {info['young']} 张是最近一天的，先留着"
                     if info.get("young") else "")
            self.dead.setText(
                f"其中 {info['orphans']} 张没有任何会话在用了，"
                f"白占 {_size(info['orphan_bytes'])}{extra}"
            )
        elif info.get("young"):
            # 「没人引用」和「在用」不是一回事：宽限期里的图不敢删，但也别假装它在用
            self.dead.setText(
                f"眼下没有能清的：{info['young']} 张（{_size(info['young_bytes'])}）"
                "是最近 24 小时内生成的，先留着——怕误删正在对话里的图，过一天再来看"
            )
        else:
            self.dead.setText("附件都在用，没有可以清的")
        self.clean.setEnabled(bool(info["orphans"]))
        self.clean.setText(f"清掉没人用的（{info['orphans']} 张）"
                           if info["orphans"] else "清掉没人用的")

    def _render_total(self) -> None:
        line = getattr(self, "_attach_line", "")
        self.big.setText(f"整个 data 目录 {_size(self._total_data)}　·　{line}")

    def _render_profile(self) -> None:
        p = self._prof
        if not p.get("exists"):
            self.pbig.setText("还没有浏览器档案（第一次开浏览器才有）")
            self.pclear.setText("")
            self.pkeep.setText("")
            self.pstate.setText("")
            self.pclean.setEnabled(False)
            return

        self.pbig.setText(f"浏览器档案 {_size(p['total_bytes'])}"
                          f"（本程序自己那份，不是你的 Edge）")
        if p["clear_bytes"]:
            self.pclear.setText(
                f"能清的 {_size(p['clear_bytes'])}（{p['clear_dirs']} 处）："
                "网页缓存、脚本编译缓存、组件包、崩溃现场——删了它自己重建"
            )
        else:
            self.pclear.setText("缓存已经是空的了")
        if p["keeps"]:
            names = "、".join(f"{k} {_size(v)}" for k, v in p["keeps"][:2])
            self.pkeep.setText(
                f"不敢动的 {_size(p['keep_bytes'])}：{names} 等"
                "（登录态 / 扩展 / 历史在里面）")
        else:
            self.pkeep.setText(f"不敢动的 {_size(p['keep_bytes'])}：登录态、扩展、历史")
        if p["state"]:
            self.pstate.setText("登录态还在：" + " / ".join(p["state"]))
        else:
            self.pstate.setText("档案里没找到登录态标志物——可能还没登过，也可能被清过")
        self.pclean.setEnabled(bool(p["clear_bytes"]))

    # ---------- 清 ----------

    def _clean(self) -> None:
        info = attach.inventory()          # 按下去那一刻现算，别拿几分钟前的数删
        n, mb = info["orphans"], _size(info["orphan_bytes"])
        if not n:
            self.refresh()
            return
        ans = QMessageBox.question(
            self, "清掉没人用的附件",
            f"这 {n} 张图（{mb}）没有任何会话在用了。\n\n"
            "删掉之后它们就回不来了——旧对话里提到它们的位置会显示"
            "「这张图已经找不到了」。\n\n要我删吗？",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if ans != QMessageBox.Yes:
            return
        got = attach.sweep(dry_run=False)
        self._info = attach.inventory()
        self._render_attach()
        self._render_total()
        self.verdict.show()
        if got["removed"]:
            self.verdict.setText(
                f"✓ 清掉 {got['removed']} 张，腾出 {_size(got['orphan_bytes'])}")
        else:
            self.verdict.setText("没删成——文件可能正被别的程序占着，稍后再试")

    def _clean_profile(self) -> None:
        p = profile.stats()
        if not p.get("clear_bytes"):
            self.refresh()
            return
        ans = QMessageBox.question(
            self, "清浏览器缓存",
            f"能清的是 {_size(p['clear_bytes'])}（{p['clear_dirs']} 处）的网页缓存、"
            "组件包和崩溃现场。\n\n"
            "登录态、装过的扩展、历史记录一个都不动；代价只是下次打开网页慢一点。\n\n"
            "要我清吗？",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if ans != QMessageBox.Yes:
            return
        got = profile.clear(dry_run=False)
        self._prof = profile.stats()
        self._render_profile()
        self._render_total()
        self.pverdict.show()
        if not got["state"]:
            self.pverdict.setObjectName("notice")     # 红字：登录态真没了就别装作没事
            self.pverdict.style().unpolish(self.pverdict)
            self.pverdict.style().polish(self.pverdict)
            self.pverdict.setText("⚠ 清完没找到登录态标志物——下次用浏览器可能要重新登")
        else:
            self.pverdict.setText(
                f"✓ 清掉 {_size(got['freed'])}，登录态还在（{' / '.join(got['state'])}）")
