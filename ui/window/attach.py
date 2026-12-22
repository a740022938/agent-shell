"""图片附件：粘贴 / 拖入、附件条 chips 与删除。

拖进来的东西分两路：图片进附件条，其余照旧当路径写进输入框。
"""
from PySide6.QtCore import QBuffer, QIODevice, Qt
from PySide6.QtGui import QImage, QPixmap, QTextCursor
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QWidget

from core import attach


class AttachMixin:
    def _on_image_pasted(self, img: QImage) -> None:
        buf = QBuffer()
        buf.open(QIODevice.WriteOnly)
        if not img.save(buf, "PNG"):
            return
        self._add_att(attach.save_bytes(bytes(buf.data()), ".png"))

    def _add_att(self, att_id: str) -> None:
        if att_id and att_id not in self._atts:
            self._atts.append(att_id)
            self._render_atts()

    def _del_att(self, att_id: str) -> None:
        if att_id in self._atts:
            self._atts.remove(att_id)
            self._render_atts()

    def _render_atts(self) -> None:
        while self._att_row.count():
            it = self._att_row.takeAt(0)
            w = it.widget()
            if w is not None:
                w.deleteLater()
        for att_id in self._atts:
            self._att_row.addWidget(self._att_chip(att_id))
        if self._atts:
            self._att_row.addStretch(1)      # 预览靠左堆，右边留白
        self.att_bar.setVisible(bool(self._atts))

    def _att_chip(self, att_id: str) -> QWidget:
        box = QWidget()
        box.setObjectName("attChip")
        h = QHBoxLayout(box)
        h.setContentsMargins(4, 4, 4, 4)
        h.setSpacing(2)

        path = attach.local_path(att_id)
        thumb = QLabel()
        thumb.setObjectName("attThumb")
        pm = QPixmap(path) if path else QPixmap()
        if not pm.isNull():
            thumb.setPixmap(pm.scaled(76, 52, Qt.KeepAspectRatio,
                                      Qt.SmoothTransformation))
        else:
            thumb.setText("图")
        thumb.setToolTip(path or "（文件已不在）")
        h.addWidget(thumb)

        x = QPushButton("×")
        x.setObjectName("tiny")
        x.setFixedSize(18, 18)
        x.setCursor(Qt.PointingHandCursor)
        x.setToolTip("不发这张")
        x.clicked.connect(lambda _=False, a=att_id: self._del_att(a))
        h.addWidget(x)
        return box

    def _on_files_dropped(self, paths: list) -> None:
        """拖进来的东西分两路：图片进附件条，其余照旧当路径写进输入框。"""
        imgs = [p for p in paths if attach.is_image(p)]
        rest = [p for p in paths if not attach.is_image(p)]
        for p in imgs:
            try:
                self._add_att(attach.save_file(p))
            except Exception:                 # noqa: BLE001
                rest.append(p)                # 读不了就当普通路径给他
        if rest:
            text = "\n".join(rest)
            cur = self.input.toPlainText().strip()
            self.input.setPlainText(f"{cur}\n{text}" if cur else text)
        self.input.moveCursor(QTextCursor.End)
        self.input.setFocus()

    def dragEnterEvent(self, event) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            super().dragEnterEvent(event)

    def dropEvent(self, event) -> None:
        paths = [u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()]
        if paths:
            self._on_files_dropped(paths)
            event.acceptProposedAction()
        else:
            super().dropEvent(event)
