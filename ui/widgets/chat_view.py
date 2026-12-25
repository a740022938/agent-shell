"""会话视图：消息流样式（你的话靠右气泡，回复通栏）。

不用单个 QTextBrowser 装整篇，而是 QScrollArea + 一条消息一个控件：
气泡能用 QSS 画圆角和底色，流式只重绘最后一条，长对话也不会整篇重排。

一条回复是一个 BotRow：正文 + 底部操作行（复制 / 重试 / 编辑）。
代码块自带语言标签和「复制」，靠 href="copy:N" 由本文件接住。
"""
from PySide6.QtCore import QRect, Qt, QEvent, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QFont, QFontMetrics, QPixmap
from PySide6.QtWidgets import (
    QApplication, QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea,
    QSizePolicy, QSlider, QTextBrowser, QVBoxLayout, QWidget,
)

from core import artifacts, attach
from core.markdown import render
from ui import theme
from ui.widgets import tts
from ui.widgets.timeline import Timeline

# 音频要能内联播。QtMultimedia 在少数环境缺后端（import 就炸），
# 那种时候退回「点一下用系统播放器开」——不能因为它就整个界面起不来。
try:
    from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
except Exception:                              # noqa: BLE001
    QAudioOutput = QMediaPlayer = None

import html
import time
from pathlib import Path

USER_FONT_PX = 15
BUBBLE_PAD = 34          # QSS 里左右 padding 共 28，再留点余量
COLLAPSE_LINES = 60      # 纯文字回复：超过这么多行就折起来
COLLAPSE_HEAD = 40       # 纯文字折起来时露出的行数
CODE_FOLD_LINES = 600    # 带代码块的回复：放宽到这里才折，代码要能看全
CODE_FOLD_HEAD = 150     # 带代码块折起来时露出的行数


def fold_limit(md_text: str) -> int:
    """超过几行才折。贴了代码块就放宽——代码是要拿走的东西，藏起来没意义；
    纯散文仍按 60 行折，免得一屏全是字。"""
    return CODE_FOLD_LINES if "```" in md_text else COLLAPSE_LINES


def fold_head(md_text: str) -> int:
    """真折起来时露几行。"""
    return CODE_FOLD_HEAD if "```" in md_text else COLLAPSE_HEAD


def _esc(s) -> str:
    return html.escape(str(s or ""))


WELCOME = (
    "**Agent Shell** 已就绪。\n\n"
    "把要做的事直接说给它，每一步工具调用会跟在回答里。"
)


class _Thumb(QLabel):
    """气泡里的小图，点一下拿系统看图打开原图。"""

    def __init__(self, path: str, parent=None):
        super().__init__(parent)
        self.path = path
        self.setObjectName("bubbleThumb")
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("点开看原图" if path else "（文件已不在）")
        pm = QPixmap(path) if path else QPixmap()
        if not pm.isNull():
            self.setPixmap(pm.scaled(230, 150, Qt.KeepAspectRatio,
                                     Qt.SmoothTransformation))
        else:
            self.setText("图已丢失")
            self.setObjectName("userText")

    def mousePressEvent(self, event) -> None:
        if self.path:
            ok, msg = artifacts.open_file(self.path)
            if not ok:
                self.setToolTip(msg)
            event.accept()
            return
        super().mousePressEvent(event)


class _BotThumb(QLabel):
    """回复流里的回传小图（出图 / 截图 / 抽帧）。

    跟产物卡同一交互：单击只往右栏送预览，双击才交系统看图；
    附件 id 对应文件早被清掉就画个失效占位，不崩。
    """

    preview_requested = Signal(str, str, int, str)   # path, name, size, kind

    def __init__(self, att_id: str, parent=None):
        super().__init__(parent)
        self.att_id = att_id
        self.path = attach.local_path(att_id)
        self.setObjectName("bubbleThumb")
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("点开看原图" if self.path else "（文件已不在）")
        pm = QPixmap(self.path) if self.path else QPixmap()
        if not pm.isNull():
            self.setPixmap(pm.scaled(230, 150, Qt.KeepAspectRatio,
                                     Qt.SmoothTransformation))
        else:
            self.setText("图已丢失")
            self.setObjectName("userText")

    def mousePressEvent(self, event) -> None:
        if self.path and event.button() == Qt.LeftButton:
            self.preview_requested.emit(self.path, attach.name_of(self.att_id),
                                       attach.size_of(self.att_id), "image")
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:
        if self.path and event.button() == Qt.LeftButton:
            artifacts.open_file(self.path)
        super().mouseDoubleClickEvent(event)


class UserBubble(QWidget):
    """右对齐的一句话，圆角浅底。附图在上面，一行一张，多了折行。"""

    THUMBS_PER_ROW = 3

    def __init__(self, text: str, images: list = None, parent=None):
        super().__init__(parent)
        self.text = text
        self.images = list(images or [])
        h = QHBoxLayout(self)
        h.setContentsMargins(0, 0, 0, 0)
        h.addStretch(1)

        col = QVBoxLayout()
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(6)
        col.setAlignment(Qt.AlignRight)

        if self.images:
            from core import attach
            row = None
            for i, att_id in enumerate(self.images):
                if i % self.THUMBS_PER_ROW == 0:
                    row = QHBoxLayout()
                    row.setContentsMargins(0, 0, 0, 0)
                    row.setSpacing(6)
                    row.addStretch(1)
                    col.addLayout(row)
                row.addWidget(_Thumb(attach.local_path(att_id)))

        self.label = QLabel(text)
        self.label.setObjectName("userText")
        self.label.setWordWrap(True)
        self.label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.label.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Preferred)
        f = QFont("Microsoft YaHei UI")
        f.setPixelSize(USER_FONT_PX)
        self.label.setFont(f)          # 字号写在这里而不是 QSS，方便按文字量算宽度
        if text:
            col.addWidget(self.label, 0, Qt.AlignRight)
        else:
            self.label.hide()          # 只发图时别留一个空气泡

        h.addLayout(col)


