"""文件系统工具：全部经过 registry.resolve 沙箱，越界即拒绝。

覆盖写之前会把原文备份到 data/backups/<时间戳>/<相对路径>，
备份目录在工作目录外，模型改不到它，写错了能用 restore_file 捞回来。
"""
import fnmatch
import os
import shutil
import time
from pathlib import Path

from ...readers import dispatch as read_any
from ...readers import size_text
from .. import registry
from ..registry import resolve, tool
from ... import config

BACKUP_ROOT = config.ROOT / "data" / "backups"
MAX_BACKUPS = 100                      # 保留最近多少个备份批次
MAX_BACKUP_SIZE = 50 * 1024 * 1024     # 超过 50MB 不备份，免得卡住


def _prune(keep: int = MAX_BACKUPS) -> None:
    try:
        dirs = sorted(p for p in BACKUP_ROOT.iterdir() if p.is_dir())
    except OSError:
        return
    for d in dirs[:-keep]:
        shutil.rmtree(d, ignore_errors=True)


def _backup(path: Path) -> str | None:
    """把原文件存一份，返回备份路径；没有原文或太大则返回 None。"""
    if not path.is_file():
        return None
    try:
        if path.stat().st_size > MAX_BACKUP_SIZE:
            return None
    except OSError:
        return None

    try:
        rel = path.relative_to(registry.WORK_DIR)   # 保留目录层级，防同名覆盖
    except ValueError:
        rel = Path(path.name)

    stamp = time.strftime("%Y%m%d-%H%M%S")
    dest_dir = BACKUP_ROOT / stamp
    n = 1
    while dest_dir.exists():                        # 同一秒内多次写
        dest_dir = BACKUP_ROOT / f"{stamp}-{n}"
        n += 1

    dest = dest_dir / rel
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(path, dest)
    _prune()
    return str(dest)


@tool(
    "list_dir",
    "列出目录内容。相对路径以工作目录为基准。看一个目录里有什么时用它。",
    {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "目录路径，默认工作目录"},
            "limit": {"type": "integer", "description": "最多返回条目数，默认 100"},
        },
    },
    group="fs",
    par=True,
)
def list_dir(path: str = ".", limit: int = 100) -> str:
    d = resolve(path)
    if not d.is_dir():
        return f"不是目录：{d}"
    entries = sorted(d.iterdir(), key=lambda x: (x.is_file(), x.name.lower()))
    rows = []
    for i, e in enumerate(entries):
        if i >= limit:
            rows.append(f"... 已截断，目录共 {len(entries)} 项")
            break
        try:
            size = f"{e.stat().st_size}B" if e.is_file() else "<dir>"
        except OSError:
            size = "?"
        rows.append(f"{e.name}\t{size}")
    return "\n".join(rows) or "(空目录)"


# 找文件时默认不进这些目录：不是用户的资料，进去只会把结果淹没
NOISE_DIRS = {".git", ".svn", ".hg", "__pycache__", "node_modules", ".venv", "venv",
              ".idea", ".vs", ".vscode", "dist", "build", ".pytest_cache",
              ".mypy_cache", ".next", ".nuxt", "target", "bin", "obj"}


