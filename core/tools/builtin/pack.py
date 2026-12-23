"""压缩包：打包（zip_pack）和解开（zip_extract）。

`read_file` 早就能「列压缩包里的内容」，缺的一直是两头：打一个包发出去、把收到的包解开。
两头都不难，但都得防两件事：

1. **不许越界写**：解包是唯一一种「内容由别人决定、落点由我决定」的动作，
   包里塞一条 `..\\..\\Windows\\System32\\x.dll`，随手一解就成了别人的写入原语（zip-slip）。
   所以每个条目都先按 `/` 拆开查：绝对路径、`..`、盘符、空字节，一律跳过不写。
2. **不许把别人的目录当自己的**：目标目录照样走 `resolve` 沙箱，出去就拒。

编码上也留了一手：Windows 资源管理器压出来的包，中文名是 GBK 字节且不带 UTF-8 标志位，
zipfile 会按 cp437 解成乱码。所以带标志的照常，不带标志的回编一次 GBK 再试。
"""
import os
import shutil
import time
import zipfile
from pathlib import Path, PurePosixPath

from ...readers import size_text
from ..registry import resolve, tool
from . import fs as _fs

# 单个条目超过这个尺寸就不解（正常文档不会有，防的是恶意的"解出来撑爆盘"）
MAX_ENTRY = 4 * 1024 * 1024 * 1024


def _safe_name(name: str) -> bool:
    """这个条目名能不能安全落到目标目录里。"""
    n = (name or "").replace("\\", "/")
    if not n or n.endswith("/") or "\0" in n:
        return False
    parts = n.split("/")
    if n.startswith("/"):
        return False
    if any(p in ("..", "") for p in parts[:-1]):
        return False
    if ":" in parts[0]:                       # C:\... / C:/...
        return False
    return True


def _real_name(info: zipfile.ZipInfo) -> str:
    """Windows 资源管理器压的中文名是 GBK，且不带 UTF-8 标志位——回编一次。"""
    name = info.filename
    if info.flag_bits & 0x800:               # 有 UTF-8 标志，zipfile 解的就是对的
        return name
    try:
        return name.encode("cp437").decode("gbk")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return name


def _collect(raw_items: list) -> tuple:
    """把参数里列的路径摊成文件清单：[(源文件, 原样给的路径)]，外加"用户给的那几个根"。"""
    files, missing, tops = [], [], []
    for raw in raw_items:
        s = str(raw or "").strip()
        if not s:
            continue
        p = resolve(s)
        if p.is_dir():
            tops.append(p)
            got = [q for q in p.rglob("*") if q.is_file()]
            if not got:
                missing.append(f"{s}（空目录）")
            files += [(q, s) for q in got]
        elif p.is_file():
            tops.append(p)
            files.append((p, s))
        else:
            missing.append(s)
    return files, missing, tops


def _base_for(paths: list, root: str = "") -> Path | None:
    """包里的相对路径以哪儿为基准：给了 root 用 root，否则取这些路径的公共父目录。"""
    if root:
        return resolve(root)
    try:
        common = Path(os.path.commonpath([str(p) for p in paths]))
    except (ValueError, OSError):
        return None                            # 跨盘：退回各自文件名
    # 只给了「一个目录」时，包里要保留这个目录名，所以基准再上一层
    if common.is_dir() and common in paths:
        return common.parent
    return common if common.is_dir() else common.parent


