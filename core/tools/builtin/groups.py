"""工具组挂载：懒加载状态下，把某一组工具现挂上来。

**为什么要有**：69 个工具的说明书本身就是 15.7K token，占 57K 窗口的 27.5%，
而且每轮请求都要重新预填充一遍。默认只挂常用几组，其余在 system prompt 里
留一句话说明「有这些，没挂上」，模型判断需要了再自己挂——挂上后下一步请求
就带着它们的完整说明书。

**和「设置 → 工具」那两个开关的分工**（三件事，别混）：
    停用（DISABLED）  长期关掉，写进配置，重启还在，模型的工具表里根本没有它
    挂起（这里）      只是这一轮没下发，省上下文；挂上就走，下次任务回到默认
    权限（ACCESS）    挡住了不给用，报错时说明该升到哪一档
"""
from ... import toolnames
from .. import registry
from ..registry import tool

PARAMS = {
    "type": "object",
    "properties": {
        "group": {
            "type": "string",
            "description": "组名用英文：desktop 桌面 / ui 控件 / flow 流程 / "
                           "job 任务 / web 联网 / shell 命令 / fs 文件 / "
                           "memory 记忆 / mcp:browser 浏览器 / mcp:media 多媒体 / "
                           "mcp:freedl 下载 / mcp:disk 磁盘清理 / mcp:demo 样例；"
                           "传 all 一次全部激活；不传则列出当前挂起的组",
        }
    },
}


def _resolve(g: str, have: dict) -> str:
    """认组名。模型爱写 browser，不写 mcp:browser，这里替它补上。"""
    if g in have:
        return g
    if f"mcp:{g}" in have:
        return f"mcp:{g}"
    return ""


def _title(g: str) -> str:
    if g.startswith("mcp:"):
        server = g[4:]
        return f"MCP·{toolnames.GROUPS.get(server, server)}"
    return toolnames.GROUPS.get(g, g)


@tool(
    "enable_group",
    "手上暂时没有某类工具，就把那一组激活挂上来。激活后下一步直接调它们。"
    "先看 system prompt 末尾「挂起待激活」那段写的有哪些组，别猜组名。",
    PARAMS,
    group="meta",
    mode="read",
)
def enable_group(group: str = "") -> str:
    cur = registry.ACTIVE_GROUPS
    if cur is None:
        return "所有工具都已经在手上（没有挂起的组），直接调就行，不用挂。"
    have = registry.groups()
    g = (group or "").strip()

    if not g:
        pk = registry.parked()
        lines = ["要挂哪一组？当前挂起的有："]
        for name, names in pk.items():
            lines.append("  " + toolnames.group_brief(name, names))
        lines.append("传组名（英文）或 all。")
        return "\n".join(lines)

    if g in ("all", "全部", "*"):
        registry.set_active(None)
        return (f"已全部挂上，现在手上有 {len(registry.schemas())} 个工具。"
                f"顺便提醒：工具越多，挑错的机会也越多，按需挂更稳。")

    real = _resolve(g, have)
    if not real:
        avail = "、".join(k for k in have if k not in cur) or "（没有挂起的组）"
        return f"没有「{g}」这一组。现在能挂的是：{avail}"

    names = sorted(have[real])
    if real in cur:
        return f"【{_title(real)}】本来就在手上（{len(names)} 个），直接调。"

    registry.set_active(cur | {real})
    lst = "、".join(f"{n}（{toolnames.zh(n)}）" if toolnames.zh(n) else n
                    for n in names)
    return f"已挂上【{_title(real)}】{len(names)} 个：{lst}\n下一步直接调它们。"