@tool(
    "find_files",
    "按名字找文件：给个目录和名字模式（支持 * 和 ?），在它下面递归找。"
    "可以按后缀过滤。想找「那份合同」「所有 pdf」「桌面上的某个东西」时用它，"
    "比一层层 list_dir 快得多。结果按修改时间从新到旧排。",
    {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "从哪个目录开始找，默认工作目录"},
            "pattern": {"type": "string",
                        "description": "文件名模式，支持 * ?，如 *.pdf、合同*、*报告*。默认 *"},
            "ext": {"type": "string",
                    "description": "只留这些后缀，逗号分隔，如 pdf,docx（不用带点）。可选"},
            "max": {"type": "integer", "description": "最多返回几条，默认 40"},
            "depth": {"type": "integer", "description": "最多往下几层，默认 8"},
        },
    },
    group="fs",
    par=True,
)
def find_files(path: str = ".", pattern: str = "*", ext: str = "",
               max: int = 40, depth: int = 8) -> str:
    root = resolve(path)
    if not root.is_dir():
        return f"不是目录：{root}"
    exts = {x.strip().lower().lstrip(".")
            for x in (ext or "").replace(",", " ").split() if x.strip()}
    pat = (pattern or "*").lower()
    base_depth = len(root.parts)
    ceiling = int(max)
    ceiling = 1 if ceiling < 1 else (200 if ceiling > 200 else ceiling)

    hits: list[tuple[float, Path, int]] = []
    scanned = 0
    for cur, dirs, files in os.walk(root, followlinks=False):
        scanned += 1
        curp = Path(cur)
        if len(curp.parts) - base_depth >= depth:
            dirs[:] = []                     # 到底了，不再往下
        dirs[:] = [d for d in dirs
                   if d.lower() not in NOISE_DIRS and not d.startswith(".")]
        for fn in files:
            low = fn.lower()
            if exts and low.rsplit(".", 1)[-1] not in exts:
                continue
            if not _match(low, pat):
                continue
            p = curp / fn
            try:
                st = p.stat()
            except OSError:
                continue
            hits.append((st.st_mtime, p, st.st_size))
        if len(hits) >= ceiling * 6:         # 收够富余量就停，别把整个盘读完
            break

    if not hits:
        return (f"在 {root} 下（{scanned} 个目录、最多 {depth} 层）没找到匹配 "
                f"{pattern or '*'}{(' 且后缀是 ' + ext) if ext else ''} 的文件。"
                "可以放宽模式、换上级目录，或确认文件在不在「可访问目录」里。")

    hits.sort(key=lambda x: -x[0])           # 最近改的排前面
    rows = [f"共找到 {len(hits)} 个"
            + ("" if len(hits) <= ceiling else f"，列前 {ceiling} 个")]
    for mt, p, size in hits[:ceiling]:
        when = time.strftime("%Y-%m-%d %H:%M", time.localtime(mt))
        rows.append(f"{when}\t{size_text(size)}\t{p}")
    return "\n".join(rows)


def _match(name: str, pattern: str) -> bool:
    """fnmatch 在 Windows 上大小写不敏感，但我们要的是「用户想法」：
    给了 * 就按通配，没给 * 就当子串包含（用户说「找合同」，不该要求他写 *合同*）。"""
    if "*" in pattern or "?" in pattern:
        return fnmatch.fnmatch(name, pattern)
    return pattern in name


@tool(
    "read_file",
    "读取文件内容。文本直读；PDF / Word / Excel 会自动抽文字，"
    "扫描版 PDF 和图片会自动认字（本机 OCR，离线、免费）；"
    "图片还会让你直接看到画面；压缩包列内容；快捷方式(.lnk)解出它指向哪。"
    "文件很长时用 offset 分段续读；PDF 还可以用 pages 只读某几页。",
    {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "文件路径"},
            "max_chars": {"type": "integer", "description": "最多读取字符数，默认 8000"},
            "offset": {"type": "integer", "description": "起始字符偏移，默认 0"},
            "pages": {
                "type": "string",
                "description": "只对 PDF 有效：只读这些页，如 \"1-5\"、\"3\"、\"1-5,8,20-\"。"
                               "整本扫描件一次只认前 20 页，要后面的页就用它接着读。",
            },
        },
        "required": ["path"],
    },
    group="fs",
    par=True,
)
def read_file(path: str, max_chars: int = 8000, offset: int = 0, pages: str = "") -> str:
    f = resolve(path)
    if not f.is_file():
        return f"文件不存在：{f}"
    # 非纯文本先交给 readers 处理；它认不出（或本来就是文本）才走直读
    handled = read_any(f, max_chars, offset, pages)
    if handled is not None:
        return handled
    text = f.read_text(encoding="utf-8", errors="replace")
    chunk = text[offset: offset + max_chars]
    if offset + max_chars < len(text):
        chunk += f"\n...（还剩 {len(text) - offset - max_chars} 字符，用 offset={offset + max_chars} 续读）"
    return chunk


