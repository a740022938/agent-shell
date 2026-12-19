"""快捷方式工具：问一个 .lnk / .url 到底指向哪儿。

`.lnk` 是二进制，`read_file` 直接读只有乱码。read_file 里已经会自动调解析，
这个工具是给它一个明确的入口（模型看到一屏 .lnk 时，直接问「这些指向啥」）。
"""
from pathlib import Path

from ... import shortcut
from ..registry import resolve, tool


@tool(
    "lnk_target",
    "解析 Windows 快捷方式（.lnk 或 .url）指向哪里：目标是哪个程序/文件、"
    "带什么参数、工作目录在哪。也可以给一个目录，把里面所有 .lnk 一次解出来。",
    {
        "type": "object",
        "properties": {
            "path": {"type": "string",
                     "description": "快捷方式文件，或一个装着一堆 .lnk 的目录"},
        },
        "required": ["path"],
    },
    group="fs",
)
def lnk_target(path: str) -> str:
    p = resolve(path)
    if not p.exists():
        return f"路径不存在：{p}"

    if p.is_dir():
        items = sorted(list(p.glob("*.lnk")) + list(p.glob("*.url")))
        if not items:
            return f"{p} 里没有快捷方式（.lnk / .url）。"
        rows = [f"{p} 里有 {len(items)} 个快捷方式："]
        for f in items:
            one = shortcut.describe(f)
            # 目录模式下压成一行：名字 → 目标
            line = one.replace("\n", " ｜ ").replace("快捷方式：", "").strip()
            rows.append(f"· {line}")
        return "\n".join(rows)

    if p.suffix.lower() not in (".lnk", ".url"):
        try:
            return shortcut.describe(p) + f"\n（注意：{p.suffix or '没有后缀'} 不是快捷方式，这是硬试的结果）"
        except Exception as e:                  # noqa: BLE001
            return f"{p.name} 不是快捷方式，也不是能解析的格式：{e}"

    return shortcut.describe(p)
