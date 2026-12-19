"""解析 Windows 快捷方式：`.lnk` 和 `.url`。

`.lnk` 是二进制外壳，直接按文本读只能得到乱码；但它的结构是公开的
（MS-SHLLINK），头部 76 字节是固定的，后面按标志位依次是「目标 ID 列表 →
LinkInfo（本地路径就藏在这儿）→ 一堆带长度前缀的字符串（名字、相对路径、
工作目录、参数、图标）」。

这里只解我们真用得上的那几样，解不出来就说清哪儿解不出来——
给模型乱码比给报错糟得多，它会当成文件内容去理解。
"""
from pathlib import Path

import os
SHELL_MAGIC = b"L\x00\x00\x00"
HEADER_SIZE = 0x4C

# LinkFlags 的位
F_IDLIST = 0x01
F_LINKINFO = 0x02
F_NAME = 0x04
F_RELPATH = 0x08
F_WORKDIR = 0x10
F_ARGS = 0x20
F_ICON = 0x40
F_UNICODE = 0x80


def _cstr(block: bytes, off: int) -> str:
    end = block.find(b"\x00", off)
    if end < 0:
        end = len(block)
    return block[off:end].decode("mbcs", "replace")


def _cstr16(block: bytes, off: int) -> str:
    end = off
    while end + 1 < len(block) and block[end:end + 2] != b"\x00\x00":
        end += 2
    return block[off:end].decode("utf-16-le", "replace")


def parse_lnk(path: str | Path) -> dict:
    """返回 {target, arguments, workdir, icon, relpath, desc}，缺的就是没有。"""
    data = Path(path).read_bytes()
    if len(data) < HEADER_SIZE or data[:4] != SHELL_MAGIC:
        raise ValueError("不是标准 .lnk（文件头对不上）")

    flags = int.from_bytes(data[0x14:0x18], "little")
    wide = bool(flags & F_UNICODE)
    pos = HEADER_SIZE
    out: dict = {}

    if flags & F_IDLIST:                       # 目标 ID 列表，跳过（里面没有我们要的）
        if pos + 2 > len(data):
            raise ValueError("文件被截断了")
        size = int.from_bytes(data[pos:pos + 2], "little")
        pos += 2 + size

    if flags & F_LINKINFO and pos + 0x1C <= len(data):
        li_size = int.from_bytes(data[pos:pos + 4], "little")
        block = data[pos:pos + li_size]
        if len(block) >= 0x1C:
            li_flags = int.from_bytes(block[8:12], "little")
            lbp = int.from_bytes(block[16:20], "little")
            if li_flags & 0x01 and 0 < lbp < len(block):
                out["target"] = _cstr(block, lbp)
            if li_flags & 0x01 and len(block) >= 0x24:   # 有 Unicode 版就用它，更准
                lbpu = int.from_bytes(block[0x1C:0x20], "little")
                if 0 < lbpu < len(block):
                    uni = _cstr16(block, lbpu)
                    # 有的快捷方式这个偏移其实指向别处，解出来是单个怪字；
                    # 只认「看起来像路径」的结果，否则宁可用 ANSI 那份
                    if uni and (":" in uni or "\\" in uni or "/" in uni):
                        out["target"] = uni
        pos += li_size

    def take_str() -> str:
        nonlocal pos
        if pos + 2 > len(data):
            return ""
        n = int.from_bytes(data[pos:pos + 2], "little")
        pos += 2
        if wide:
            raw = data[pos:pos + n * 2]
            pos += n * 2
            return raw.decode("utf-16-le", "replace")
        raw = data[pos:pos + n]
        pos += n
        return raw.decode("mbcs", "replace")

    for flag, key in ((F_NAME, "desc"), (F_RELPATH, "relpath"),
                      (F_WORKDIR, "workdir"), (F_ARGS, "arguments"),
                      (F_ICON, "icon")):
        if flags & flag:
            try:
                val = take_str()
            except Exception:                   # noqa: BLE001
                break
            if val:
                out[key] = val

    return out


def parse_url(path: str | Path) -> dict:
    """`.url` 是 INI 文本，URL= 就是目标。"""
    out: dict = {}
    for line in Path(path).read_text(encoding="mbcs", errors="replace").splitlines():
        if "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = k.strip().lower()
        if k == "url":
            out["target"] = v.strip()
        elif k == "iconfile":
            out["icon"] = v.strip()
    return out


def describe(path: str | Path) -> str:
    """给人（和模型）看的一句话总结。"""
    p = Path(path)
    ext = p.suffix.lower()
    try:
        if ext == ".url":
            info = parse_url(p)
        else:
            info = parse_lnk(p)
    except Exception as e:                      # noqa: BLE001
        return f"解析 {p.name} 失败：{type(e).__name__}: {e}"

    target = info.get("target") or ""
    rows = [f"快捷方式：{p.name}"]
    if target:
        exists = Path(target).exists()
        rows.append(f"指向：{target}" + ("" if exists else "（这个路径现在不存在）"))
    else:
        rows.append("指向：没解出来（这类快捷方式只有目标 ID 列表，没有可读路径；"
                    "常见于系统自带应用和 UWP）")
        icon = os.path.expandvars(info.get("icon") or "")
        if icon.lower().endswith(".exe") and Path(icon).exists():
            rows.append(f"从图标路径推断，指向大概是：{icon}")
    for key, label in (("arguments", "参数"), ("workdir", "工作目录"),
                       ("desc", "描述"), ("relpath", "相对路径"), ("icon", "图标")):
        if info.get(key):
            rows.append(f"{label}：{info[key]}")
    return "\n".join(rows)
