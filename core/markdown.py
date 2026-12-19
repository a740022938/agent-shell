"""Markdown → HTML，给 QTextBrowser 用（纯标准库）。

只覆盖对话里真会出现的语法：标题、段落、列表、表格、代码块、引用、分隔线，
行内 code / 粗体 / 斜体 / 删除线 / 链接。颜色全部来自调色板，
所以同一份文本在深浅色下都能看。

Qt 的富文本是 HTML 子集，不支持 flex、line-height 之外的复杂 CSS，
所以这里刻意用 <table>、<p style> 这类老派结构。
"""
import html
import re

from . import syntax
from .palette import LIGHT

_CODE = re.compile(r"`([^`\n]+)`")
_BOLD = re.compile(r"\*\*(.+?)\*\*")
_ITAL = re.compile(r"(?<!\*)\*([^*\n]+)\*(?!\*)")
_STRIKE = re.compile(r"~~(.+?)~~")
_LINK = re.compile(r"\[([^\]]+)\]\((https?://[^)\s]+)\)")
# 裸网址：模型经常直接甩一条 URL，不写 [文字](url)。中文标点和括号当边界，
# 不然「见 https://a.com，后面还有话」会把逗号吃进链接里。
# 星号也算边界——`**https://a.com**` 这种「加粗包着网址」太常见，
# 不挡住的话尾部的 ** 会被吃进 href，粗体标记就露在外面了。
_BARE_URL = re.compile(r'https?://[^\s<>"\'“”‘’（）()\[\]{}，。；：！？、*]+')
_SEP = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")
_HEAD = re.compile(r"^(#{1,6})\s+(.*)$")
_UL = re.compile(r"^(\s*)[-*+•·]\s+(.*)$")
_OL = re.compile(r"^(\s*)\d+[.)]\s+(.*)$")
_QUOTE = re.compile(r"^>\s?(.*)$")

FONT = "'Microsoft YaHei UI','Microsoft YaHei',sans-serif"
MONO = "Consolas,'Cascadia Mono',monospace"
BODY_PX = 15


def _code_html(text: str, c: dict) -> str:
    return (f'<span style="background:{c["code_bg"]};color:{c["code_fg"]};'
            f'font-family:{MONO};font-size:{BODY_PX - 1}px;">'
            + html.escape(text) + "</span>")


def _bare_html(raw: str, c: dict) -> str:
    """裸网址 → 可点的链接。太长的只显示车头，完整地址放进 title 当提示。

    句尾的标点要留在链接外面：「见 https://a.com.」里那个句号不该变蓝。
    """
    url, tail = raw, ""
    while url and url[-1] in ".,:!?":
        tail = url[-1] + tail
        url = url[:-1]
    shown = url if len(url) <= 64 else url[:61] + "…"
    return (f'<a href="{url}" title="{url}" '
            f'style="color:{c["accent"]};text-decoration:none;">{shown}</a>' + tail)


def _inline(text: str, c: dict) -> str:
    """行内语法。先把行内代码换成占位符，免得里面的 ** 被当成粗体。

    链接也走占位符：生成出来的 <a href="https://…"> 里就含网址，
    不挡住的话裸网址那一遍会把 href 里的地址再包一层链接。
    """
    tokens = []

    def stash(fragment: str) -> str:
        tokens.append(fragment)
        return f"\x00{len(tokens) - 1}\x00"

    # 行内码先抠出来、再整体转义。_code_html 自己会转义一次，这里要是先
    # escape 再交给它，`<目录>` 就成了 &amp;lt;目录&amp;gt;，到 Qt 手里解析
    # 一趟就显示成字面的 &lt;目录&gt;——模型写命令示例最爱用 <目录> 这种占位符。
    s = _CODE.sub(lambda m: stash(_code_html(m.group(1), c)), text)
    s = html.escape(s)
    s = _LINK.sub(lambda m: stash(
        f'<a href="{m.group(2)}" style="color:{c["accent"]};'
        f'text-decoration:none;">{m.group(1)}</a>'), s)
    s = _BARE_URL.sub(lambda m: stash(_bare_html(m.group(0), c)), s)
    s = _BOLD.sub(r"<b>\1</b>", s)
    s = _STRIKE.sub(r"<s>\1</s>", s)
    s = _ITAL.sub(r"<i>\1</i>", s)
    for i, frag in enumerate(tokens):
        s = s.replace(f"\x00{i}\x00", frag)
    return s


