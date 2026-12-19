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
from core import toolnames
from core import wrote as wrotecard
from ui import theme

# 点了卡片上的链接：本地文件就在资源管理器里定位，网址交给系统浏览器。
# 不开 setOpenExternalLinks——那样 file:// 会用默认程序把文件本身打开，
# 而这里要的是「带我去看看东西在哪」。
FILE_TOOLS = ("write_file", "restore_file")

# 参数行能放多少字。面板只有三百来像素宽，一行放不下多少，超了宁可省略——
# 流水是拿来扫的，一行一条才扫得动；想看全的悬停一下有 tooltip。
ARG_CHARS = 44


def brief(args: dict) -> str:
    """把入参压成一行人话。

    JSON 原文（`{"path": "D:\\\\a"}`）在窄面板里既占地方又难读，双反斜杠和花括号
    全是给人添堵的。规矩：挑一个「要看的东西」当主值（路径 / 网址 / 查询词 / 命令），
    其余压成「另 N 项」——想看全的悬停有 tooltip。
    """
    if not args:
        return ""

    def plain(v) -> str:
        s = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)
        return " ".join(str(s).split())

    keys = list(args)
    extra = f"　另 {len(keys) - 1} 项" if len(keys) > 1 else ""
    for k in keys:
        if k.lower() in ("path", "url", "query", "command", "cmd"):
            return plain(args[k]) + extra
    return plain(args[keys[0]]) + extra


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
        head.setSpacing(7)
        self.dot = QLabel("●")
        self.dot.setFixedWidth(11)

        self.title = QLabel(name)
        self.title.setTextFormat(Qt.RichText)

        self.meta = QLabel("运行中…")

        head.addWidget(self.dot)
        head.addWidget(self.title, 1)
        head.addWidget(self.meta)
        root.addLayout(head)

        line = brief(args)
        self.args_label = QLabel("")
        self.args_label.setWordWrap(False)          # 一行一条，流水才扫得动
        if line:
            if len(line) > ARG_CHARS:
                line = line[:ARG_CHARS] + "…"
            self.args_label.setText(line)
            self.args_label.setToolTip(json.dumps(args or {}, ensure_ascii=False, indent=2))
        else:
            self.args_label.hide()
        root.addWidget(self.args_label)

        self.body = QLabel("")
        self.body.setWordWrap(True)
        self.body.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.LinksAccessibleByMouse)
        self.body.setOpenExternalLinks(False)     # 本地文件要定位到目录，不能直接 open
        self.body.linkActivated.connect(self._on_link)
        self.body.setVisible(False)
        root.addWidget(self.body)

        self.restyle()

    def _head(self) -> None:
        """标题：中文名当主角，英文 id 退成旁边的小灰字。

        模型和日志里认的是英文名，排错时要对得上，所以不能干脆抹掉；
        但人扫流水的时候，一眼想看见的是「读文件」而不是 `read_file`。
        这一步失败时名字跟着变红，一串流水里哪个环节出的事一眼能找到。
        """
        c = theme.colors()
        short = toolnames.zh(self.tool_name)
        tint = c["err"] if (self._state and not self._state[0]) else c["fg"]
        if short and short != self.tool_name:
            self.title.setText(
                f'<span style="font-size:12px; font-weight:600; color:{tint};">'
                f'{html.escape(short)}</span>'
                f'<span style="font-size:11px; color:{c["muted"]};">'
                f'&nbsp;&nbsp;·&nbsp;&nbsp;{html.escape(self.tool_name)}</span>'
            )
        else:
            self.title.setText(
                f'<span style="font-size:12px; font-weight:600; color:{tint};">'
                f'{html.escape(self.tool_name)}</span>'
            )

    def mousePressEvent(self, event):
        self._expanded = not self._expanded
        self.body.setVisible(self._expanded)
        super().mousePressEvent(event)

    def finish(self, ok: bool, output: str, elapsed: float):
        self._state = (ok, output, elapsed)
        self._paint()

    def restyle(self) -> None:
        c = theme.colors()
        self.dot.setStyleSheet(f"color:{c['dot_idle']}; font-size:13px;")
        self.meta.setStyleSheet(f"color:{c['muted']}; font-size:11px;")
        self.args_label.setStyleSheet(f"color:{c['args']}; font-size:11px;")
        self._head()
        if self._state:
            self._paint()
        else:
            self.body.setStyleSheet("")

    def _paint(self) -> None:
        c = theme.colors()
        ok, output, elapsed = self._state

        self.dot.setStyleSheet(
            f"color:{c['ok'] if ok else c['err']}; font-size:13px;"
        )
        self.meta.setText(
            f"{elapsed:.2f}s" if elapsed < 60 else f"{elapsed / 60:.1f}min"
        )
        self._head()                     # 失败时名字要跟着变红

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
            "font-family:Consolas,'Cascadia Mono'; font-size:11px;"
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