class BotMessage(QTextBrowser):
    """一条回复的正文：透明底、通栏、按内容自动长高，不出滚动条。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAcceptDrops(False)     # 拖文件要冒泡到会话区，别在这儿吃掉
        self.setOpenLinks(False)       # 自己接 copy: / expand: 这两类伪链接
        self.setOpenExternalLinks(False)
        self.anchorClicked.connect(self._on_anchor)
        self.setFrameShape(QFrame.NoFrame)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setFocusPolicy(Qt.NoFocus)
        self.setStyleSheet("background: transparent; border: none; padding: 0px;")
        self.viewport().setStyleSheet("background: transparent;")
        self._md = ""
        self._colors = theme.colors()
        self._codes = []
        self._collapsed = False

    def set_md(self, md: str, colors: dict, cursor: bool = False,
               collapsed: bool = None) -> None:
        self._md = md
        self._colors = colors
        if collapsed is not None:
            self._collapsed = collapsed
        self._codes = []
        text = md + ("▌" if cursor else "")     # 结尾那根竖线就是"正在打字"
        self.setHtml(render(text, colors, codes=self._codes,
                            collapsed=self._collapsed,
                            max_lines=fold_limit(md),
                            head_lines=fold_head(md)))
        self.fit_height()

    def fit_height(self) -> None:
        w = self.viewport().width()
        if w <= 0:
            return
        doc = self.document()
        doc.setTextWidth(w)
        self.setFixedHeight(int(doc.size().height()) + 2)

    def _on_anchor(self, url) -> None:
        s = url.toString()
        if s.startswith("copy:"):
            i = int(s[5:])
            if 0 <= i < len(self._codes):
                QApplication.clipboard().setText(self._codes[i])
        elif s.startswith("expand:"):
            self.set_md(self._md, self._colors, collapsed=False)
        elif s.startswith("http"):
            QDesktopServices.openUrl(url)


class ReasoningBox(QWidget):
    """思考过程：流式时摊开跟着滚，写完自动收成一行，想看再点开。

    思考内容不混进正文——它是给用户验收推理用的旁证，不是答案。
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self._text = ""
        self._open = True
        self._used = False           # 有没有真收到内容（窗口没 show 时 isVisible 不可靠）

        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 2)
        v.setSpacing(2)

        self.head = QPushButton("● 正在思考…")
        self.head.setObjectName("reasonHead")
        self.head.setCursor(Qt.PointingHandCursor)
        self.head.setProperty("state", "run")
        self.head.clicked.connect(self.toggle)
        v.addWidget(self.head)

        self.body = QTextBrowser()
        self.body.setObjectName("reasonBody")
        self.body.setFrameShape(QFrame.NoFrame)
        self.body.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.body.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.body.setMaximumHeight(190)
        self.body.setFixedHeight(96)
        v.addWidget(self.body)
        self.hide()

    def append(self, piece: str) -> None:
        self._text += piece
        self._used = True
        if not self.isVisible():
            self.show()
        self.body.setPlainText(self._text)
        self._fit()
        sb = self.body.verticalScrollBar()
        sb.setValue(sb.maximum())

    def _fit(self) -> None:
        """内容多高就多高，封顶 190px 再出滚动条。"""
        doc = self.body.document()
        w = self.body.viewport().width() or 600
        doc.setTextWidth(w)
        h = int(doc.size().height()) + 10
        self.body.setFixedHeight(max(34, min(190, h)))

    def finish(self) -> None:
        """写完：字数不多就留着，长了自动收起，标题带上字数。"""
        # 黄点转灰：还在想的时候是「进行中」，想完了就是个折叠标题，
        # 没必要继续占着「黄=还在准备」这个意思。
        self.head.setProperty("state", "done")
        self.head.style().unpolish(self.head)
        self.head.style().polish(self.head)
        self.set_open(len(self._text) < 220)

    def toggle(self) -> None:
        self.set_open(not self._open)

    def set_open(self, on: bool) -> None:
        self._open = bool(on)
        self.body.setVisible(self._open)
        self.head.setText(
            f"● 思考过程（{len(self._text)} 字）{'▾' if self._open else '▸'}")


class QuestionCard(QWidget):
    """模型把选项摆出来让你点。点完变成"已选择"，不再可点。"""

    picked = Signal(str, list)          # call_id, 选中的 label 列表

    def __init__(self, call_id: str, question: str, options: list,
                 multi: bool = False, hint: str = "", parent=None):
        super().__init__(parent)
        self.setObjectName("questionCard")
        self.call_id = call_id
        self.multi = multi
        self.options = options
        self._buttons = []
        self._answered = False

        v = QVBoxLayout(self)
        v.setContentsMargins(14, 12, 14, 12)
        v.setSpacing(8)

        who = QLabel("需要你定一下")
        who.setObjectName("qaWho")
        v.addWidget(who)

        q = QLabel(question)
        q.setObjectName("qaQuestion")
        q.setWordWrap(True)
        v.addWidget(q)

        for i, o in enumerate(options):
            label = o.get("label") or f"选项 {i + 1}"
            desc = o.get("description") or ""
            b = QPushButton(f"{label}\n{desc}" if desc else label)
            b.setObjectName("qaOption")
            b.setCursor(Qt.PointingHandCursor)
            b.setCheckable(bool(multi))
            b.clicked.connect(lambda _=False, t=label: self._on_click(t))
            v.addWidget(b)
            self._buttons.append((label, b))

        if multi:
            self.ok = QPushButton("确定")
            self.ok.setObjectName("qaOk")
            self.ok.setCursor(Qt.PointingHandCursor)
            self.ok.clicked.connect(self._on_ok)
            v.addWidget(self.ok)
        else:
            self.ok = None

        if hint:
            h = QLabel(hint)
            h.setObjectName("qaHint")
            h.setWordWrap(True)
            v.addWidget(h)

        self.result = QLabel("")
        self.result.setObjectName("qaResult")
        self.result.setWordWrap(True)
        self.result.hide()
        v.addWidget(self.result)

    def _on_click(self, label: str) -> None:
        if self._answered:
            return
        if not self.multi:
            self.picked.emit(self.call_id, [label])
            self.mark([label])
            return
        picked = [t for t, b in self._buttons if b.isChecked()]
        self.result.setText(f"已勾选 {len(picked)} 项，点「确定」提交")
        self.result.show()

    def _on_ok(self) -> None:
        if self._answered:
            return
        picked = [t for t, b in self._buttons if b.isChecked()]
        if not picked:
            self.result.setText("至少选一项，或者等一会儿让它自己决定")
            self.result.show()
            return
        self.picked.emit(self.call_id, picked)
        self.mark(picked)

    def mark(self, picks: list) -> None:
        """把卡片定格成"已选择"，顺便撤回给内核的那个等待。"""
        self._answered = True
        for _, b in self._buttons:
            b.setEnabled(False)
            b.setCheckable(False)
        if self.ok is not None:
            self.ok.setEnabled(False)
        self.result.setText("✅ 你选了：" + "、".join(picks))
        self.result.show()