@tool(
    "write_file",
    "写入文本文件，覆盖原有内容。父目录不存在会自动创建。"
    "覆盖前会自动备份原文，写错了可以用 restore_file 回退。只在确实要落盘时用。",
    {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "文件路径"},
            "content": {"type": "string", "description": "要写入的完整内容"},
        },
        "required": ["path", "content"],
    },
    group="fs",
    mode="write",
)
def write_file(path: str, content: str) -> str:
    f = resolve(path)
    f.parent.mkdir(parents=True, exist_ok=True)

    existed = f.is_file()
    bak = _backup(f)
    f.write_text(content, encoding="utf-8")

    size = len(content)
    if not existed:
        return f"已新建 {f}（{size} 字符）"
    if bak:
        stamp = Path(bak).relative_to(BACKUP_ROOT).parts[0]
        return f"已覆盖 {f}（{size} 字符），原文已备份（批次 {stamp}）"
    return f"已覆盖 {f}（{size} 字符），原文件超过 50MB 未备份"


def _where(text: str, frag: str, limit: int = 5) -> str:
    """这段原文都落在哪些行（按出现顺序，最多报 limit 处）。"""
    rows, start = [], 0
    while len(rows) < limit:
        i = text.find(frag, start)
        if i < 0:
            break
        rows.append(text.count("\n", 0, i) + 1)
        start = i + len(frag)
    more = "…" if len(rows) == limit else ""
    return "第 " + "、".join(str(x) for x in rows) + more + " 行"


def _near(text: str, frag: str, limit: int = 3) -> str:
    """找不到原文时给几条相近的行——十次里八次是差在空格、缩进或换行上。"""
    probe = next((ln.strip() for ln in (frag or "").splitlines() if ln.strip()), "")[:24]
    if not probe:
        return "（先用 read_file 看一眼原文再改）"
    tight = "".join(probe.split())          # 空格差一个也算相近：模型最常错在这里
    hits = []
    for i, ln in enumerate(text.splitlines(), 1):
        s = ln.strip()
        if not s:
            continue
        if (probe and (probe in s or s in probe)) or (tight and tight in "".join(s.split())):
            hits.append(f"第 {i} 行「{s[:60]}」")
            if len(hits) >= limit:
                break
    if not hits:
        return "（相近的行也没有：用 read_file 看原文，或 grep 定位）"
    return "相近的有：" + "、".join(hits) + "；逐字比时注意空格、缩进和换行。"


