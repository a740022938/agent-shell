"""按内容找：grep。

find_files 是按**名字**找，这个是按文件里**写了什么**找。
改代码找调用点、在大目录里找「哪份文件提过这件事」，用它比一个个 read_file 快得多，
而且省上下文——只带回来命中的那几行，不是整份文件。

默认守几条规矩：
- 只搜文本类文件（按后缀白名单），二进制直接跳
- 跳过 .git / node_modules / venv 这些噪音目录（和 find_files 用同一张名单）
- 单文件超过 2MB 不读，扫到 5000 个文件就收手，别把整盘拖进来
"""
import os
import re
from pathlib import Path

from ..registry import resolve, tool
from .fs import NOISE_DIRS

# 默认只搜这些后缀：源码、文档、配置、日志。要别的就自己传 glob
TEXT_EXT = {
    ".py", ".pyw", ".md", ".txt", ".rst", ".json", ".jsonl", ".yaml", ".yml",
    ".toml", ".ini", ".cfg", ".conf", ".log", ".html", ".htm", ".css", ".scss",
    ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".vue", ".svelte", ".sql",
    ".xml", ".csv", ".tsv", ".bat", ".cmd", ".ps1", ".sh", ".c", ".h", ".cpp",
    ".hpp", ".cs", ".java", ".go", ".rs", ".rb", ".php", ".lua", ".gradle",
}

MAX_FILE = 2 * 1024 * 1024      # 单文件上限 2MB
MAX_SCAN = 5000                 # 最多扫这么多文件就停
MAX_OUT_CHARS = 12000           # 输出总字符上限，防止把上下文撑爆
LINE_CAP = 200                  # 单行最多显示这么多字符

# 工具参数里有个 max，会把内置的 max 遮住，函数里统一用这两个别名
_max, _min = max, min