class BotRow(QWidget):

    """一条回复 = 正文 + 操作行。操作行常显但很淡，指上去变亮。"""

    def __init__(self, md: str, colors: dict, user_text: str = "",
                 on_retry=None, on_edit=None, ts: str = "", parent=None):
        super().__init__(parent)
        self.user_text = user_text
        if ts:
            self.setToolTip(f"{ts}")

        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(3)

        self.reason = ReasoningBox()     # 默认隐藏，思考模式有内容才露头
        v.addWidget(self.reason)

        self.timeline = Timeline()       # 工具调用跟着这条回答走，不跨轮
        v.addWidget(self.timeline)

        self.body = BotMessage()
        self.body.set_md(md, colors, collapsed=len(md.split("\n")) > fold_limit(md))
        v.addWidget(self.body)

        # 这一轮的账：首字 / 速度 / token / 耗时。挂在正文和操作行之间，
        # 用 add_footer 的东西会插在它上面，所以它永远紧贴按钮上方。
        self.metrics = QLabel("")
        self.metrics.setObjectName("metricsLine")
        self.metrics.setTextFormat(Qt.RichText)
        self.metrics.setWordWrap(False)
        self.metrics.hide()
        v.addWidget(self.metrics)

        bar = QWidget()
        h = QHBoxLayout(bar)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(10)

        def act(label, slot, tip):
            b = QPushButton(label)
            b.setObjectName("msgAction")
            b.setCursor(Qt.PointingHandCursor)
            b.setToolTip(tip)
            b.clicked.connect(slot)
            h.addWidget(b)
            return b

        act("复制", lambda: QApplication.clipboard().setText(self.body._md),
            "复制这条回复的原文")
        self._speak_btn = None
        if tts.available():
            self._speak_btn = act("朗读", self._toggle_speak, "朗读这条回复")
            self._speak_btn.setCheckable(True)
        if user_text and on_retry:
            act("重试", lambda: on_retry(user_text), "撤掉这条，把上一句话重发一遍")
        if user_text and on_edit:
            act("编辑", lambda: on_edit(user_text), "把上一句话填回输入框重改")

        h.addStretch(1)
        v.addWidget(bar)
        self._bar = bar

    def _toggle_speak(self) -> None:
        """朗读 / 再点一次打断。念完由 tts 回调把高亮撤掉。"""
        if self._speak_btn is None:
            return
        if tts.is_speaking():
            tts.stop()
            self._speak_btn.setChecked(False)
            return
        ok = tts.speak(self.body._md,
                       done=lambda: self._speak_btn.setChecked(False))
        if ok:
            self._speak_btn.setChecked(True)

    def set_speak_active(self, on: bool) -> None:
        """被新一段朗读打断：撤掉本行按钮高亮。"""
        if self._speak_btn is not None:
            self._speak_btn.setChecked(on)

    def show_actions(self, on: bool) -> None:
        """流式还在写的时候先别露操作行，写完再给。"""
        self._bar.setVisible(on)

    def body_empty_hide(self) -> None:
        """这一轮模型一个字正文都没说（只调了工具，或者被步数上限截断）。

        以前这种时候正文区会留一个 16px 的空块：上面是工具流水、下面是计费行，
        中间夹一条空白，看着像两行字叠在一起。没内容就不该占位。
        """
        if not (self.body._md or "").strip():
            self.body.hide()

    def add_footer(self, widget) -> None:
        """往「正文」和「操作行」之间塞东西——产物卡走这儿。

        操作行是「对这条回答做点什么」，卡是「回答里说到的东西」。
        东西得在按钮上面：反过来的话，那张卡看着像按钮的附属品。
        锚点选 metrics 而不是操作行：这样卡永远落在计量行<b>上面</b>，
        账贴底、东西在上，顺序不会因为插入先后颠倒。
        """
        v = self.layout()
        i = v.indexOf(self.metrics)
        if i < 0:
            i = v.indexOf(self._bar)
        v.insertWidget(i if i >= 0 else v.count(), widget)
        # 卡片本身有边框，3px 会挤成一条线；拉开一点，三张卡才像三样东西
        v.setSpacing(6)

    def add_images(self, att_ids: list) -> None:
        """回传图（出图 / 截图 / 抽帧）缩略贴在这条回复的正文下面。

        跟产物卡同一挂法：走 add_footer，落在计量行上方，不压操作行。
        缩略图的右栏预览信号往上透传到 ChatView。
        """
        for att_id in att_ids or []:
            if not attach.local_path(att_id):
                continue
            thumb = _BotThumb(att_id)
            thumb.preview_requested.connect(self._thumb_preview)
            self.add_footer(thumb)

    def _thumb_preview(self, path: str, name: str, size: int, kind: str) -> None:
        self.preview_requested.emit(path, name, size, kind)

    def add_metrics(self, data: dict) -> None:
        self._metrics = dict(data or {})
        self._paint_metrics()

    def _paint_metrics(self) -> None:
        """把这一轮的账画成一行。颜色内联在 HTML 里，所以换主题要重画。"""
        d = getattr(self, "_metrics", None) or {}
        if not d:
            self.metrics.hide()
            return
        c = theme.colors()
        sep = f'<span style="color:{c.get("border")}">   ·   </span>'
        bits = []
        where = d.get("where") or ""
        head = f'{_esc(d.get("model", ""))}'
        if where:
            head += f' · {_esc(where)}'
        bits.append(f'<span style="color:{c.get("muted")}">{head}</span>')
        for key, unit, fmt in (("ttft", "s", "{:.1f}"), ("tps", " tok/s", "{:.0f}"),
                               ("completion", " tok", "{:.0f}"),
                               ("elapsed", "s", "{:.1f}")):
            v = d.get(key)
            if not v:
                continue
            label = {"ttft": "首字", "tps": "速度",
                     "completion": "出", "elapsed": "用时"}[key]
            bits.append(f'<span style="color:{c.get("muted")}">{label} </span>'
                        f'<span style="color:{c.get("fg")}">'
                        f'{fmt.format(float(v))}{unit}</span>')
        if d.get("estimated"):
            bits.append(f'<span style="color:{c.get("muted")}">（估）</span>')
        self.metrics.setText(sep.join(bits))
        self.metrics.show()

    def append_reasoning(self, piece: str) -> None:
        self.reason.append(piece)

    def finish_reasoning(self) -> None:
        if self.reason._used:
            self.reason.finish()


