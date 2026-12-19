"""单条工具调用卡片：一行摘要 + 点击展开完整入参与返回。

所有颜色取自调色板，切换系统主题时通过 restyle() 重放一次即可。

`web_search` 的返回不按纯文本摊开——那是十几行缩进的小字，在右侧窄面板里
根本没法看。展开时拆回条目，画成一列可点的卡片（标题 / 域名·来源 / 摘要）。
`write_file` / `restore_file` 同理：回执里就写着路径和字数，画成一张文件卡
（文件名 / 目录 / 大小·备份），点一下在资源管理器里定位过去。
拆不出来（格式变了、或者本来就是别的东西）就老老实实退回纯文本。
"""
import html
import json
import os
import subprocess
from urllib.parse import urlparse

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QVBoxLayout

from core import hits as hitparse
from core import wrote as wrotecard
from ui import theme

# 点了卡片上的链接：本地文件就在资源管理器里定位，网址交给系统浏览器。
# 不开 setOpenExternalLinks——那样 file:// 会用默认程序把文件本身打开，
# 而这里要的是「带我去看看东西在哪」。
FILE_TOOLS = ("write_file", "restore_file")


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
        self.body.setOpenExternalLinks(False)     # 本地文件要定位到目录，不能直接 open
        self.body.linkActivated.connect(self._on_link)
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

        # 写盘回执：路径和字数回执里都有，画成一张文件卡
        if ok and self.tool_name in FILE_TOOLS:
            info = wrotecard.parse(output)
            if info:
                self.body.setTextFormat(Qt.RichText)
                self.body.setText(self._file_html(info, c))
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

    def _file_html(self, f: dict, c: dict) -> str:
        """一张文件卡：文件名（点了定位到目录）+ 目录 + 大小 · 备份。"""
        href = html.escape(QUrl.fromLocalFile(f["path"]).toString())
        name = html.escape(f["name"])
        folder = html.escape(f["dir"])
        size = f'{f["size"]:,} {f["unit"]}'

        extra = ""
        backup = f.get("backup") or ""
        if backup and backup != "未备份":
            # 「覆盖」是刚存了一份备份，「恢复」是从某份备份里捞回来，说法不一样
            extra = (" ← 批次 " if f["action"] == "恢复" else " · 已备份 ") + html.escape(backup)
        elif backup == "未备份":
            extra = " · 未备份"

        tint = c["accent"] if f["action"] in ("新建", "恢复") else c["muted"]
        return (
            '<table width="100%" cellspacing="0" cellpadding="0"><tr>'
            '<td style="padding:7px 9px;">'
            f'<a href="{href}" style="text-decoration:none;">'
            f'<span style="color:{c["accent"]}; font-weight:600;">{name}</span></a>'
            f'<span style="color:{tint}; font-size:11px;">　{f["action"]}</span><br>'
            f'<span style="color:{c["muted"]}; font-size:11px;">{folder}</span><br>'
            f'<span style="color:{c["fg"]}; font-size:12px;">{size}{extra}</span>'
            '</td></tr></table>'
        )

    def _on_link(self, link: str) -> None:
        """本地文件：在资源管理器里定位；网址：交给系统浏览器。"""
        if link.startswith("file:"):
            p = os.path.normpath(QUrl(link).toLocalFile())
            if os.path.isfile(p):
                subprocess.Popen(["explorer", f"/select,{p}"])
            elif os.path.isdir(p):
                subprocess.Popen(["explorer", p])
            return
        if link.startswith(("http://", "https://")):
            QDesktopServices.openUrl(QUrl(link))
