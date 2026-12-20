"""右栏的制品预览：把对话里点开的那一件放大到这里。

为什么要有它：对话里那张卡只能给缩略图和图标，判断「这张图糊不糊、这段配音
是不是我要的、这个 zip 到底打的什么」需要一块大一点的地方。

**只放大，不另立清单**。清单已经在对话里了（那一句回答下面就是），右栏再列
一遍，就是第七十四刀刚消灭过的「同一件事两处说」。所以这里永远只有一件：
点哪张看哪张，✕ 就关。

能内嵌的就内嵌（图片、纯文本/代码）；**视频和音频只给主位 + 「用系统打开」**：
Windows 上内嵌播放要额外后端，点了没反应比不提供更糟。文件类（zip/docx/pdf）
同理——不装作能预览，给类型、大小、路径和三个按钮。

三个按钮的分工：
  打开   —— 交给系统默认程序（播放器 / 看图器 / Office），我不重复造
  另存为 —— 复制到你选的地方。**另存出去的那份是你的**，删会话不会连带删它
  定位   —— 资源管理器里选中它（找同目录下的别的东西时最省事）
"""
import shutil
import subprocess
from pathlib import Path

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QFont, QPixmap
from PySide6.QtWidgets import (
    QFileDialog, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton,
    QSizePolicy, QVBoxLayout, QWidget,
)

from core import artifacts
from ui.widgets.chat_view import _kind_badge, _size_text

# 这些后缀当文本看：内嵌给一眼，不用为了一行字去开记事本
TEXT_EXT = {
    ".txt", ".md", ".markdown", ".log", ".csv", ".tsv", ".json", ".jsonl",
    ".py", ".ps1", ".bat", ".cmd", ".js", ".ts", ".html", ".css", ".xml",
    ".ini", ".cfg", ".yaml", ".yml", ".toml", ".sql", ".sh",
}
MAX_TEXT = 256 * 1024          # 再大就别塞进控件了，读起来也费劲


