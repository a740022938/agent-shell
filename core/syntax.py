"""代码块语法高亮（纯标准库，不引 pygments）。

内核一直坚持只带标准库，所以这里用一组正则硬啃：注释、字符串、数字、
关键字、内置名、函数调用各上一个色。不是完整的词法器，但对着聊天里
出现的代码片段够用了——认不出的语言就走通用规则，只染注释/字符串/数字。

在原文上分词、逐段 escape，所以不会把引号和尖括号搞坏。
"""
import html
import re

# 每种语言：按顺序尝试，先匹配上的赢。注释和字符串排前面，
# 否则字符串里的 "if" 会被当成关键字染色。
PY = [
    ("com", r"#[^\n]*"),
    ("str", r"""[rRbBuUfF]{0,2}(?:"{3}[\s\S]*?"{3}|'{3}[\s\S]*?'{3}"""
            r"""|"(?:\\[\s\S]|[^"\\\n])*"|'(?:\\[\s\S]|[^'\\\n])*')"""),
    ("num", r"\b\d[\d_]*(?:\.\d+)?(?:[eE][+-]?\d+)?\b"),
    ("kw", r"\b(?:def|class|return|if|elif|else|for|while|in|not|and|or|is"
           r"|None|True|False|import|from|as|try|except|finally|with|lambda"
           r"|yield|raise|pass|break|continue|global|nonlocal|assert|del"
           r"|async|await|match|case)\b"),
    ("builtin", r"\b(?:self|cls|print|len|range|str|int|float|bool|list|dict"
                r"|set|tuple|open|sum|min|max|abs|enumerate|zip|sorted"
                r"|reversed|isinstance|issubclass|super|type|repr|any|all"
                r"|map|filter|round|input|iter|next|getattr|setattr|hasattr"
                r"|Exception|ValueError|TypeError|KeyError|RuntimeError"
                r"|Path|json|os|sys|re|time|datetime)\b"),
    ("fn", r"\b[A-Za-z_]\w*(?=\s*\()"),
]

JS = [
    ("com", r"//[^\n]*|/\*[\s\S]*?\*/"),
    ("str", r"`(?:\\.|[^`\\])*`|\"(?:\\.|[^\"\\\n])*\"|'(?:\\.|[^'\\\n])*'"),
    ("num", r"\b\d[\d_]*(?:\.\d+)?\b"),
    ("kw", r"\b(?:const|let|var|function|return|if|else|for|while|do|switch"
           r"|case|break|continue|new|class|extends|super|this|import|export"
           r"|from|default|async|await|try|catch|finally|throw|typeof"
           r"|instanceof|in|of|null|undefined|true|false|void|delete)\b"),
    ("builtin", r"\b(?:console|JSON|Math|Object|Array|String|Number|Promise"
                r"|document|window|process)\b"),
    ("fn", r"\b[A-Za-z_$]\w*(?=\s*\()"),
]

JSON_RULES = [
    ("key", r"\"(?:\\.|[^\"\\])*\"(?=\s*:)"),
    ("str", r"\"(?:\\.|[^\"\\])*\""),
    ("num", r"-?\b\d+(?:\.\d+)?(?:[eE][+-]?\d+)?\b"),
    ("kw", r"\b(?:true|false|null)\b"),
]

SH = [
    ("com", r"(?:^|[\s;])#[^\n]*"),
    ("str", r"\"(?:\\.|[^\"\\])*\"|'[^'\n]*'|`[^`]*`"),
    ("kw", r"\b(?:if|then|else|elif|fi|for|in|do|done|while|case|esac"
           r"|function|return|export|local|echo|cd|ls|cat|rm|mkdir|cp|mv"
           r"|powershell|pwsh|param|foreach|switch|try|catch|finally)\b"),
    ("num", r"\b\d+\b"),
]

GENERIC = [
    ("com", r"#[^\n]*|//[^\n]*"),
    ("str", r"\"(?:\\.|[^\"\\\n])*\"|'[^'\n]*'"),
    ("num", r"\b\d+(?:\.\d+)?\b"),
    ("kw", r"\b(?:def|function|class|return|if|else|for|while|import|from"
           r"|const|let|var|true|false|null|None|True|False)\b"),
]

_ALIAS = {
    "python": PY, "py": PY, "py3": PY, "python3": PY,
    "js": JS, "javascript": JS, "mjs": JS, "node": JS,
    "ts": JS, "typescript": JS, "jsx": JS, "tsx": JS,
    "json": JSON_RULES, "jsonc": JSON_RULES,
    "sh": SH, "bash": SH, "shell": SH, "zsh": SH, "console": SH,
    "ps1": SH, "powershell": SH, "bat": SH, "cmd": SH, "batcmd": SH,
}

_COLOR_KEY = {"com": "hl_com", "str": "hl_str", "num": "hl_num",
              "kw": "hl_kw", "builtin": "hl_builtin", "fn": "hl_fn",
              "key": "hl_fn"}

_cache = {}


def rules(lang: str) -> list:
    return _ALIAS.get((lang or "").strip().lower(), GENERIC)


def _compiled(lang: str):
    key = (lang or "").strip().lower()
    if key not in _cache:
        group = rules(key)
        parts = [f"(?P<{kind}{i}>{rx})" for i, (kind, rx) in enumerate(group)]
        _cache[key] = re.compile("|".join(parts), re.MULTILINE)
    return _cache[key]


def _kind(name: str) -> str:
    return re.sub(r"\d+$", "", name or "")


def highlight(code: str, lang: str, colors: dict) -> str:
    """把源码变成带颜色的 HTML（每段都 escape 过，可以安全塞进 <pre>）。"""
    if not code:
        return ""
    try:
        pattern = _compiled(lang)
    except re.error:
        return html.escape(code)

    out = []
    pos = 0
    for m in pattern.finditer(code):
        if m.start() > pos:
            out.append(html.escape(code[pos:m.start()]))
        kind = _kind(m.lastgroup)
        color = colors.get(_COLOR_KEY.get(kind, "")) or colors.get("pre_fg")
        style = f"color:{color};"
        if kind == "com":
            style += "font-style:italic;"
        out.append(f'<span style="{style}">{html.escape(m.group())}</span>')
        pos = m.end()
    out.append(html.escape(code[pos:]))
    return "".join(out)
