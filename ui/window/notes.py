"""控制条提示位 + 配置落盘：界面上唯一的「说一句话」出口和统一写盘兜底。

被几乎所有簇调用，放底层 mixin。
"""
from PySide6.QtCore import QTimer

from core import config


class NoteMixin:
    def _note(self, text: str, hold: int = 6000) -> None:
        """控制条右边那个提示位：说一句话，亮一个黄点，到点自己收。

        `hold=0` 表示常驻（要等到有结果的那种话，得一直挂着）。
        常驻的那句不许被随后的一句「顺手报个好消息」顶掉——典型场景：配置写不进去
        先喊了一声，紧接着那句「外观切到深色」就把它盖了，等于白喊。
        """
        if not text:
            self.composer_hint.clear()
            self.composer_hint.hide()
            self._note_sticky = False
            return
        if getattr(self, "_note_sticky", False) and hold:
            return
        self.composer_hint.setText(f"● {text}")
        self.composer_hint.show()
        self._note_sticky = (hold == 0)
        # 每次说话都换一个号：6 秒内又来了新的，旧定时器到点发现号变了，
        # 就什么都不做——不然它会把刚上来的新消息清掉。
        self._note_seq = getattr(self, "_note_seq", 0) + 1
        seq = self._note_seq
        if hold:
            QTimer.singleShot(hold, lambda: self._clear_note(seq))

    def _save_cfg(self, quiet: bool = False) -> bool:
        """落盘配置。写不进去要说话。

        磁盘满、目录只读、config.json 被占用时 save 会抛 OSError。以前 9 处全是裸调用，
        抛出去只在控制台留个堆栈，界面上什么都不说——用户改完一路用着都挺好，重启一看
        设置全回去了，只会以为「这软件记不住事」。所以在这里统一兜住并吭一声。
        """
        try:
            config.save(self.cfg)
            return True
        except OSError as e:
            if not quiet:
                self._note(f"配置没写进去（{e.strerror or e}），这次改动只在本次运行有效", hold=0)
            return False

    def _clear_note(self, seq: int = 0) -> None:
        if seq and seq != getattr(self, "_note_seq", 0):
            return                      # 期间来了新消息，这条定时器作废
        self.composer_hint.clear()
        self.composer_hint.hide()
        self._note_sticky = False
