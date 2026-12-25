"""右栏的制品预览：把对话里点开的那一件放大到这里。

为什么要有它：对话里那张卡只能给缩略图和图标，判断「这张图糊不糊、这段配音
是不是我要的、这个 zip 到底打的什么」需要一块大一点的地方。

**只放大，不另立清单**。清单已经在对话里了（那一句回答下面就是），右栏再列
一遍，就是第七十四刀刚消灭过的「同一件事两处说」。所以这里永远只有一件：
点哪张看哪张，✕ 就关。

能内嵌的就内嵌（图片、纯文本/代码、**音频/视频**——第八十三刀起右栏自己带播放位）；
打不开的格式（zip/docx/pdf 这类）不装作能预览，给类型、大小、路径和三个按钮。
放不了的编码会报一句话就退回「用系统打开」，不静默失败。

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
from ui.widgets.chat_view import _hush, _kind_badge, _size_text
from ui.widgets.fit import FitLabel as _FitLabel
from ui.widgets.player import MediaPane

# 这些后缀当文本看：内嵌给一眼，不用为了一行字去开记事本
TEXT_EXT = {
    ".txt", ".md", ".markdown", ".log", ".csv", ".tsv", ".json", ".jsonl",
    ".py", ".ps1", ".bat", ".cmd", ".js", ".ts", ".html", ".css", ".xml",
    ".ini", ".cfg", ".yaml", ".yml", ".toml", ".sql", ".sh",
}
MAX_TEXT = 256 * 1024          # 再大就别塞进控件了，读起来也费劲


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

        # 播放位（音频/视频）。放不了会 failed，这里退回「用系统打开」那套说法
        self.media = MediaPane(self)
        self.media.hide()
        self.media.failed.connect(self._media_failed)
        v.addWidget(self.media, 1)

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
        # 文件已被外部删掉 / 移走：不装作能预览，提示失效、不留断源引用。
        if self.path and not p.is_file():
            self.title.setText(name)
            self.title.setToolTip(self.path)
            self.info.setText(self.path)
            self._fallback("文件已不存在，可能被移动或删除", _kind_badge(name))
            return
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
                self._only(self.image)   # 图是默认那一面，但换过来时也得真换
                bits.append(f"{pm.width()}×{pm.height()}")
        elif self.kind in ("audio", "video"):
            # 第八十三刀：自己放。放不出来的编码会走 failed→_media_failed 退回
            self._only(self.media)
            self.media.load(self.path, self.kind)
            _hush(None)                  # 对话里那张卡要是有声音，先让位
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
        """主位四选一：同时只留一个看得见。离开播放位就顺手收声。"""
        for w in (self.image, self.badge, self.text, self.media):
            w.setVisible(w is which)
        if which is not self.media and getattr(self, "media", None):
            self.media.stop()

    def _media_failed(self, why: str) -> None:
        """放不出来就明说，并退回「用系统打开」——不静默失败、不留黑屏。"""
        self.media.stop()
        self._fallback(f"这台机器放不了（{why}），点「打开」交给系统",
                       _kind_badge(self.path))

    def stop_media(self) -> None:
        """外面（回进度页 / 换会话 / 卡片开始响）要收声时调这个。"""
        self.media.stop()

    def exists(self) -> bool:
        """当前预览件还在磁盘上。路径空 / 文件被外部删掉或移走都算失效。"""
        return bool(self.path) and Path(self.path).is_file()

    def clear_reference(self) -> None:
        """清掉当前预览引用：路径、类型、标题、信息行、提示语和主位控件，
        停掉媒体。换会话 / 引用失效时调，不留上一场或断源的残件。
        """
        self.path = ""
        self.kind = ""
        self.title.setText("")
        self.title.setToolTip("")
        self.info.setText("")
        self.hint.hide()
        self.stop_media()
        self._only(None)

    def resume_media(self) -> None:
        """从进度页回到预览：音视频重新装源。

        回进度页时已经 stop 过（连源都断了），不重装的话回来是个黑框、
        按播放没反应——那比不放更让人糊涂。重装但不自动播：他自己会点。
        引用已失效（文件被删 / 移走）就不重装，别给黑框。
        """
        if self.kind in ("audio", "video") and self.exists() and not self.media.path:
            self.media.load(self.path, self.kind)
            self.media.player.pause()

    def _fallback(self, hint: str, badge: str) -> None:
        self.badge.setText(badge)
        self._only(self.badge)
        self.hint.setText(hint)
        self.hint.show()

    # ---------- 三个动作 ----------

    def open_file(self) -> None:
        """用系统默认程序打开。单独成方法，为的是能测——测试不该真拉起播放器。

        走 artifacts.open_file 的双通道路由；起不来就在预览区把原因亮出来，不静默。
        """
        if not self.path:
            return
        ok, msg = artifacts.open_file(self.path)
        if not ok:
            self.hint.setText(msg)
            self.hint.show()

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
        # 空格播放/暂停：手在右栏上的时候，为一下暂停去摸鼠标不合理
        if event.key() == Qt.Key_Space and not self.media.isHidden():
            self.media.toggle()
            return
        super().keyPressEvent(event)
