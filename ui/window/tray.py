"""托盘驻留与外送通知：关窗不退出、后台任务继续跑、能弹气泡与提示音。

真退出走托盘菜单（`_quit_app` 置 `_quitting`），其余关窗只是藏窗口。
"""
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from core import config


class TrayMixin:
    def _setup_tray(self) -> None:
        from PySide6.QtGui import QIcon

        self.tray = None
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        ico = config.ROOT / "assets" / "app.ico"
        icon = QIcon(str(ico)) if ico.exists() else self.windowIcon()
        self.tray = QSystemTrayIcon(icon, self)
        self.tray.setToolTip("Agent Shell · 后台任务在跑")
        menu = QMenu()
        act_show = menu.addAction("显示主窗口")
        act_show.triggered.connect(self._show_from_tray)
        act_quit = menu.addAction("退出")
        act_quit.triggered.connect(self._quit_app)
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self._tray_activated)
        self.tray.show()

    def _tray_activated(self, reason) -> None:
        # 双击（或点托盘图标）把主窗口叫回来
        if reason in (QSystemTrayIcon.DoubleClick, QSystemTrayIcon.Trigger):
            self._show_from_tray()

    def _show_from_tray(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def _notify_cfg(self) -> dict:
        return self.cfg.get("notify") or {}

    def _push_notification(self, kind: str, title: str, body: str) -> None:
        """外送通道：托盘气泡 + 提示音。核心事件已经进了对话，这里只是兜底提醒。"""
        cfg = self._notify_cfg()
        if self.tray is not None and cfg.get("tray", True):
            icon = (QSystemTrayIcon.Warning if kind == "fail"
                    else QSystemTrayIcon.Information)
            self.tray.showMessage(title, body[:200], icon, 4000)
        if cfg.get("sound", True):
            QApplication.beep()

    def _quit_app(self) -> None:
        self._quitting = True
        self.close()
