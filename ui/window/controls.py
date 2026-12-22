"""主窗口配套控件：列容器、自适应滚动区、输入框，以及界面常量与名字工具。

从 `ui/main_window.py` 拆出的纯自包含部分：不依赖窗口实例状态，可单独引用。
`main_window` 再从这里 re-export，满足既有测试的 `from ui.main_window import ...`。
"""
import re
import time

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QImage
from PySide6.QtWidgets import (QPlainTextEdit, QScrollArea, QWidget)

from core import config

ACCESS_ITEMS = [
    ("read", "只读"),
    ("standard", "标准"),
    ("full", "完全"),
]

# 思考三态。「自动」不发 thinking 参数，交给服务端自己判断——
# Qwen 官方就是让模型自己决定要不要想，比关键词规则可靠。
THINK_ITEMS = [
    ("on", "思考 · 开"),
    ("off", "思考 · 关"),
    ("auto", "思考 · 自动"),
]

# 顶栏那种「一眼认出是谁」的短名：量化档和 uncensored 这类尾巴都砍掉。
# 完整名字在 tooltip 和菜单里，一个都不少。
_TAIL = re.compile(r"[-_](?:I?Q\d[A-Z0-9_]*|UD|GGUF|gguf)$")

RIGHT_W = 380                  # 右栏默认宽（第一次开、以及没拖过的时候）
MAX_W = 900                    # 记住的上限：再宽就不是「抽屉」了，对话会被挤没
MIN_CENTER_W = 320             # 对话区底线：再窄就没法读，右栏也别想再宽


def _human_size(n: int) -> str:
    """给删除确认弹窗用：1.2 GB / 318 KB / 199 B。"""
    v = float(n or 0)
    for unit in ("B", "KB", "MB", "GB"):
        if v < 1024 or unit == "GB":
            return (f"{int(v)} {unit}" if unit == "B" else f"{v:.1f} {unit}")
        v /= 1024
    return f"{v:.1f} GB"


def _tiny(name: str) -> str:
    s = config.short_model(name or "")
    s = s.replace(".gguf", "")
    for junk in ("-Uncensored", "-uncensored", "-GGUF", "-gguf"):
        i = s.find(junk)
        if i > 0:
            s = s[:i]
    # 尾巴可能不止一层（`-UD-Q4_K_M` 要剥两次才干净），所以剝到剥不动为止
    prev = None
    while prev != s:
        prev = s
        s = _TAIL.sub("", s)
    return s or prev or name


class _ColBox(QWidget):
    """跟着正文列同宽的容器。

    自己一变宽就通知外面重算一次。不能只靠窗口的 resizeEvent：
    左右栏拖拽、面板收起都不会改变窗口尺寸，但都会改变这条的可用宽度。
    """
    resized = Signal()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.resized.emit()


class _FitScroll(QScrollArea):
    """会报告「我变尺寸了」的滚动区。

    高度要按内容收，而内容的身高取决于可用宽度（同一句话窄了就换行、变高）。
    宽度是**布局**给的，不是窗口给的：右栏拖一下、确认框关掉、面板折叠，
    窗口尺寸一点没变，计划却已经换过行了——只挂在窗口 resizeEvent 上会漏。
    """

    resized = Signal()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.resized.emit()


class _Composer(QPlainTextEdit):
    """输入框：Enter 发送，Shift+Enter 换行。

    中文输入法打字时回车是上屏，不能当发送——所以得知道"现在在不在组字"。

    这里不能用 QGuiApplication.inputMethod().isVisible()：那个问的是**候选窗可见没**，
    不是**在不在组字**。实测某些输入法在非组字状态下也返回真，后果是回车永远
    被当成上屏、永远发不出去——用户看到的就是"回车没用"。

    正解是自己记状态：预编辑串（preedit）非空就是在组字。再加一个 120ms 的
    提交窗口——输入法选词上屏时会先发一个空 preedit，随后那个回车如果漏下来，
    靠这个窗口挡掉，别把刚选的词连人一起发出去。
    """

    submitted = Signal()
    image_pasted = Signal(QImage)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._composing = False
        self._ime_commit = 0.0

    def inputMethodEvent(self, event) -> None:
        had = bool(event.preeditString())
        self._composing = had
        if not had:
            self._ime_commit = time.monotonic()     # 刚刚上屏完
        super().inputMethodEvent(event)

    def canInsertFromMimeData(self, src) -> bool:
        """粘贴前的闸门：默认实现只认文字 / HTML，纯截图会被判成 False，
        直接拦下——下面的 insertFromMimeData 压根收不到。有图就放行，收图在那边。"""
        if src.hasImage():
            return True
        return super().canInsertFromMimeData(src)

    def insertFromMimeData(self, src) -> None:
        """粘贴：图就收进附件条，别让它变成一段二进制垃圾文字。

        先看有没有文字——从 Word/网页复制带格式的内容时，剪贴板常常
        图文都有，那种情况用户要的是字，不是那张花里胡哨的渲染图。
        """
        if src.hasImage() and not (src.hasText() and (src.text() or "").strip()):
            img = QImage(src.imageData())
            if not img.isNull():
                self.image_pasted.emit(img)
                return
        super().insertFromMimeData(src)

    def keyPressEvent(self, event) -> None:
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            if event.modifiers() & Qt.ShiftModifier:
                super().keyPressEvent(event)
                return
            if event.modifiers() & Qt.ControlModifier:
                self.submitted.emit()               # Ctrl+Enter 也发，照顾老习惯
                event.accept()
                return
            if self._composing or (time.monotonic() - self._ime_commit) < 0.12:
                super().keyPressEvent(event)        # 让输入法把候选字上屏
                return
            self.submitted.emit()
            event.accept()
            return
        super().keyPressEvent(event)