@tool(
    "edit_file",
    "按片段改文件：给「原文片段」和「换成什么」，只动这一处，别处一个字节都不碰"
    "（换行是 CRLF 还是 LF 也原样保留）。改代码、改长文用它——"
    "write_file 是整篇覆盖，改一行要重写几千字，既贵又容易改坏别处。"
    "old 必须和文件里的原文**逐字一致**（空格、缩进、换行都算）；"
    "同一段在文件里出现多次时必须 replace_all=true，或者把 old 写长一点带上上下文。"
    "改完会自动备份原文，能用 restore_file 退回。",
    {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "文件路径"},
            "old": {"type": "string", "description": "要被替换掉的原文（逐字一致，可跨行）"},
            "new": {"type": "string", "description": "换成什么；给空串就是删掉这一段"},
            "replace_all": {"type": "boolean",
                            "description": "同一段出现多次时全改；默认 false（多处就拒绝并报位置）"},
            "expect": {"type": "integer",
                       "description": "预期命中几处；给了就对不上不动手（防改错地方）"},
        },
        "required": ["path", "old", "new"],
    },
    group="fs",
    mode="write",
)
def edit_file(path: str, old: str, new: str, replace_all: bool = False,
              expect: int = 0) -> str:
    """片段替换。为什么不用 read_text / write_text：

    那两个走的是文本模式，读的时候把 CRLF 折成 LF、写的时候又按 os.linesep 造回去，
    一篇「以 CRLF 为主、夹几行 LF」的文档改一行会被整篇改写换行——git 里就是几千行
    假差异（第一百零五刀给封板记录插一条时真踩过）。所以这里全程读字节、写字节。
    """
    f = resolve(path)
    if not f.is_file():
        return f"文件不存在：{f}（要新建整篇请用 write_file）"
    if old == "":
        return "old 不能是空串：要改哪一段原文得写出来（整篇重写请用 write_file）"
    if old == new:
        return "old 和 new 一模一样，改了等于没改，没动文件"

    try:
        raw = f.read_bytes()
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return (f"{f} 不是 UTF-8 文本（二进制或别的编码），edit_file 改不了；"
                "这类文件用 run_python 处理")
    except OSError as e:
        return f"读不动 {f}：{e}"

    # 换行风格适配：模型给的 old 里是 JSON 的 `\n`，盘上那份可能是 CRLF。
    # 严格匹配失败时按文件自己的风格再试一次——十次有九次错在这里，
    # 不代它适配，它就会一直「没找到」，或者干脆改用整篇覆盖（那才是真危险）。
    n = text.count(old)
    used, adapted = old, False
    if n == 0 and ("\n" in old or "\r\n" in old):
        for cand in (old.replace("\r\n", "\n"), old.replace("\n", "\r\n")):
            if cand == old:
                continue
            hit = text.count(cand)
            if hit:
                used, n, adapted = cand, hit, True
                new = (new.replace("\r\n", "\n").replace("\n", "\r\n")
                       if "\r\n" in cand else new.replace("\r\n", "\n"))
                break

    if expect and n != expect:
        return (f"原文在 {f} 里命中 {n} 处，和你说的 {expect} 处对不上——没动文件。"
                "先用 read_file 或 grep 确认原文。")
    if n == 0:
        return f"在 {f} 里没找到这段原文，没动文件。{_near(text, old)}"
    if n > 1 and not replace_all:
        return (f"这段在 {f} 里出现了 {n} 次（{_where(text, used)}），"
                "不知道改哪一处，没动文件。把 old 写长一点带上上下文，"
                "或者 replace_all=true 全改。")

    out = text.replace(used, new)
    bak = _backup(f)
    try:
        f.write_bytes(out.encode("utf-8"))
    except OSError as e:
        return f"写不进去 {f}：{e}（文件可能被别的程序占着）"

    line = text.count("\n", 0, text.find(used)) + 1
    msg = (f"已改 {f}：{n} 处（首处在第 {line} 行），"
           f"{len(text)} → {len(out)} 字（{len(out) - len(text):+d}）")
    if adapted:
        msg += "（原文是另一种换行，已按文件自己的风格写回）"
    if bak:
        stamp = Path(bak).relative_to(BACKUP_ROOT).parts[0]
        msg += f"，原文已备份（批次 {stamp}）"
    return msg


@tool(
    "restore_file",
    "把工作目录里的文件恢复成某次备份时的原文。不给批次号就取最近一次。"
    "覆盖写错了、内容被改坏了要回退时用它，不要在没确认前乱用。",
    {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "要恢复的文件路径"},
            "stamp": {"type": "string", "description": "备份批次号，如 20261219-211530；默认最近一次"},
        },
        "required": ["path"],
    },
    group="fs",
    mode="write",
)
def restore_file(path: str, stamp: str = "") -> str:
    f = resolve(path)
    if not BACKUP_ROOT.exists():
        return "目前没有任何备份可恢复"

    try:
        rel = f.relative_to(registry.WORK_DIR)
    except ValueError:
        rel = Path(f.name)

    dirs = sorted((p for p in BACKUP_ROOT.iterdir() if p.is_dir()), reverse=True)
    for d in dirs:
        if stamp and d.name != stamp:
            continue
        cand = d / rel
        if cand.is_file():
            f.parent.mkdir(parents=True, exist_ok=True)
            _backup(f)                      # 恢复本身也可逆
            shutil.copy2(cand, f)
            return (f"已恢复 {f} ← 批次 {d.name}"
                    f"（{cand.stat().st_size}B）")

    where = f"批次 {stamp} 里" if stamp else "任何批次里"
    return f"{where}都没找到 {rel} 的备份，无法恢复"