class NoticeLine(QLabel):
    """一行提示（后台任务结果、出错、停止之类），不掺进对话正文。

    红色是留给「出事了」的。后台任务跑成了也用红字，会让人以为炸了，
    所以跑成的那些走 `ok=True`，用正常字色。
    """

    def __init__(self, text: str, ok: bool = False, parent=None):
        super().__init__(text, parent)
        self.setObjectName("noticeOk" if ok else "notice")
        self.setWordWrap(True)
        self.setTextInteractionFlags(Qt.TextSelectableByMouse)
        # 高度自己说了算：换行的 QLabel 交给布局算，会被压成一行甚至 0 高
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)

    def fit_height(self, width: int) -> None:
        """按可用宽度算出真实行数，再把高度钉死（宽度变了要重算）。"""
        fm = QFontMetrics(self.font())
        box = fm.boundingRect(QRect(0, 0, max(120, width), 4000),
                              Qt.TextWordWrap, self.text())
        self.setFixedHeight(max(16, box.height() + 2))


def _size_text(n: int) -> str:
    """文件大小，人话：不足 1KB 给字节，其余给一位小数。"""
    if n < 1024:
        return f"{n} B"
    if n < 1024 * 1024:
        return f"{n / 1024:.1f} KB"
    return f"{n / 1024 / 1024:.1f} MB"


def _kind_badge(name: str) -> str:
    """小方块上那个字：文 / 码 / 图 / 音 / 影 / 页 / 件。

    用汉字不用 emoji——换台机器字体就可能塌成方框，汉字永远在。
    """
    k = artifacts.kind_of(name)
    if k == "image":
        return "图"
    if k == "audio":
        return "音"
    if k == "video":
        return "影"
    ext = Path(name).suffix.lower()
    if ext in (".md", ".txt", ".log", ".json", ".csv"):
        return "文"
    if ext in (".py", ".ps1", ".bat", ".sh", ".js", ".html", ".css"):
        return "码"
    if ext == ".pdf":
        return "页"
    return "件"


def _mmss(ms: int) -> str:
    """毫秒 → 3:07。音频卡上只放这个精度，秒以下没人看。"""
    s = max(0, int(ms or 0)) // 1000
    return f"{s // 60}:{s % 60:02d}"


# 全场只许一张卡在响。两个播放器同时出声，人第一反应是"界面坏了"。
# 除了卡片上的小播放器，右栏预览也有一个（第八十三刀），所以两边要互相让：
# 卡片开始响 → 走 _HUSH_HOOK 把右栏那台按停。
_PLAYING = {"card": None}
_HUSH_HOOK = [None]          # 由主窗口挂上：把右栏播放器停掉


def _hush(me) -> None:
    cur = _PLAYING.get("card")
    if cur is not None and cur is not me and getattr(cur, "_player", None) is not None:
        cur._player.pause()
    _PLAYING["card"] = me
    if me is not None and callable(_HUSH_HOOK[0]):
        _HUSH_HOOK[0]()


def set_hush_hook(fn) -> None:
    """主窗口挂上来：卡片开始响时，顺手把右栏那台停掉。"""
    _HUSH_HOOK[0] = fn


