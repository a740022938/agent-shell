"""把 write_file / restore_file 的一句话回执拆成字段，给界面画文件卡。

回执是我们自己写的（`tools/builtin/fs.py`），格式固定：

    已新建 <路径>（133 字符）
    已覆盖 <路径>（1757 字符），原文已备份（批次 20261220-012443）
    已恢复 <路径> ← 批次 20261220-012443（3298B）

认不出就回 None，调用方照旧显示纯文本——格式改了顶多退回旧观感。
"""
import re
from pathlib import Path

_NEW = re.compile(r"^已新建\s+(.+?)（(\d+)\s*字符）\s*$")
_OVR = re.compile(r"^已覆盖\s+(.+?)（(\d+)\s*字符），(.+)$")
_RES = re.compile(r"^已恢复\s+(.+?)\s+←\s+批次\s+(\S+?)（(\d+)B）")
_BAK = re.compile(r"批次\s+([\w-]+)")


def parse(text: str):
    """→ {'path','name','dir','size','unit','action','backup'}；不是回执就回 None。"""
    s = (text or "").strip()
    if not s:
        return None

    m = _NEW.match(s)
    if m:
        return _mk(m.group(1), m.group(2), "字符", "新建", "")

    m = _OVR.match(s)
    if m:
        note = m.group(3)
        bm = _BAK.search(note)
        backup = bm.group(1) if bm else ("未备份" if "未备份" in note else "")
        return _mk(m.group(1), m.group(2), "字符", "覆盖", backup)

    m = _RES.match(s)
    if m:
        return _mk(m.group(1), m.group(3), "B", "恢复", m.group(2))

    return None


def _mk(path: str, size: str, unit: str, action: str, backup: str) -> dict:
    p = Path(path.strip())
    return {
        "path": str(p),
        "name": p.name,
        "dir": str(p.parent),
        "size": int(size),
        "unit": unit,
        "action": action,
        "backup": backup,
    }
