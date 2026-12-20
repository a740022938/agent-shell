"""按当前宽度等比缩放的一张图（图片预览和视频画面共用）。

直接 scaledToWidth 一次会记死当时的宽度：右栏一拖宽，图还是小的，
周围一圈空白。这里留住原图，resize 时重算——代价是每次拖都重采样一遍，
真实大小也就几 MB，够快。
"""
from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QLabel


class FitLabel(QLabel):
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