class ArtifactCard(QWidget):
    """落盘产物的卡：能看的直接看，能听的直接听，其余点开用系统程序。

    为什么按类型分档：一张写着「配音-1217-1830.wav · 320 KB」的卡，对音频来说
    等于什么都没说——人想知道的是「念成什么样」。缩略图和播放条不是装饰，
    是「让你当场判断这东西要不要留」。

    点法（第七十七刀改的）：
      单击 —— 右栏放大看（预览面板），不离开这一屏
      双击 —— 直接用系统程序打开。**留着这条快速路**：想听想播的时候，
              先去右栏再点「打开」是两步，双击是一步
    以前单击就是开系统程序，一碰就弹窗，反而不好挑——挑的时候不该有窗口跳出来。
    """

    preview_requested = Signal(str, str, int, str)   # path, name, size, kind

    def __init__(self, path: str, name: str = "", size: int = 0,
                 kind: str = "", parent=None):
        super().__init__(parent)
        self.path = path
        self._name = name or ""
        self._size = int(size or 0)
        self.kind = kind or artifacts.kind_of(path)
        self._player = None
        self._out = None
        self._sliding = False
        self.setObjectName("artifactCard")
        # QWidget 的子类不吃样式表里的 background/border，除非打开这个属性。
        # 不开的话卡片就是「一片透明的字」——白字直接压在聊天底上，看不出是个卡。
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip(path)

        if self.kind == "image":
            self._build_image(name, size)
        elif self.kind == "audio":
            self._build_audio(name, size)
        elif self.kind == "video":
            self._build_video(name, size)
        else:
            self._build_plain(name, size)

    # ---------- 四种长相 ----------

    def _title_row(self, name: str, size: int) -> QHBoxLayout:
        line = QHBoxLayout()
        line.setContentsMargins(0, 0, 0, 0)
        line.setSpacing(6)
        title = QLabel(name or Path(self.path).name, self)
        title.setObjectName("artifactName")
        meta = QLabel(_size_text(size), self)
        meta.setObjectName("artifactMeta")
        line.addWidget(title)
        line.addWidget(meta)
        line.addStretch(1)
        return line

    def _where(self) -> QLabel:
        w = QLabel(self.path, self)
        w.setObjectName("artifactMeta")
        return w

    def _build_plain(self, name: str, size: int) -> None:
        row = QHBoxLayout(self)
        row.setContentsMargins(12, 10, 12, 10)
        row.setSpacing(10)

        badge = QLabel(_kind_badge(name or self.path), self)
        badge.setObjectName("artifactBadge")
        badge.setAlignment(Qt.AlignCenter)
        badge.setFixedSize(32, 32)

        col = QVBoxLayout()
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(3)
        col.addLayout(self._title_row(name, size))
        col.addWidget(self._where())
        row.addWidget(badge)
        row.addLayout(col, 1)

    def _build_image(self, name: str, size: int) -> None:
        v = QVBoxLayout(self)
        v.setContentsMargins(10, 10, 12, 10)
        v.setSpacing(6)

        thumb = QLabel(self)
        thumb.setObjectName("artThumb")
        thumb.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        pm = QPixmap(self.path)
        if pm.isNull():
            thumb.setText("（这张图画不出来）")
            thumb.setObjectName("artifactMeta")
        else:
            # 先按宽度收，再按高度收：竖图横图都不至于把对话流撑成一张海报
            s = pm.scaledToWidth(min(pm.width(), 420), Qt.SmoothTransformation)
            if s.height() > 260:
                s = pm.scaledToHeight(260, Qt.SmoothTransformation)
            thumb.setPixmap(s)
            # 卡跟着图收窄。撑满整列的话，右边会空出一大片死白——
            # 看着不像「给你看这张图」，像「一张没摆好的表格」。
            self.setMaximumWidth(s.width() + 22)      # 左右内边距 10 + 12
            self.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Preferred)
        v.addWidget(thumb)
        v.addLayout(self._title_row(name, size))
        v.addWidget(self._where())

    def _build_audio(self, name: str, size: int) -> None:
        # 卡里那颗 ▶ 管试听，整卡单击管右栏预览；进度条自己吃鼠标，互不打扰
        row = QHBoxLayout(self)
        row.setContentsMargins(12, 10, 12, 10)
        row.setSpacing(10)

        self.play_btn = QPushButton("▶", self)
        self.play_btn.setObjectName("artPlay")
        self.play_btn.setFixedSize(34, 34)
        self.play_btn.setCursor(Qt.PointingHandCursor)
        self.play_btn.setToolTip("播放 / 暂停（双击卡片用系统播放器打开）")
        self.play_btn.clicked.connect(self._toggle)
        if QMediaPlayer is None:
            self.play_btn.setToolTip("这个环境缺音频后端，点了用系统播放器开")

        col = QVBoxLayout()
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(4)
        col.addLayout(self._title_row(name, size))

        self.bar = QSlider(Qt.Horizontal, self)
        self.bar.setObjectName("artBar")
        self.bar.setRange(0, 0)
        self.bar.sliderPressed.connect(self._grab_slider)
        self.bar.sliderReleased.connect(self._release_slider)
        self.bar.sliderMoved.connect(self._seek)
        self.clock = QLabel("0:00 / 0:00", self)
        self.clock.setObjectName("artifactMeta")

        line = QHBoxLayout()
        line.setContentsMargins(0, 0, 0, 0)
        line.setSpacing(8)
        line.addWidget(self.bar, 1)
        line.addWidget(self.clock)
        col.addLayout(line)

        row.addWidget(self.play_btn)
        row.addLayout(col, 1)

    def _build_video(self, name: str, size: int) -> None:
        row = QHBoxLayout(self)
        row.setContentsMargins(12, 10, 12, 10)
        row.setSpacing(10)

        cover = QLabel("▶", self)
        cover.setObjectName("artCover")
        cover.setAlignment(Qt.AlignCenter)
        cover.setFixedSize(96, 54)

        col = QVBoxLayout()
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(3)
        col.addLayout(self._title_row(name, size))
        hint = QLabel("点开在右栏看，双击用系统播放器打开", self)
        hint.setObjectName("artifactMeta")
        col.addWidget(hint)
        col.addWidget(self._where())

        row.addWidget(cover)
        row.addLayout(col, 1)

    # ---------- 音频 ----------

    def _ensure_player(self) -> bool:
        if QMediaPlayer is None:
            return False
        if self._player is not None:
            return True
        self._player = QMediaPlayer(self)
        self._out = QAudioOutput(self)
        self._out.setVolume(0.9)
        self._player.setAudioOutput(self._out)
        self._player.setSource(QUrl.fromLocalFile(self.path))
        self._player.durationChanged.connect(self._on_duration)
        self._player.positionChanged.connect(self._on_position)
        self._player.playbackStateChanged.connect(self._on_state)
        return True

    def _toggle(self) -> None:
        if not self._ensure_player():
            self.open()                          # 没后端：退回系统播放器
            return
        if self._player.playbackState() == QMediaPlayer.PlayingState:
            self._player.pause()
            return
        _hush(self)                              # 出声之前先把上一张停了
        self._player.play()

    def _on_state(self, _state) -> None:
        playing = self._player.playbackState() == QMediaPlayer.PlayingState
        self.play_btn.setText("❚❚" if playing else "▶")

    def _on_duration(self, ms: int) -> None:
        self.bar.setRange(0, max(0, int(ms)))
        self._paint_clock(self._player.position() if self._player else 0,
                          ms)

    def _on_position(self, ms: int) -> None:
        if not self._sliding:
            self.bar.setValue(int(ms))
        d = self._player.duration() if self._player else 0
        self._paint_clock(ms, d)

    def _paint_clock(self, pos: int, total: int) -> None:
        self.clock.setText(f"{_mmss(pos)} / {_mmss(total)}")

    def _grab_slider(self) -> None:
        self._sliding = True                 # 拖着的时候别让 positionChanged 抢滑块

    def _release_slider(self) -> None:
        self._sliding = False

    def _seek(self, v: int) -> None:
        if self._player is not None:
            self._player.setPosition(int(v))

    # ---------- 打开 ----------

    def open(self) -> None:
        """用系统默认程序打开。单独成方法，为的是能测——测试不该真拉起记事本。

        走 artifacts.open_file 双通道路由；卡片上没有独立提示位，失败把原因写进 tooltip。
        """
        ok, msg = artifacts.open_file(self.path)
        if not ok:
            self.setToolTip(msg)

    def mousePressEvent(self, event) -> None:
        # 单击只往右栏送，不弹窗。音频卡也一样：整卡点开在右栏看名字/路径/另存，
        # 播放仍归里面那颗 ▶（按钮自己吃点击，走不到这儿）。
        if event.button() == Qt.LeftButton:
            self.preview_requested.emit(self.path, self._name, self._size,
                                        self.kind)
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            self.open()                      # 快速路：直接拿系统程序开
        super().mouseDoubleClickEvent(event)