@tool(
    "zip_pack",
    "把一批文件 / 文件夹打成一个 zip。items 给路径，可以一次给好几个；"
    "给目录就整个递归打进去（保留目录结构）。"
    "包里记的是相对路径——默认以这些路径的公共父目录为基准，也可以给 root 指定。"
    "同名包已存在时覆盖前会备份；被打包的文件一个字节都不会动。",
    {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "要生成的 zip 路径，如 备份.zip"},
            "items": {"type": "array", "items": {"type": "string"},
                      "description": "要打包的文件或目录，可多个"},
            "root": {"type": "string",
                     "description": "包内路径的基准目录；不给就用公共父目录"},
            "overwrite": {"type": "boolean",
                          "description": "目标 zip 已存在时是否覆盖，默认 true"},
        },
        "required": ["path", "items"],
    },
    group="fs",
    mode="write",
)
def zip_pack(path: str, items, root: str = "", overwrite: bool = True) -> str:
    if isinstance(items, str):
        items = [x.strip() for x in items.replace(";", "\n").splitlines() if x.strip()]
    if not isinstance(items, (list, tuple)) or not items:
        return "items 得给一个路径列表（至少一个文件或目录）"

    f = resolve(path)
    files, missing, tops = _collect(list(items))
    if not files:
        return ("没有可打包的文件：" + ("、".join(missing) if missing else "参数里没有有效路径")
                + "。先 find_files / list_dir 确认路径。")

    base = _base_for(tops, root)
    target_key = str(f.resolve()).lower()
    picked, failed = [], []
    for src, _raw in files:
        if str(src.resolve()).lower() == target_key:
            continue                           # 别把正在写的包打进去
        if base is not None:
            try:
                arc = src.relative_to(base).as_posix()
            except ValueError:
                arc = src.name
        else:
            arc = src.name
        picked.append((src, arc))

    f.parent.mkdir(parents=True, exist_ok=True)
    if f.exists() and not overwrite:
        return f"{f} 已经在了，没覆盖（要覆盖就把 overwrite 设成 true）"
    bak = _fs._backup(f)
    tmp = f.with_name(f.name + ".part")
    total = 0
    t0 = time.time()
    try:
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
            for src, arc in picked:
                try:
                    z.write(src, arc)
                    total += src.stat().st_size
                except (OSError, ValueError) as e:      # 被占用 / 读不了
                    failed.append(f"{arc}（{type(e).__name__}）")
        os.replace(tmp, f)
    except OSError as e:
        tmp.unlink(missing_ok=True)
        return f"打包失败：{type(e).__name__}: {e}"
    finally:
        tmp.unlink(missing_ok=True)

    if not picked:
        return "一个文件都没打进去（都指向了目标包自己？）"
    size = f.stat().st_size
    msg = (f"已打包 {len(picked) - len(failed)} 个文件 → {f}"
           f"（{size_text(total)} → {size_text(size)}，{time.time() - t0:.1f}s）")
    heads = "、".join(a for _, a in picked[:4])
    msg += f"\n包内前几条：{heads}" + ("…" if len(picked) > 4 else "")
    if missing:
        msg += f"\n没找到（未打包）：{'、'.join(missing[:5])}"
    if failed:
        msg += f"\n读不了（未打包）：{'、'.join(failed[:5])}"
    if bak:
        msg += f"\n原包已备份（批次 {Path(bak).relative_to(_fs.BACKUP_ROOT).parts[0]}）"
    return msg


def _dest_dir(z: Path, dest: str) -> Path:
    if dest.strip():
        return resolve(dest)
    d = z.with_suffix("")
    if d == z or not d.name:
        d = z.with_name(z.name + "-解压")
    return d


def _extract_zip(z: Path, d: Path, overwrite: bool, limit: int) -> str:
    wrote = skip = evil = big = fail = 0
    total = 0
    names, refused = [], []
    ceiling = max(1, int(limit))

    with zipfile.ZipFile(z) as zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            raw = _real_name(info)
            if not _safe_name(raw):
                evil += 1
                if len(refused) < 5:
                    refused.append(info.filename)
                continue
            if info.file_size > MAX_ENTRY:
                big += 1
                continue
            if wrote >= ceiling:
                skip += 1
                continue
            target = d / PurePosixPath(raw.replace("\\", "/"))
            try:
                target.resolve().relative_to(d.resolve())     # 双保险：算完还得在圈里
            except (ValueError, OSError):
                evil += 1
                if len(refused) < 5:
                    refused.append(raw)
                continue
            if target.exists() and not overwrite:
                skip += 1
                continue
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(info) as src, open(target, "wb") as dst:
                    shutil.copyfileobj(src, dst)
                wrote += 1
                total += info.file_size
                if len(names) < 5:
                    names.append(raw)
            except OSError:
                fail += 1

    if not wrote and not skip:
        return (f"包是空的，或条目全被挡了（越界 {evil} 个、超大 {big} 个）。"
                f"{('可疑条目：' + '、'.join(refused)) if refused else ''}").strip()

    msg = f"已解压到 {d}：{wrote} 个文件（{size_text(total)}）"
    if names:
        msg += f"\n解开的前几个：{'、'.join(names)}" + ("…" if wrote > 5 else "")
    if skip:
        msg += f"\n跳过 {skip} 个（同名已存在或超出 {ceiling} 个上限；overwrite=true 可覆盖）"
    if evil:
        msg += f"\n挡下 {evil} 个可疑条目（越界路径，没写盘）：{'、'.join(refused)}"
    if big:
        msg += f"\n跳过 {big} 个超大条目（单个超 {size_text(MAX_ENTRY)}）"
    if fail:
        msg += f"\n写入失败 {fail} 个（文件被占用或无权限）"
    return msg