class _FitLabel(QLabel):
    """按宽度等比缩放的一张图。

    直接 scaledToWidth 一次会记死当时的宽度：右栏一拖宽，图还是小的，
    周围一圈空白。这里留住原图，resize 时重算——代价是每次拖都重采样一遍，
    真实大小也就几 MB，够快。
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self._src: QPixmap | None = None

    def set_source(self, pm: QPixmap | None) -> None:
        self._src = pm
        self._rescale()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._rescale()

    def _rescale(self) -> None:
        if self._src is None or self._src.isNull():
            return
        w = max(40, self.width() - 4)
        pm = self._src
        if pm.width() > w:
            pm = pm.scaledToWidth(w, Qt.SmoothTransformation)
        # 高度也封一口：一张 1:5 的长图不该把右栏撑成一整条
        h = max(120, self.height() - 4) if self.height() > 120 else pm.height()
        if pm.height() > h:
            pm = self._src.scaledToHeight(h, Qt.SmoothTransformation)
        self.setPixmap(pm)


class PreviewPanel(QWidget):
    """一件东西的主位。空着的时候不该被看见（右栏那时候显示进度）。"""

    closed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.path = ""
        self.kind = ""
        self.setObjectName("previewPane")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setFocusPolicy(Qt.StrongFocus)

        v = QVBoxLayout(self)
        v.setContentsMargins(10, 8, 10, 10)
        v.setSpacing(8)

        # 头：名字 + ✕。名字长就交给 Qt 截，完整路径在下面的信息行里
        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(6)
        self.title = QLabel("", self)
        self.title.setObjectName("previewTitle")
        self.title.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        head.addWidget(self.title, 1)
        self.close_btn = QPushButton("✕", self)
        self.close_btn.setObjectName("previewClose")
        self.close_btn.setFixedSize(22, 22)
        self.close_btn.setCursor(Qt.PointingHandCursor)
        self.close_btn.setToolTip("收起预览（Esc 也行）")
        self.close_btn.clicked.connect(self.closed)
        head.addWidget(self.close_btn)
        v.addLayout(head)

        # 主位：图 / 大字徽标 / 文本，三选一
        self.image = _FitLabel(self)
        # 靠上对齐：看图的时候眼球从上面起，居中会留一大块空在顶部，像没加载完
        self.image.setAlignment(Qt.AlignHCenter | Qt.AlignTop)
        self.image.setMinimumHeight(120)
        v.addWidget(self.image, 1)

        self.badge = QLabel("", self)
        self.badge.setObjectName("previewBadge")
        self.badge.setAlignment(Qt.AlignCenter)
        self.badge.hide()
        v.addWidget(self.badge, 1)

        self.text = QPlainTextEdit(self)
        self.text.setObjectName("previewText")
        self.text.setReadOnly(True)
        self.text.setLineWrapMode(QPlainTextEdit.NoWrap)
        mono = QFont("Consolas")
        mono.setStyleHint(QFont.Monospace)
        mono.setPointSize(10)
        self.text.setFont(mono)
        self.text.hide()
        v.addWidget(self.text, 1)

        self.hint = QLabel("", self)
        self.hint.setObjectName("muted")
        self.hint.setWordWrap(True)
        self.hint.hide()
        v.addWidget(self.hint)

        self.info = QLabel("", self)
        self.info.setObjectName("previewInfo")
        self.info.setWordWrap(True)
        v.addWidget(self.info)

        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        self.btn_open = self._btn("打开", "用系统默认程序打开（双击卡片也行）")
        self.btn_open.clicked.connect(self.open_file)
        self.btn_save = self._btn("另存为…", "复制一份到你选的地方；另存出去的那份删会话也不动它")
        self.btn_save.clicked.connect(self.save_as)
        self.btn_locate = self._btn("定位", "在资源管理器里选中它")
        self.btn_locate.clicked.connect(self.locate)
        row.addWidget(self.btn_open)
        row.addWidget(self.btn_save)
        row.addWidget(self.btn_locate)
        row.addStretch(1)
        v.addLayout(row)

    def _btn(self, text: str, tip: str) -> QPushButton:
        b = QPushButton(text, self)
        b.setObjectName("previewBtn")
        b.setCursor(Qt.PointingHandCursor)
        b.setFixedHeight(24)
        b.setToolTip(tip)
        return b

    # ---------- 装进来 ----------

    def show_artifact(self, path: str, name: str = "", size: int = 0,
                      kind: str = "") -> None:
        self.path = str(path or "")
        self.kind = kind or artifacts.kind_of(self.path)
        p = Path(self.path)
        name = name or p.name or self.path
        self.title.setText(name)
        self.title.setToolTip(self.path)
        self.hint.hide()                     # 上一次留下的提示语不算数
        bits = []
        pm = None
        if self.kind == "image":
            pm = QPixmap(self.path)
            if pm.isNull():
                self._fallback("这张图画不出来（文件坏了，或者不是真图片）", "图")
            else:
                self.image.set_source(pm)
                bits.append(f"{pm.width()}×{pm.height()}")
        elif self.kind in ("audio", "video"):
            verb = "听" if self.kind == "audio" else "看"
            self._fallback(f"要点一下才能{verb}：用系统程序打开（双击卡片也算）",
                           _kind_badge(name))
        elif p.suffix.lower() in TEXT_EXT:
            try:
                if p.stat().st_size <= MAX_TEXT:
                    self.text.setPlainText(p.read_text("utf-8", errors="replace"))
                    self._only(self.text)
                else:
                    self._fallback("这个文件太大，不塞进预览里读", _kind_badge(name))
            except OSError as e:
                self._fallback(f"读不了：{e.__class__.__name__}", _kind_badge(name))
        else:
            self._fallback("这种文件不装作能预览，点「打开」交给系统",
                           _kind_badge(name))

        if size <= 0:
            try:
                size = p.stat().st_size
            except OSError:
                size = 0
        if size > 0:
            bits.append(_size_text(size))
        bits.append(self.path)
        self.info.setText(" · ".join(bits))
        self.setFocus()

    def _only(self, which) -> None:
        """主位三选一：同时只留一个看得见。"""
        for w in (self.image, self.badge, self.text):
            w.setVisible(w is which)

    def _fallback(self, hint: str, badge: str) -> None:
        self.badge.setText(badge)
        self._only(self.badge)
        self.hint.setText(hint)
        self.hint.show()

    # ---------- 三个动作 ----------

    def open_file(self) -> None:
        """用系统默认程序打开。单独成方法，为的是能测——测试不该真拉起播放器。"""
        if self.path:
            QDesktopServices.openUrl(QUrl.fromLocalFile(self.path))

    def locate(self) -> None:
        """在资源管理器里选中它。

        `explorer /select,` 的退出码永远是 1（它自己返回的怪脾气），
        所以只看有没有拉起来，不看 code；拉不起来就退回「打开所在文件夹」。
        """
        if not self.path:
            return
        p = Path(self.path)
        try:
            subprocess.Popen(["explorer", "/select,", str(p)])
        except OSError:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(p.parent)))

    def save_as(self, target: str = "") -> str:
        """另存一份。返回落点（取消时返回空串）。

        `target` 留空才弹对话框——测试直接给路径，不去戳系统的文件选择框。
        """
        if not self.path:
            return ""
        if not target:
            target, _ = QFileDialog.getSaveFileName(
                self, "另存为", str(Path(self.path).name))
        if not target:
            return ""
        try:
            shutil.copy2(self.path, target)
        except OSError as e:
            self.hint.setText(f"没存成：{e}")
            self.hint.show()
            return ""
        return target

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key_Escape:
            self.closed.emit()
            return
        super().keyPressEvent(event)
