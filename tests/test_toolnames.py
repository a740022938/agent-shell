"""界面中文名：模型那边一个字都不改，人看的这一层不能漏。

工具名是 API 合同（`mcp__browser__click` 这种长名改不了），
界面靠 toolnames.zh 翻成中文短名。漏登记就回落成描述整句——
一行挤不下，也看不出它是干啥的，等于这个工具在人眼里不存在。

这个测试守着「新加工具、新加组，必须同时登记中文」。
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import toolnames  # noqa: E402
from core.tools import registry  # noqa: E402
from core.tools.loader import load_builtin  # noqa: E402

PASS = 0
FAIL = 0


def chk(name: str, cond: bool, extra: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ok  {name}")
    else:
        FAIL += 1
        print(f"  !!  {name}   {extra}")


def _width(text: str) -> int:
    """按界面上的显示宽度算：汉字两格、西文一格。

    不按字数——`跑 Python` 是 8 个字符，但拉丁字窄，实际只占 4 个汉字的宽度，
    一行放得下。按字数卡会把这种好名字误判成违规。
    """
    return sum(2 if ord(ch) > 0x2E80 else 1 for ch in text)


def main() -> int:
    load_builtin()
    builtin = {n: t for n, t in registry.REGISTRY.items()
               if not n.startswith("mcp__")}

    print("— 覆盖率 —")
    chk(f"内置工具都加载了（{len(builtin)} 个）", len(builtin) > 40, str(len(builtin)))

    missing = sorted(n for n in builtin if n not in toolnames.ZH)
    chk("每个内置工具都登记了中文短名", not missing, str(missing))

    blank = sorted(n for n in builtin
                   if n in toolnames.ZH and not toolnames.ZH[n].strip())
    chk("没有空白的短名", not blank, str(blank))

    long = {n: toolnames.ZH[n] for n in builtin
            if n in toolnames.ZH and _width(toolnames.ZH[n]) > 12}
    chk("短名不超过 6 个汉字宽（一行放得下）", not long, str(long))

    groups = sorted({t.group for t in builtin.values()})
    nogroup = [g for g in groups if g not in toolnames.GROUPS]
    chk(f"每个内置组都有中文标题（{len(groups)} 组）", not nogroup, str(nogroup))

    nolatin = [g for g in groups if g not in toolnames.group(g)]
    chk("组标题都留着英文原名（报错日志里对得上）", not nolatin, str(nolatin))

    print("— MCP 与回落 —")
    chk("MCP 组标题走 MCP 分支",
        toolnames.group("mcp:browser").startswith("MCP · "))
    chk("MCP 组标题带 server 真名",
        "browser" in toolnames.group("mcp:browser"))
    chk("没登记中文的 server 不硬造",
        toolnames.group("mcp:unknown_srv") == "MCP · unknown_srv")

    chk("mcp 工具按 server:name 查得中",
        toolnames.zh("mcp__browser__click") == "点一下")
    chk("mcp 工具查不到就给空", toolnames.zh("mcp__nope__run") == "")

    chk("没登记的工具回落描述第一句",
        toolnames.zh("zzz_a", "扫一遍目录里的东西。后面还有。") == "扫一遍目录里的东西")
    chk("回落砍掉括号里的补充",
        toolnames.zh("zzz_b", "算哈希（sha256）") == "算哈希")
    chk("回落最多 12 字", len(toolnames.zh("zzz_c", "一" * 30)) == 12)
    chk("连描述都没有就返回空", toolnames.zh("zzz_d") == "")

    print("— label —")
    chk("label 拼成「名 中文」",
        toolnames.label("list_dir") == "list_dir  列目录")
    chk("label 拿不到中文就只给名",
        toolnames.label("zzz_d") == "zzz_d")

    print(f"\n界面中文名：{PASS} 通过 / {FAIL} 失败")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