def _split_row(line: str) -> list:
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|"):
        s = s[:-1]
    return [cell.strip() for cell in s.split("|")]


def _table_html(rows: list, c: dict) -> str:
    head, body = rows[0], rows[1:]
    cell = (f'border:1px solid {c["border"]};padding:6px 10px;'
            f'font-size:{BODY_PX - 1}px;')
    out = [f'<table cellspacing="0" cellpadding="0" '
           f'style="border-collapse:collapse;margin:10px 0;">']

    out.append("<tr>")
    for h in head:
        out.append(f'<td style="{cell}background:{c["ghost_bg"]};'
                   f'font-weight:600;">{_inline(h, c)}</td>')
    out.append("</tr>")

    for row in body:
        out.append("<tr>")
        for i in range(len(head)):
            val = row[i] if i < len(row) else ""
            out.append(f'<td style="{cell}">{_inline(val, c)}</td>')
        out.append("</tr>")

    out.append("</table>")
    return "".join(out)


def _pre_html(code: str, lang: str, c: dict, codes) -> str:
    """代码块。codes 不为 None 时加一条「语言 · 复制」的标题栏。

    复制按钮是个 copy:N 链接，由 ChatView 接住后写剪贴板。
    正文走 syntax.highlight 上色，认不出的语言就只染注释/字符串/数字。
    """
    body = syntax.highlight(code, lang, c)
    if codes is None:
        return (f'<pre style="background:{c["pre_bg"]};color:{c["pre_fg"]};'
                f'font-family:{MONO};font-size:{BODY_PX - 2}px;'
                f'border:1px solid {c["border"]};'
                f'padding:10px 12px;margin:10px 0;white-space:pre-wrap;">'
                + body + "</pre>")

    idx = len(codes)
    codes.append(code)
    left = (f'<span style="color:{c["muted"]};font-size:11px;'
            f'font-family:{MONO};">{html.escape(lang or "text")}</span>')
    right = (f'<a href="copy:{idx}" style="color:{c["accent"]};font-size:11px;'
             f'text-decoration:none;">复制</a>')
    # 标题栏用两个单元格做左右分栏（Qt 的 HTML 子集没有 flex，只能这么来）。
    # 代价是两个单元格之间会有一条 1px 的分隔线，不影响使用。
    # Qt 的 HTML 子集没有 flex，左右分栏只能用表格。但 table 上的 border 会被
    # Qt 应用到每个单元格，两个单元格之间就多出一条 1px 竖线（看着像根柱子）。
    # 所以表格自己不带框：顶栏与下面的 pre 同色，贴上去就是一条标题条。
    bar = ('<table width="100%" border="0" cellspacing="0" cellpadding="0" '
           f'style="background:{c["pre_bg"]};border:0;'
           'margin:10px 0 0 0;"><tr>'
           f'<td style="padding:5px 12px;border:0;">{left}</td>'
           f'<td align="right" style="padding:5px 12px;border:0;">{right}</td>'
           "</tr></table>")
    return (bar + f'<pre style="background:{c["pre_bg"]};color:{c["pre_fg"]};'
            f'font-family:{MONO};font-size:{BODY_PX - 2}px;'
            f'border:1px solid {c["border"]};'
            'padding:10px 12px;margin:0 0 10px 0;white-space:pre-wrap;">'
            + body + "</pre>")