def _read(path: Path) -> str:
    """读文本。编码先按 utf-8 试，坏了再按 gbk，都坏就用替换符顶上。"""
    data = path.read_bytes()
    if b"\x00" in data[:8192]:                 # 二进制（含 UTF-16，先不伺候）
        return ""
    for enc in ("utf-8", "gbk"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def _parse_globs(raw: str) -> list:
    """把 "*.py, .md" 拆成 ["*.py", "*.md"]。写 .py 也认，补成 *.py。"""
    out = []
    for g in (raw or "").replace(",", " ").split():
        g = g.strip().lower()
        if not g:
            continue
        if g.startswith("."):
            g = "*" + g
        out.append(g)
    return out


def _wanted(name: str, globs: list) -> bool:
    if not globs:                              # 没指定就按后缀白名单
        return Path(name).suffix.lower() in TEXT_EXT
    low = name.lower()
    return any(Path(low).match(g) for g in globs)


def _collect(root: Path, globs: list, depth: int):
    """列出要搜的文件。root 是文件时就直接搜它。"""
    if root.is_file():
        return [root], 1
    base_depth = len(root.parts)
    files, scanned_dir = [], 0
    for cur, dirs, names in os.walk(root, followlinks=False):
        scanned_dir += 1
        curp = Path(cur)
        if len(curp.parts) - base_depth >= depth:
            dirs[:] = []
        dirs[:] = [d for d in dirs
                   if d.lower() not in NOISE_DIRS and not d.startswith(".")]
        for fn in names:
            if not _wanted(fn, globs):
                continue
            p = curp / fn
            try:
                if p.stat().st_size > MAX_FILE:
                    continue
            except OSError:
                continue
            files.append(p)
            if len(files) >= MAX_SCAN:
                return files, scanned_dir
    return files, scanned_dir


@tool(
    "grep",
    "按内容找：在一堆文件里搜某个词或正则出现在哪，回报「文件名:行号: 那一行」。"
    "find_files 是按名字找，这个是按里面写了什么找。"
    "改代码找调用点、在大目录里找哪份文件提过某件事时用它——"
    "比一个个 read_file 快得多，也省上下文，只带回来命中的几行。"
    "默认只搜源码/文档/配置/日志类文本文件，跳过 .git、node_modules、venv 等目录。",
    {
        "type": "object",
        "properties": {
            "pattern": {"type": "string",
                        "description": "要找的内容。默认按字面匹配；regex=true 时当正则用"},
            "path": {"type": "string",
                     "description": "从哪个目录（或哪个文件）开始搜，默认工作目录"},
            "glob": {"type": "string",
                     "description": "只搜这些文件，逗号分隔，如 *.py、*.py,*.md。"
                                    "不给就按常见文本后缀搜"},
            "regex": {"type": "boolean",
                      "description": "把 pattern 当正则（如 def \\w+_html）。默认 false，按字面"},
            "case": {"type": "boolean",
                     "description": "区分大小写。默认 false，找名字时更省事"},
            "context": {"type": "integer",
                        "description": "每条命中再带上前后各几行，默认 0。看用法时给 2~3"},
            "max": {"type": "integer", "description": "最多返回几条命中，默认 40，上限 200"},
            "per_file": {"type": "integer",
                         "description": "同一个文件最多回几条，默认 6。"
                                        "防止某个文件命中几十次把别的文件挤出去"},
            "depth": {"type": "integer", "description": "最多往下几层，默认 8"},
        },
        "required": ["pattern"],
    },
    group="fs",
    mode="read",
    par=True,
)
def grep(pattern: str, path: str = ".", glob: str = "", regex: bool = False,
         case: bool = False, context: int = 0, max: int = 40,
         per_file: int = 6, depth: int = 8) -> str:
    if not (pattern or "").strip():
        return "要找的内容是空的。给个词，比如 _pre_html 或 TODO。"

    root = resolve(path)
    if not root.exists():
        return f"路径不存在：{root}"

    globs = _parse_globs(glob)
    files, scanned_dir = _collect(root, globs, _max(1, int(depth or 8)))
    if not files:
        return (f"在 {root} 下没找到可搜的文本文件"
                f"（{scanned_dir} 个目录）。可以用 glob 指定类型，比如 *.py。")

    want_case = bool(case)
    flags = 0 if want_case else re.IGNORECASE
    if regex:
        try:
            rx = re.compile(pattern, flags)
        except re.error as e:
            return f"正则写错了：{e}。要么改对，要么关掉 regex 按字面找。"

        def match(s: str) -> bool:
            return rx.search(s) is not None
    elif want_case:
        def match(s: str) -> bool:
            return pattern in s
    else:
        needle = pattern.lower()

        def match(s: str) -> bool:
            return needle in s.lower()

    cap = _max(1, _min(200, int(max or 40)))
    per = _max(1, _min(cap, int(per_file or 6)))
    ctx = _max(0, _min(10, int(context or 0)))
    hits, hit_files, out = 0, set(), []
    budget = MAX_OUT_CHARS

    for f in files:
        if hits >= cap or budget <= 0:
            break
        text = _read(f)
        if not text:
            continue
        lines = text.splitlines()
        rel = str(f.relative_to(root)) if root.is_dir() else f.name
        picked = sorted({i for i, ln in enumerate(lines) if match(ln)})
        if not picked:
            continue
        hit_files.add(rel)
        for i in picked[:per]:
            if hits >= cap or budget <= 0:
                break
            hits += 1
            if ctx:
                lo, hi = _max(0, i - ctx), _min(len(lines), i + ctx + 1)
                block = [f"{rel}:{i + 1}:"]
                for j in range(lo, hi):
                    mark = ">" if j == i else " "
                    body = lines[j][:LINE_CAP]
                    block.append(f"  {mark} {j + 1:>5} | {body}")
                piece = "\n".join(block) + "\n"
            else:
                piece = f"{rel}:{i + 1}: {lines[i].strip()[:LINE_CAP]}\n"
            out.append(piece)
            budget -= len(piece)
        if len(picked) > per and budget > 0:
            # 一个文件被截了就说一声，免得以为这文件只有这么几处
            tail = f"  … {rel} 里还有 {len(picked) - per} 处没列\n"
            out.append(tail)
            budget -= len(tail)

    if not hits:
        kind = "正则" if regex else "文字"
        return (f"扫了 {len(files)} 个文件（{scanned_dir} 个目录），没有一处匹配这个{kind}"
                f"：{pattern}。可以试试：关掉大小写区分、换更短的关键词，"
                f"或用 glob 扩大文件类型。")

    head = f"共 {hits} 处命中，涉及 {len(hit_files)} 个文件（扫了 {len(files)} 个文件）"
    if hits >= cap:
        head += f"，已达上限 {cap} 条，可能还有更多"
    if budget <= 0:
        head += "，输出过长已截断"
    return head + "\n\n" + "".join(out).rstrip()
