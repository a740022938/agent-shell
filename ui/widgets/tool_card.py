"""单条工具调用卡片：一行摘要 + 点击展开完整入参与返回。

所有颜色取自调色板，切换系统主题时通过 restyle() 重放一次即可。

`web_search` 的返回不按纯文本摊开——那是十几行缩进的小字，在右侧窄面板里
根本没法看。展开时拆回条目，画成一列可点的卡片（标题 / 域名·来源 / 摘要）。
拆不出来（格式变了、或者本来就是别的东西）就老老实实退回纯文本。
"""
import html
import json
from urllib.parse import urlparse

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QVBoxLayout

from core import hits as hitparse
from ui import theme


class ToolCard(QFrame):
    def __init__(self, name: str, args: dict, call_id: str = "", parent=None):
        super().__init__(parent)
        self.setObjectName("toolCard")
        self.call_id = call_id
        self.tool_name = name
        self.setCursor(Qt.PointingHandCursor)
        self._expanded = False
        self._state = None      # (ok, output, elapsed)

        root = QVBoxLayout(self)
        root.setContentsMargins(10, 8, 10, 8)
        root.setSpacing(4)

        head = QHBoxLayout()
        head.setSpacing(8)
        self.dot = QLabel("●")
        self.dot.setFixedWidth(12)

        self.title = QLabel(name)
        self.title.setStyleSheet("font-weight:600;")

        self.meta = QLabel("运行中…")

        head.addWidget(self.dot)
        head.addWidget(self.title)
        head.addStretch(1)
        head.addWidget(self.meta)
        root.addLayout(head)

        line = json.dumps(args or {}, ensure_ascii=False)
        if len(line) > 80:
            line = line[:80] + "…"
        self.args_label = QLabel(line)
        self.args_label.setStyleSheet("font-size:12px;")
        self.args_label.setWordWrap(True)
        root.addWidget(self.args_label)

        self.body = QLabel("")
        self.body.setWordWrap(True)
        self.body.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.LinksAccessibleByMouse)
        self.body.setOpenExternalLinks(True)      # 卡片里的标题点了直接开浏览器
        self.body.setVisible(False)
        root.addWidget(self.body)

        self.restyle()

    def mousePressEvent(self, event):
        self._expanded = not self._expanded
        self.body.setVisible(self._expanded)
        super().mousePressEvent(event)

    def finish(self, ok: bool, output: str, elapsed: float):
        self._state = (ok, output, elapsed)
        self._paint()

    def restyle(self) -> None:
        c = theme.colors()
        self.dot.setStyleSheet(f"color:{c['dot_idle']}; font-size:14px;")
        self.title.setStyleSheet(f"font-weight:600; color:{c['fg']};")
        self.meta.setStyleSheet(f"color:{c['muted']}; font-size:12px;")
        self.args_label.setStyleSheet(f"color:{c['args']}; font-size:12px;")
        if self._state:
            self._paint()
        else:
            self.body.setStyleSheet("")

    def _paint(self) -> None:
        c = theme.colors()
        ok, output, elapsed = self._state

        self.dot.setStyleSheet(
            f"color:{c['ok'] if ok else c['err']}; font-size:14px;"
        )
        self.meta.setText(
            f"{elapsed:.2f}s" if elapsed < 60 else f"{elapsed / 60:.1f}min"
        )

        # 搜索结果：拆得出条目就画卡片，拆不出就往下走纯文本（不会更糟）
        if ok and self.tool_name == "web_search":
            cards = hitparse.parse(output)
            if cards:
                self.body.setTextFormat(Qt.RichText)
                self.body.setText(self._cards_html(cards, c))
                self.body.setStyleSheet(
                    f"background:{c['ok_bg']}; border-radius:6px; padding:2px;"
                )
                return

        text = output if output.strip() else "（无输出）"
        if len(text) > 4000:
            text = text[:4000] + "\n…（已截断）"
        self.body.setTextFormat(Qt.PlainText)
        self.body.setText(text)
        bg, fg = (c["ok_bg"], c["ok_fg"]) if ok else (c["err_bg"], c["err_fg"])
        self.body.setStyleSheet(
            f"color:{fg}; background:{bg}; border-radius:6px; padding:8px;"
            "font-family:Consolas,'Cascadia Mono'; font-size:12px;"
        )

    def _cards_html(self, cards: list, c: dict) -> str:
        """一列结果卡：标题（可点）+ 域名 · 来源 + 截断的摘要。"""
        rows = []
        for h in cards:
            url = html.escape(h["url"])
            title = html.escape(h["title"] or h["url"])
            host = urlparse(h["url"]).netloc or h["url"]
            meta = html.escape(host)
            if h.get("engine"):
                meta += " · " + html.escape(h["engine"])

            snip = h.get("snippet") or ""
            if len(snip) > 96:
                snip = snip[:96] + "…"

            part = (
                f'<tr><td style="padding:7px 9px;">'
                f'<a href="{url}" style="text-decoration:none;">'
                f'<span style="color:{c["accent"]}; font-weight:600;">{title}</span>'
                f'</a><br>'
                f'<span style="color:{c["muted"]}; font-size:11px;">{meta}</span>'
            )
            if snip:
                part += (f'<br><span style="color:{c["fg"]}; font-size:12px;">'
                         f'{html.escape(snip)}</span>')
            rows.append(part + "</td></tr>")

        return ('<table cellspacing="0" cellpadding="0" width="100%">'
                + "".join(rows) + "</table>")
