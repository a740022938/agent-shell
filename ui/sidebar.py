"""左侧导航栏：会话历史列表 + 底部入口。

列表内容是数据驱动的——主窗口给什么就显示什么（store.list_meta 的产物）。
点一项切换会话，右键能删。
"""
import time

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame, QLabel, QListWidget, QListWidgetItem, QMenu, QPushButton,
    QVBoxLayout,
)


def fmt_time(ts: float) -> str:
    if not ts:
        return ""
    t = time.localtime(ts)
    now = time.localtime()
    if (t.tm_year, t.tm_yday) == (now.tm_year, now.tm_yday):
        return time.strftime("%H:%M", t)
    if t.tm_year == now.tm_year:
        return time.strftime("%m-%d %H:%M", t)
    return time.strftime("%Y-%m-%d", t)


class Sidebar(QFrame):
    new_session = Signal()
    settings = Signal()
    mcp_manage = Signal()
    session_selected = Signal(str)
    session_delete = Signal(str)
    autonomous_new = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("sidebar")
        self.setMinimumWidth(150)
        self._guard = False

        v = QVBoxLayout(self)
        v.setContentsMargins(10, 12, 10, 12)
        v.setSpacing(8)

        head = QLabel("会话")
        head.setObjectName("sideTitle")
        v.addWidget(head)

        self.list = QListWidget()
        self.list.setObjectName("sessionList")
        self.list.setFrameShape(QListWidget.NoFrame)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list.setTextElideMode(Qt.ElideRight)   # 长标题末尾省略，不横向滚动
        self.list.setWordWrap(False)
        self.list.currentItemChanged.connect(self._on_current_changed)
        self.list.setContextMenuPolicy(Qt.CustomContextMenu)
        self.list.customContextMenuRequested.connect(self._on_menu)
        v.addWidget(self.list, 1)

        self.hint = QLabel("还没有历史会话")
        self.hint.setObjectName("muted")
        self.hint.setWordWrap(True)
        v.addWidget(self.hint)

        self.add_btn = QPushButton("＋ 新会话")
        self.add_btn.setObjectName("ghost")
        self.add_btn.clicked.connect(lambda: self.new_session.emit())
        v.addWidget(self.add_btn)

        self.auto_btn = QPushButton("🤖 自治任务")
        self.auto_btn.setObjectName("ghost")
        self.auto_btn.setToolTip("开一个独立长任务会话：自动规划→动手→客观验收→不过回炉，"
                                 "直到验收通过或触护栏停下")
        self.auto_btn.clicked.connect(lambda: self.autonomous_new.emit())
        v.addWidget(self.auto_btn)

        self.mcp_btn = QPushButton("插头")
        self.mcp_btn.setObjectName("ghost")
        self.mcp_btn.setToolTip("插头直通车：打开设置里的插头页，加/拔/探工具/配权限")
        self.mcp_btn.clicked.connect(lambda: self.mcp_manage.emit())
        v.addWidget(self.mcp_btn)

        self.set_btn = QPushButton("设置")
        self.set_btn.setObjectName("ghost")
        self.set_btn.clicked.connect(lambda: self.settings.emit())
        v.addWidget(self.set_btn)

    # ---------- 数据 ----------

    def set_sessions(self, metas: list, current_id: str = "") -> None:
        self._guard = True
        self.list.clear()
        for m in metas:
            it = QListWidgetItem(m["title"])
            it.setData(Qt.UserRole, m["id"])
            # 标题取的是第一句提问（「动手吧！」这种啥都看不出），
            # 悬停时把「最后干成了什么」也给它看——列表宽度有限，不硬塞第二行
            tip = f"{fmt_time(m['updated'])} · {m['count']} 条消息"
            if m.get("gist"):
                tip += f"\n结果：{m['gist']}"
            it.setToolTip(tip)
            self.list.addItem(it)
            if m["id"] == current_id:
                self.list.setCurrentItem(it)
        self._guard = False
        self.hint.setText("" if metas else "还没有历史会话")
        self.hint.setVisible(not metas)

    def current_id(self) -> str:
        it = self.list.currentItem()
        return it.data(Qt.UserRole) if it else ""

    # ---------- 交互 ----------

    def _on_current_changed(self, cur, _prev) -> None:
        if self._guard or cur is None:
            return
        self.session_selected.emit(cur.data(Qt.UserRole))

    def _on_menu(self, pos) -> None:
        it = self.list.itemAt(pos)
        if it is None:
            return
        sid = it.data(Qt.UserRole)
        menu = QMenu(self)
        act_del = menu.addAction("删除这个会话")
        act = menu.exec(self.list.viewport().mapToGlobal(pos))
        if act is act_del:
            self.session_delete.emit(sid)
