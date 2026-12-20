"""存储页：数据有多大、哪些是可以清的。

用户不是程序员，这一页只回答两个问题——**占了多少**、**能不能清**。
所以只放三行数字和两颗按钮，不摆表格、不列文件名。

清的对象只有一个：**没人认领的附件**。删会话只删 json，图还躺在
`data/attachments` 里（同内容同 id 的仓库，只会涨不会落）。判定规则在
`core.attach.inventory`：宽进严出 + 24 小时内新图不动，宁可多留也不误删。

不自动清、不后台清：这一下会真的删掉磁盘上的图，必须本人看过数字再按。
"""
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QMessageBox,
                               QPushButton, QVBoxLayout, QWidget)

from core import attach, config, store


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


class StoragePanel(QWidget):
    """设置页「存储」：一行位置、三行数字、两颗按钮。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._info = {"total": 0, "total_bytes": 0, "orphans": 0,
                      "orphan_bytes": 0, "files": []}

        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 14, 14, 14)
        lay.setSpacing(10)

        self.where = QLabel("")
        self.where.setObjectName("muted")
        self.where.setWordWrap(True)
        self.where.setTextInteractionFlags(Qt.TextSelectableByMouse)

        self.big = QLabel("")
        self.big.setObjectName("panelTitle")

        self.dead = QLabel("")
        self.dead.setObjectName("muted")
        self.dead.setWordWrap(True)

        self.verdict = QLabel("")
        self.verdict.setObjectName("noticeOk")
        self.verdict.setWordWrap(True)
        self.verdict.hide()      # 空着也是一条 2px 蓝边（noticeOk 自带左边框），先藏

        # 数字收在一块面板里：三行散在空白上也读得懂，但不像一页东西
        card = QFrame()
        card.setObjectName("panel")
        cl = QVBoxLayout(card)
        cl.setContentsMargins(12, 10, 12, 10)
        cl.setSpacing(6)
        for w in (self.where, self.big, self.dead):
            cl.addWidget(w)
        lay.addWidget(card)
        lay.addWidget(self.verdict)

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
        lay.addLayout(row)

        tip = QLabel(
            "删对话只删聊天记录，图还留在盘上——这里清的就是那些「对话已经没了、"
            "却还占着地方」的图。\n"
            "刚存下 24 小时内的先不动（怕把还没落盘的对话删了）；在用的一个不碰。\n"
            "清掉之后，旧对话里那些位置会显示「这张图已经找不到了」，删了找不回来。"
        )
        tip.setObjectName("muted")
        tip.setWordWrap(True)
        lay.addWidget(tip)
        lay.addStretch(1)

        # 启动时不预扫：这一页要盘 1600 多张附件 + 整个 data 目录，实测 0.6~1 秒，
        # 摆在其它页签背后白等不值。切到这一页才现算（只算一次，之后按按钮重算）。
        self._loaded = False
        self.big.setText("正在统计…")

    def showEvent(self, ev):
        super().showEvent(ev)
        if not self._loaded:
            self._loaded = True
            QTimer.singleShot(0, self.refresh)

    # ---------- 算 ----------

    def refresh(self) -> None:
        data = config.data_dir()
        self.where.setText(f"数据都在这里：{data}")

        info = attach.inventory()
        self._info = info
        try:
            n_sess = len(store.list_meta(limit=10000))
        except Exception:
            n_sess = 0
        total_data = _dir_bytes(data)

        self.big.setText(
            f"整个 data 目录 {_size(total_data)}　·　会话 {n_sess} 个　·　"
            f"附件 {_size(info['total_bytes'])}（{info['total']} 张）"
        )
        if info["orphans"]:
            self.dead.setText(
                f"其中 {info['orphans']} 张没有任何会话在用了，"
                f"白占 {_size(info['orphan_bytes'])}"
            )
        else:
            self.dead.setText("附件都在用，没有可以清的")
        self.clean.setEnabled(bool(info["orphans"]))
        self.clean.setText(f"清掉没人用的（{info['orphans']} 张）"
                           if info["orphans"] else "清掉没人用的")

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
        self.refresh()
        self.verdict.show()
        if got["removed"]:
            self.verdict.setText(
                f"✓ 清掉 {got['removed']} 张，腾出 {_size(got['orphan_bytes'])}")
        else:
            self.verdict.setText("没删成——文件可能正被别的程序占着，稍后再试")