def _extract_7z(z: Path, d: Path, overwrite: bool, limit: int) -> str:
    """解 7z：py7zr 是开源纯 Python 库（不碰闭源 7-Zip）；没装就回执，不擅自下载外部工具。

    统计口径跟 zip 那条对齐：逐条判断越界 / 超大 / 同名跳过 / 超上限，只把放行的
    条目按名单提取，越界条目根本不进提取名单，写不出去。
    """
    try:
        import py7zr
    except ImportError:
        return ("解不了 7z：本机缺开源库 py7zr。这是纯 Python 包（不碰闭源 7-Zip），"
                "可先确认是否安装：pip install py7zr；装好后再来解。")
    ceiling = max(1, int(limit))
    wrote = skip = evil = big = fail = 0
    total = 0
    names, refused = [], []
    try:
        with py7zr.SevenZipFile(str(z), "r") as zf:
            entries = [e for e in zf.list() if not e.is_directory]
            targets = []
            for e in entries:
                raw = e.filename
                if not _safe_name(raw):
                    evil += 1
                    if len(refused) < 5:
                        refused.append(raw)
                    continue
                size = getattr(e, "uncompressed", None) or 0
                if size and size > MAX_ENTRY:
                    big += 1
                    continue
                if wrote + len(targets) >= ceiling:
                    skip += 1
                    continue
                target = d / PurePosixPath(raw.replace("\\", "/"))
                try:
                    target.resolve().relative_to(d.resolve())
                except (ValueError, OSError):
                    evil += 1
                    if len(refused) < 5:
                        refused.append(raw)
                    continue
                if target.exists() and not overwrite:
                    skip += 1
                    continue
                targets.append(raw)
                if len(names) < 5:
                    names.append(raw)
            if targets:
                d.mkdir(parents=True, exist_ok=True)
                zf.extract(path=str(d), targets=targets)
                wrote = len(targets)
                total = sum((getattr(e, "uncompressed", None) or 0)
                             for e in entries if e.filename in targets)
    except Exception as e:                        # noqa: BLE001  包损坏 / 加密 / 库异常
        return f"打不开这个 7z：{type(e).__name__}: {e}（包损坏、加密，或不是 7z）"

    if not wrote and not skip:
        return (f"包是空的，或条目全被挡了（越界 {evil} 个、超大 {big} 个）。"
                f"{('可疑条目：' + '、'.join(refused)) if refused else ''}").strip()

    msg = f"已解压到 {d}：{wrote} 个文件（{size_text(total)}）"
    if names:
        msg += f"\n解开的前几个：{'、'.join(names)}" + ("…" if wrote > 5 else "")
    if skip:
        msg += f"\n跳过 {skip} 个（同名已存在或超出 {ceiling} 个上限；overwrite=true 可覆盖）"
    if evil:
        msg += f"\n挡下 {evil} 个可疑条目（越界路径，没写盘）：{'、'.join(refused)}"
    if big:
        msg += f"\n跳过 {big} 个超大条目（单个超 {size_text(MAX_ENTRY)}）"
    if fail:
        msg += f"\n写入失败 {fail} 个（文件被占用或无权限）"
    return msg


@tool(
    "zip_extract",
    "把压缩包解开到一个目录（不给 dest 就在旁边建同名文件夹）。认 zip / 7z；"
    "rar 没有开源纯 Python 后端，需另装 7-Zip / UnRAR。"
    "条目先查越界：绝对路径、`..`、带盘符、空字节一律跳过不写（zip-slip 防护）。"
    "同名默认跳过、不覆盖；`overwrite=true` 才覆盖。回执报解出几个、跳过几个、可疑条目。",
    {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "压缩包路径：.zip 或 .7z"},
            "dest": {"type": "string",
                     "description": "解到哪个目录；默认在包旁边建同名文件夹"},
            "overwrite": {"type": "boolean",
                          "description": "同名文件是否覆盖，默认 false（跳过）"},
            "limit": {"type": "integer",
                      "description": "最多解出多少个文件，默认 2000"},
        },
        "required": ["path"],
    },
    group="fs",
    mode="write",
)
def zip_extract(path: str, dest: str = "", overwrite: bool = False,
                limit: int = 2000) -> str:
    z = resolve(path)
    if not z.is_file():
        return f"压缩包不存在：{z}"
    d = _dest_dir(z, dest)
    if d.exists() and d.is_file():
        return f"目标位置 {d} 是个文件，不能当目录解"

    suffix = z.suffix.lower()
    if suffix == ".zip":
        if not zipfile.is_zipfile(z):
            return f"{z} 不是 zip（或文件坏了）。"
        return _extract_zip(z, d, overwrite, limit)
    if suffix == ".7z":
        return _extract_7z(z, d, overwrite, limit)
    if suffix == ".rar":
        return ("解不了 rar：rar 格式没有开源纯 Python 后端，本机也没装 7-Zip / UnRAR。"
                "这属于闭源免费工具，要不要下载安装请先确认；装好后再来解。")
    return f"{z.suffix} 不是支持的压缩格式（认 .zip / .7z）。"