class ChatView(QScrollArea):
    retry_requested = Signal(str)     # 用户想重发的那句
    edit_requested = Signal(str)
    files_dropped = Signal(list)      # 拖进来的本地路径
    answer_ready = Signal(str, list)  # 用户在提问卡片上选完了：call_id, picks
    preview_requested = Signal(str, str, int, str)   # 有人点了产物卡：path, name, size, kind

    # 正文列的最大宽度。900 换算下来一行中文四十来字，
    # 正好是"眼睛一跳到行尾、不用回头找"的长度。窗口再宽也不拉长。
    MAX_COL = 900

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("chatArea")
        self.setWidgetResizable(True)
        self.setFrameShape(QScrollArea.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)

        self._host = QWidget()
        self._host.setObjectName("chatHost")
        # 内容列：所有消息限制在一条"书页"宽度里、水平居中。
        # 最大化之后如果不管，长段落会横跨 1900px——一行上百个字，
        # 眼珠要来回扫，读完上一行找不回下一行。这不是审美，是读不下去。
        # 窄窗口时列宽自动收到可用宽度，不会出横向滚动。
        outer = QHBoxLayout(self._host)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self._col = QWidget()
        outer.addStretch(1)
        outer.addWidget(self._col)
        outer.addStretch(1)

        self._v = QVBoxLayout(self._col)
        self._v.setContentsMargins(20, 16, 20, 18)
        self._v.setSpacing(16)
        self._v.addStretch(1)            # 末尾留伸缩，消息往上堆
        self.setWidget(self._host)

        self._md = ""                    # 全文 Markdown，调试和导出用
        self._bot = None                 # 正在流式写入的那条（BotRow）
        self._round_bot = None           # 这一轮刚收口的回复，产物卡往它里面插
        self._last_user = ""             # 供重试/编辑定位
        self._last_ts = ""
        self._pending = ""
        self._pending_reason = ""
        self._cards = {}                 # call_id → QuestionCard
        self._artifacts = set()          # 这一屏已经出过卡的文件，别重复
        self._thumbs = set()             # 这一屏已经出过缩略的附件 id，别重复

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(80)
        self._timer.timeout.connect(self._flush)

        # 回到底部的小圆钮，浮在右下角
        self._jump = QPushButton("↓", self.viewport())
        self._jump.setObjectName("jumpBottom")
        self._jump.setFixedSize(34, 34)
        self._jump.setCursor(Qt.PointingHandCursor)
        self._jump.setToolTip("回到最新一条")
        self._jump.clicked.connect(lambda: self._scroll_bottom(force=True))
        self._jump.hide()

        sb = self.verticalScrollBar()
        sb.valueChanged.connect(self._sync_jump)
        sb.rangeChanged.connect(self._on_range)
        # 刚铺完的历史，内容高度还会变（图片加载、折行重算），得跟着贴底
        self._want_bottom = False

        self.setAcceptDrops(True)
        self.viewport().setAcceptDrops(True)
        self.viewport().installEventFilter(self)

        tts.set_interrupt_hook(self._deselect_speak)
        self._sync_col()                 # 先定列宽，再往里放东西
        self.reset()

    # ---------- 拖文件进来 ----------

    def dragEnterEvent(self, event) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            super().dragEnterEvent(event)

    def dragMoveEvent(self, event) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            super().dragMoveEvent(event)

    def dropEvent(self, event) -> None:
        paths = [u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()]
        if paths:
            self.files_dropped.emit(paths)
            event.acceptProposedAction()
        else:
            super().dropEvent(event)

    def eventFilter(self, obj, event):
        """滚动区的拖放落在 viewport 上，转给自己处理。"""
        if obj is self.viewport():
            t = event.type()
            if t == QEvent.Drop:
                self.dropEvent(event)
                return True
            if t == QEvent.DragEnter:
                self.dragEnterEvent(event)
                return event.isAccepted()
            if t == QEvent.DragMove:
                self.dragMoveEvent(event)
                return True
        return super().eventFilter(obj, event)

    # ---------- 写入接口 ----------

    def append_user(self, text: str, images: list = None) -> None:
        self._finish()
        self._round_bot = None           # 新的一问，上一轮的卡就归上一轮
        if not self._md:                 # 还停在欢迎语上，说话前把它撤掉
            self._clear()
        tag = f"{len(images)} 张图 " if images else ""
        self._md += f"**你 ▸** {tag}{text}\n\n"
        self._last_user = text
        self._last_ts = time.strftime("%H:%M")
        bubble = UserBubble(text, images)
        bubble.setToolTip(f"{self._last_ts}")
        self._add(bubble)
        self._scroll_bottom(force=True)

    def _ensure_bot(self) -> None:
        if self._bot is not None:
            return
        self._bot = BotRow("", theme.colors(), user_text=self._last_user,
                           on_retry=self.retry_requested.emit,
                           on_edit=self.edit_requested.emit,
                           ts=getattr(self, "_last_ts", ""))
        self._bot.show_actions(False)
        self._add(self._bot)

    def append_delta(self, piece: str) -> None:
        self._ensure_bot()
        self._pending += piece
        if not self._timer.isActive():
            self._timer.start()

    def append_reasoning(self, piece: str) -> None:
        """思考模式的推理片段。它先于正文到达，所以这里要先建壳。"""
        self._ensure_bot()
        self._pending_reason += piece
        if not self._timer.isActive():
            self._timer.start()

    def append_question(self, call_id: str, question: str, options: list,
                        multi: bool = False, hint: str = "") -> None:
        """模型停下来问话：把选项做成卡片插进对话流里。"""
        self._finish()
        card = QuestionCard(call_id, question, options, multi, hint)
        card.picked.connect(self._on_card_picked)
        self._cards[call_id] = card
        self._add(card)
        self._scroll_bottom(force=True)

    def _on_card_picked(self, call_id: str, picks: list) -> None:
        card = self._cards.get(call_id)
        if card is not None:
            card.mark(picks)          # 点了就先定格，别等内核回来
        self.answer_ready.emit(call_id, picks)

    def resolve_question(self, call_id: str, picks: list) -> None:
        """内核那边已经有结论了（比如超时跳过），把卡片一并定格。"""
        card = self._cards.get(call_id)
        if card is not None and not card._answered:
            card.mark(picks or ["（跳过）"])

    def finish_questions(self) -> None:
        """这一轮跑完了，还没人点的卡片就别留着了，免得点了没反应。"""
        for card in self._cards.values():
            if not card._answered:
                card.mark(["（未选，已跳过）"])

    def append_error(self, message: str) -> None:
        self._finish()
        self._add(NoticeLine(f"⚠️ {message}"))
        self._scroll_bottom(force=True)

    def append_notice(self, text: str, ok: bool = False) -> None:
        """一条独立提示（定时任务跑完、盯屏有变化），不掺进对话正文。"""
        self._finish()
        self._add(NoticeLine(text, ok=ok))
        # 用 stick_bottom 而不是一次性 _scroll_bottom：刚插进来的控件还没排版，
        # 这时 setValue(maximum()) 拿到的是旧的底，提示会被顶出视口——
        # 实测后台任务跑完的通知就这么「看不见」了，要手动点↓才露出来。
        self.stick_bottom()

    def close_message(self) -> None:
        self._finish()

    def append_artifact(self, path: str, name: str = "", size: int = 0,
                        kind: str = "") -> None:
        """落盘产物出一张卡。同一个文件在这一屏只出一张——写两遍不该出两张卡。

        有正文就挂在那条回复的按钮上面（见 BotRow.add_footer）；
        这一轮压根没写字（纯工具活），就单独落一张。
        """
        if not path or path in self._artifacts:
            return
        self._artifacts.add(path)
        card = ArtifactCard(path, name, size, kind)
        card.preview_requested.connect(self.preview_requested)
        self._finish()          # 收口，顺手把这条回复记进 _round_bot
        if self._round_bot is not None:
            self._round_bot.add_footer(card)
        else:
            self._add(card)
        self.stick_bottom()

    def append_images(self, att_ids: list) -> None:
        """工具回传的附件图（出图 / 截图 / 抽帧）：贴进当前这条回复下面。

        附件通道和落盘产物是两条路：产物走 __ART__ 标记 / ARTIFACT_ARGS 出 ArtifactCard，
        这里走 [[attach:att://]] 出缩略。同一轮一张图只出一次；还没建回复壳就先建一条。
        """
        fresh = [a for a in (att_ids or []) if a and a not in self._thumbs
                 and attach.local_path(a)]
        if not fresh:
            return
        for a in fresh:
            self._thumbs.add(a)
        self._finish()
        row = self._round_bot if self._round_bot is not None else None
        if row is None:
            self._ensure_bot()
            row = self._bot
        row.add_images(fresh)
        self.stick_bottom()

    # ---------- 时间线与计量 ----------

    def append_step(self, name: str, args: dict, call_id: str) -> None:
        """开始调一个工具：进这条回答的时间线。

        不往全局面板走——工具调用是「这一轮的过程」，人看回答时顺手就该看见。
        """
        self._ensure_bot()
        self._bot.timeline.add_call(name, args or {}, call_id)
        self.stick_bottom()

    def finish_step(self, call_id: str, ok: bool, elapsed: float = 0.0,
                    output: str = "") -> None:
        """一步收工。带上 `output`：点开这一行时要能看见真回执，不是只有"成了/败了"。"""
        row = self._bot if self._bot is not None else self._round_bot
        if row is not None:
            row.timeline.finish(call_id, ok, elapsed, output)

    def append_metrics(self, data: dict) -> None:
        """这一轮的账。流式里会一直来，就地覆盖同一行，不会堆成一片。

        必须优先挂回**这一轮已经收口的那条**（`_round_bot`）：METRICS 的最后
        一次（final）常常在 DONE 之后才到，那时 `_bot` 已经交棒了。这里要是
        无脑 `_ensure_bot()`，就会凭空多出一条空回复，把账和产物卡一起拖出正文。
        """
        row = self._bot if self._bot is not None else self._round_bot
        if row is None:
            self._ensure_bot()
            row = self._bot
        row.add_metrics(data)

    def reset(self) -> None:
        tts.stop()
        self._clear()
        self._md = ""
        self._bot = None
        self._round_bot = None
        self._last_user = ""
        self._pending = ""
        self._pending_reason = ""
        self._cards = {}
        self._artifacts = set()
        self._thumbs = set()
        self._add(BotRow(WELCOME, theme.colors()))
        self._scroll_bottom(force=True)

    def render_history(self, messages: list) -> None:
        tts.stop()
        self._clear()
        self._md = ""
        self._bot = None
        self._last_user = ""
        self._pending = ""
        self._pending_reason = ""
        self._cards = {}
        self._thumbs = set()

        rows = [(m.get("role"), (m.get("content") or "").strip(),
                 list(m.get("images") or []), m.get("ui") or {})
                for m in messages
                if ((m.get("content") or "").strip() or m.get("images")
                    or m.get("ui"))]
        if not rows:
            self._add(BotRow(WELCOME, theme.colors()))
            return

        last_user = ""
        for role, text, imgs, ui in rows:
            if role == "user":
                self._md += f"**你 ▸** {text}\n\n"
                self._add(UserBubble(text, imgs))
                last_user = text
            elif role == "assistant":
                self._md += f"**Agent ▸** {text}\n\n"
                row = BotRow(text, theme.colors(), user_text=last_user,
                             on_retry=self.retry_requested.emit,
                             on_edit=self.edit_requested.emit)
                # 这一轮当时怎么跑的：工具流水 + 计量行，从存档里回填。
                # 老会话没有 ui 字段（改动前落的盘），那就只显示正文——
                # 不为了"看着完整"给它编一条空时间线。
                if ui.get("steps"):
                    row.timeline.restore(ui["steps"], ui.get("span") or 0.0)
                if ui.get("metrics"):
                    row.add_metrics(ui["metrics"])
                # 当时给出的产物。文件可能早被删了——那就只剩名字，别画个点开是空的壳。
                # 检查存在只要一次 stat，几毫秒的事，比"翻旧会话看见一堆死卡"划算。
                for a in ui.get("arts") or []:
                    p = str(a.get("path") or "")
                    if not p or not Path(p).exists():
                        continue
                    row.add_footer(ArtifactCard(
                        p, a.get("name") or Path(p).name,
                        int(a.get("size") or 0), a.get("kind") or ""))
                # 工具回传的附件图（出图 / 截图 / 抽帧）：回填缩略。文件早被清掉就跳过，
                # 跟产物卡一个口径，不留点开是空的壳。
                for aid in imgs:
                    if attach.local_path(aid):
                        row.add_images([aid])
                # 推理原文没存（几千字，留在会话里纯占地方），只记了字数。
                # 与其画一个点开是空的盒子，不如这里什么都不显示。
                self._add(row)
            elif role == "note":
                # 系统留下的事实（自检结论）：一行淡提示，不占对话位置
                self._md += f"**自检 ▸** {text}\n\n"
                ln = NoticeLine(text, ok=True)
                self._add(ln)

        self.stick_bottom()

    def restyle(self) -> None:
        """系统换配色后重渲染（颜色是内联在 HTML 里的）。"""
        for i in range(self._v.count()):
            w = self._v.itemAt(i).widget()
            if isinstance(w, BotRow):
                w.body.set_md(w.body._md, theme.colors())
                w.timeline.restyle()
                w._paint_metrics()

    # ---------- 内部 ----------

    def _deselect_speak(self) -> None:
        """新一段朗读开始前，把这一屏所有朗读按钮的高亮撤掉。"""
        for i in range(self._v.count()):
            w = self._v.itemAt(i).widget()
            if isinstance(w, BotRow):
                w.set_speak_active(False)

    def _add(self, widget) -> None:
        self._v.insertWidget(self._v.count() - 1, widget)
        QTimer.singleShot(0, self._relayout)

    def _clear(self) -> None:
        while self._v.count() > 1:
            item = self._v.takeAt(0)
            w = item.widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()

    def _flush(self) -> None:
        stick = self._near_bottom()
        if self._bot is not None:
            if self._pending_reason:
                self._pending_reason, piece = "", self._pending_reason
                self._bot.append_reasoning(piece)
            if self._pending:
                self._pending, piece = "", self._pending
                text = self._bot.body._md + piece
                self._bot.body.set_md(text, theme.colors(), cursor=True)
                self._md += piece
        if stick:
            self._scroll_bottom()

    def _finish(self) -> None:
        """收尾：把缓冲刷干净，顺手抹掉流式光标，露出操作行。"""
        self._flush()
        if self._bot is not None:
            self._bot.finish_reasoning()
            self._bot.timeline.close_run()      # 这一轮的工具流水定稿并收起
            self._bot.body.set_md(self._bot.body._md, theme.colors())
            self._bot.body_empty_hide()         # 一个字都没说就别留个空块
            self._bot.show_actions(True)
            # 记下这一轮的回复：产物卡可能有好几张，第一张收口之后还得插回同一个地方，
            # 否则后面几张会掉到按钮下面，看着像按钮的附属品
            self._round_bot = self._bot
            self._bot = None

    def _near_bottom(self) -> bool:
        sb = self.verticalScrollBar()
        return sb.value() >= sb.maximum() - 80

    def _scroll_bottom(self, force: bool = False) -> None:
        if not force and not self._near_bottom():
            return
        sb = self.verticalScrollBar()
        QTimer.singleShot(0, lambda: sb.setValue(sb.maximum()))

    def stick_bottom(self) -> None:
        """贴住最新一条：内容高度还会继续变的话，变一次跟一次。

        窗口刚起来时排版没定，一次性 setValue(maximum()) 会停在旧的底，
        最后一两条就被顶出视口（历史里那条自检提示就是这么丢的）。
        """
        self._want_bottom = True
        QTimer.singleShot(0, self._stick_now)
        QTimer.singleShot(200, self._stick_now)
        QTimer.singleShot(700, self._stick_now)
        QTimer.singleShot(1600, self._release)   # 一点六秒后把手交还给用户

    def _release(self) -> None:
        self._want_bottom = False
        self._stick_now()

    def _stick_now(self) -> None:
        if not self._want_bottom:
            return
        sb = self.verticalScrollBar()
        sb.setValue(sb.maximum())

    def _on_range(self, lo: int, hi: int) -> None:
        self._sync_jump()
        if self._want_bottom:
            self.verticalScrollBar().setValue(hi)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if self._want_bottom:
            self.stick_bottom()

    def _sync_jump(self) -> None:
        if self._near_bottom():
            self._jump.hide()
        else:
            self._place_jump()
            self._jump.show()
            self._jump.raise_()

    def _place_jump(self) -> None:
        """贴底居中，跟主流聊天工具一个位置。"""
        vp = self.viewport()
        self._jump.move((vp.width() - self._jump.width()) // 2,
                        vp.height() - self._jump.height() - 14)

    def _relayout(self) -> None:
        avail = max(320, self._col.width() - 40)
        maxw = int(avail * 0.74)
        for i in range(self._v.count()):
            w = self._v.itemAt(i).widget()
            if isinstance(w, UserBubble):
                if not w.text:
                    continue
                fm = QFontMetrics(w.label.font())
                natural = fm.horizontalAdvance(w.text) + BUBBLE_PAD
                w.label.setFixedWidth(max(90, min(natural, maxw)))
            elif isinstance(w, BotRow):
                w.body.fit_height()
                if w.reason._used and w.reason._open:
                    w.reason._fit()
            elif isinstance(w, NoticeLine):
                w.fit_height(avail - 8)
        self._place_jump()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._sync_col()
        self._sync_jump()

    def _sync_col(self) -> None:
        """内容列宽 = min(可用宽度, MAX_COL)。窄窗口跟着收，宽窗口不再拉长。"""
        avail = max(320, self.viewport().width() - 8)
        want = min(avail, self.MAX_COL)
        if self._col.width() != want:
            self._col.setFixedWidth(want)
            self._relayout()