def render(md: str, colors: dict = None, codes: list = None,
           collapsed: bool = False, max_lines: int = 60,
           head_lines: int = 40) -> str:
    """md 转 HTML。codes 传入列表时，代码块会带可点的「复制」并回填源码。

    collapsed=True 且超长时只画前 head_lines 行，末尾给「展开全部」链接。
    """
    c = colors or LIGHT
    lines = md.split("\n")
    hidden = 0

    if collapsed and len(lines) > max_lines:
        # 兜一层：head_lines 比总行数还大时不能算出负数，
        # 否则会冒出「展开全部（还有 -50 行）」这种话。
        hidden = max(0, len(lines) - head_lines)
        lines = lines[:head_lines]
        if sum(1 for x in lines if x.lstrip().startswith("```")) % 2:
            lines = lines + ["```"]        # 别把代码块剖开

    out = []
    i = 0
    n = len(lines)

    def p(text: str, style: str = "") -> str:
        base = (f'font-family:{FONT};font-size:{BODY_PX}px;'
                f'color:{c["fg"]};margin:0 0 10px 0;line-height:170%;')
        return f'<p style="{base}{style}">{text}</p>'

    while i < n:
        raw = lines[i]
        line = raw.rstrip()

        # 代码块
        if line.lstrip().startswith("```"):
            lang = line.strip()[3:].strip()
            i += 1
            block = []
            while i < n and not lines[i].lstrip().startswith("```"):
                block.append(lines[i])
                i += 1
            i += 1
            out.append(_pre_html("\n".join(block), lang, c, codes))
            continue

        # 表格：下一行是 |---|---| 就认。表头前面若粘着正文，先拆出去
        if i + 1 < n and "|" in line and _SEP.match(lines[i + 1]):
            cut = line.find("|")
            prefix = line[:cut].strip()
            if prefix:
                out.append(p(_inline(prefix, c)))
            rows = [_split_row(line[cut:])]
            i += 2
            while i < n and lines[i].lstrip().startswith("|"):
                rows.append(_split_row(lines[i]))
                i += 1
            out.append(_table_html(rows, c))
            continue

        if not line.strip():
            i += 1
            continue

        # 分隔线
        if re.fullmatch(r"(-{3,}|\*{3,}|_{3,})", line.strip()):
            out.append(f'<hr style="border:none;border-top:1px solid {c["hr"]};'
                       'margin:14px 0;">')
            i += 1
            continue

        # 标题
        m = _HEAD.match(line)
        if m:
            lvl = len(m.group(1))
            size = {1: 21, 2: 18, 3: 16}.get(lvl, BODY_PX)
            out.append(
                f'<p style="font-family:{FONT};font-size:{size}px;font-weight:600;'
                f'color:{c["fg"]};margin:16px 0 8px 0;">{_inline(m.group(2), c)}</p>')
            i += 1
            continue

        # 引用
        if _QUOTE.match(line):
            quoted = []
            while i < n and _QUOTE.match(lines[i].rstrip()):
                quoted.append(_QUOTE.match(lines[i].rstrip()).group(1))
                i += 1
            out.append(
                f'<div style="border-left:3px solid {c["accent"]};'
                f'background:{c["ghost_bg"]};margin:10px 0;padding:8px 12px;'
                f'color:{c["ghost_fg"]};font-family:{FONT};font-size:{BODY_PX - 1}px;">'
                + _inline(" ".join(quoted), c) + "</div>")
            continue

        # 列表（连续行一起收，缩进暂时都当一级）
        if _UL.match(line) or _OL.match(line):
            ordered = bool(_OL.match(line))
            tag = "ol" if ordered else "ul"
            items = []
            while i < n:
                cur = lines[i].rstrip()
                m2 = (_OL if ordered else _UL).match(cur)
                if not m2:
                    break
                items.append(m2.group(2))
                i += 1
            lis = "".join(
                f'<li style="margin:4px 0;">{_inline(t, c)}</li>' for t in items)
            out.append(
                f'<{tag} style="margin:0 0 10px 24px;font-family:{FONT};'
                f'font-size:{BODY_PX}px;color:{c["fg"]};">{lis}</{tag}>')
            continue

        out.append(p(_inline(line, c)))
        i += 1

    if hidden:
        out.append(
            f'<p style="margin:2px 0 10px 0;font-family:{FONT};'
            f'font-size:{BODY_PX}px;"><a href="expand:1" '
            f'style="color:{c["accent"]};text-decoration:none;">'
            f"⋯ 展开全部（还有 {hidden} 行）</a></p>")

    return (f'<div style="font-family:{FONT};font-size:{BODY_PX}px;'
            f'color:{c["fg"]};">' + "".join(out) + "</div>")
