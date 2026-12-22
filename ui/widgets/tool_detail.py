"""一步工具调用的「展开详情」：完整入参 + 返回怎么画。

这块以前长在右侧「工具流水」的卡片里。第七十四刀把流水并进对话之后，
它成了时间线每一步点开的身体——**能力一处不丢**：

  - `web_search` 的返回不摊成十几行小字，拆成一列可点条目（标题 / 域名 · 来源 / 摘要）
  - `write_file` / `restore_file` 画成一张文件卡（文件名 / 目录 / 大小 · 备份），
    点一下在资源管理器里定位过去
  - 拆不出来（格式变了、或者本来就是别的东西）老老实实退回纯文本，不假装

为什么单独一个文件：它是「怎么把回执画成人能看的样子」这一件事，
和「时间线怎么排、什么时候摊开」是两件事。混在一起，调版式就得动解析。
"""
import html
import json
import os
import subprocess
from urllib.parse import urlparse

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget

from core import hits as hitparse
from core import wrote as wrotecard
from ui import theme

# 点了详情里的链接：本地文件在资源管理器里定位，网址交给系统浏览器。
# 不开 setOpenExternalLinks——那样 file:// 会用默认程序把文件本身打开，
# 而这里要的是「带我去看看东西在哪」。
FILE_TOOLS = ("write_file", "restore_file")

# 参数行能放多少字：一行放不下就省略，想看全的悬停有 tooltip
ARG_CHARS = 44


def brief(args: dict, trunc: bool = True) -> str:
    """把入参压成一行人话。

    JSON 原文（`{"path": "D:\\\\a"}`）在窄地方既占地方又难读，双反斜杠和花括号
    全是给人添堵的。规矩：挑一个「要看的东西」当主值（路径 / 网址 / 查询词 / 命令），
    其余压成「另 N 项」——想看全的点开详情，或者悬停看 tooltip。

    `trunc=False` 取完整主值（给 tooltip 用）；默认按 ARG_CHARS 省略，长命令/长路径
    不再铺一整行。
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
            val = plain(args[k])
            break
    else:
        val = plain(args[keys[0]])
    if trunc and len(val) > ARG_CHARS:
        val = val[:ARG_CHARS] + "…"
    return val + extra


class ToolDetail(QWidget):
    """展开区：上面是完整入参，下面是返回（按工具挑画法）。

    `output=None` 是一个有意义的取值：**这条返回没存进会话**。
    旧会话翻出来点开，只该说"当时只存了调了什么"，不能画一个「（无输出）」
    假装这个工具真的什么都没返回。
    """

    def __init__(self, name: str, args: dict = None, parent=None):
        super().__init__(parent)
        self.tool_name = name
        self._args = dict(args or {})
        self._state = None               # (ok, output, elapsed)

        v = QVBoxLayout(self)
        v.setContentsMargins(14, 2, 0, 4)
        v.setSpacing(4)

        if self._args:
            self.args_label = QLabel(json.dumps(self._args, ensure_ascii=False, indent=2))
            self.args_label.setWordWrap(True)
            self.args_label.setTextFormat(Qt.PlainText)
            self.args_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
            v.addWidget(self.args_label)
        else:
            self.args_label = None

        self.body = QLabel("")
        self.body.setWordWrap(True)
        self.body.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.LinksAccessibleByMouse)
        self.body.setOpenExternalLinks(False)     # 本地文件要定位到目录，不能直接 open
        self.body.linkActivated.connect(self._on_link)
        self.body.setVisible(False)
        v.addWidget(self.body)

        self.restyle()

    # ---------- 写入 ----------

    def set_result(self, ok: bool, output, elapsed: float = 0.0) -> None:
        self._state = (bool(ok), output, float(elapsed or 0.0))
        self._paint()

    def restyle(self) -> None:
        c = theme.colors()
        if self.args_label is not None:
            self.args_label.setStyleSheet(
                f"color:{c['args']}; font-family:Consolas,'Cascadia Mono';"
                "font-size:11px; padding:2px 6px;")
        if self._state:
            self._paint()

    # ---------- 画 ----------

    def _paint(self) -> None:
        c = theme.colors()
        ok, output, _elapsed = self._state

        if output is None:                    # 旧会话：只有"调了什么"，没有返回
            self.body.setTextFormat(Qt.PlainText)
            self.body.setText("（这条是旧会话，只存了「调了什么」，返回没存）")
            self.body.setStyleSheet(
                f"color:{c['muted']}; font-size:11px; padding:4px 8px;")
            self.body.setVisible(True)
            return

        # 搜索结果：拆得出条目就画卡片，拆不出就往下走纯文本（不会更糟）
        if ok and self.tool_name == "web_search":
            cards = hitparse.parse(output)
            if cards:
                self.body.setTextFormat(Qt.RichText)
                self.body.setText(self._cards_html(cards, c))
                self.body.setStyleSheet(
                    f"background:{c['ok_bg']}; border-radius:6px; padding:2px;")
                self.body.setVisible(True)
                return

        # 写盘回执：路径和字数回执里都有，画成一张文件卡
        if ok and self.tool_name in FILE_TOOLS:
            info = wrotecard.parse(output)
            if info:
                self.body.setTextFormat(Qt.RichText)
                self.body.setText(self._file_html(info, c))
                self.body.setStyleSheet(
                    f"background:{c['ok_bg']}; border-radius:6px; padding:2px;")
                self.body.setVisible(True)
                return

        text = output if str(output).strip() else "（无输出）"
        if len(text) > 4000:
            text = text[:4000] + "\n…（已截断）"
        self.body.setTextFormat(Qt.PlainText)
        self.body.setText(text)
        bg, fg = (c["ok_bg"], c["ok_fg"]) if ok else (c["err_bg"], c["err_fg"])
        self.body.setStyleSheet(
            f"color:{fg}; background:{bg}; border-radius:6px; padding:8px;"
            "font-family:Consolas,'Cascadia Mono'; font-size:11px;")
        self.body.setVisible(True)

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
