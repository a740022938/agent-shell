"""记忆工具：remember 记一条，recall 查一查，tidy_memory 清一清。

开工时记忆已经自动注入 system prompt，不用模型主动查；
recall 是给「想找更早某条细节」用的。
"""
from ... import memory as mem
from ... import pending
from ..registry import tool


@tool(
    "remember",
    "把「下次还会用到的事实」记进跨会话记忆，以后每次开工都会自动带上。"
    "该记：项目的路径和入口、跑测试的命令、某条链路为什么这么定、踩过的坑怎么绕。"
    "不该记：这次做了什么、聊天里说过的话、临时的文件内容、一次性的输出。"
    "一句话一条，写结论不写推导。同一条重复记只更新时间。",
    {
        "type": "object",
        "properties": {
            "text": {"type": "string",
                     "description": "要记的一句话，比如「回归脚本是 tests\\regress.ps1，54 个，跑前把界面最小化」"},
            "section": {"type": "string",
                        "description": "归到哪一节，按项目或主题分，如 agent-shell、工具箱Pro、用户偏好。默认「其它」"},
        },
        "required": ["text"],
    },
    group="memory",
    mode="read",
)
def remember(text: str, section: str = "其它") -> str:
    receipt = mem.remember(section, text)
    # 记进长期记忆后，把候选账里说同一件事的勾掉；失败回执（空内容/超长）不销。
    if not receipt.startswith(("没写内容", "这条太长")):
        try:
            pending.consume(text)
        except Exception:  # noqa: BLE001 核销失败不挡记记忆
            pass
    return receipt


@tool(
    "recall",
    "查跨会话记忆。开工时最近的那部分已经自动在上下文里了，"
    "所以这个工具是给「想找更早某条细节」「确认以前是怎么定的」用的。"
    "可以按关键词或节名过滤。",
    {
        "type": "object",
        "properties": {
            "query": {"type": "string", "description": "关键词，比如 端口、测试、路径。空则全列"},
            "section": {"type": "string", "description": "只看某一节，如 agent-shell"},
        },
    },
    group="memory",
    mode="read",
    par=True,
)
def recall(query: str = "", section: str = "") -> str:
    return mem.recall(query, section)


@tool(
    "forget",
    "删掉一条记错的跨会话记忆。给一段能认出那条的原文，**只命中一条才删**。"
    "记歪了、事实反了、或两条互相打架时用它；只是换了说法用 remember 覆盖就行，不必删。"
    "默认只回「要删的是哪条」，带 confirm=true 才真删（删前自动备份）。",
    {
        "type": "object",
        "properties": {
            "text": {"type": "string",
                     "description": "那条记忆里的一段原文，至少 4 个字；撞车了就写长一点"},
            "section": {"type": "string",
                        "description": "只在这一节里找，如 agent-shell。空则全找"},
            "confirm": {"type": "boolean",
                        "description": "true 才真删。默认 false，只告诉你删哪条"},
        },
        "required": ["text"],
    },
    group="memory",
    mode="write",
)
def forget(text: str, section: str = "", confirm: bool = False) -> str:
    return mem.forget(text, section, confirm)


@tool(
    "tidy_memory",
    "整理跨会话记忆：把「换个说法又记一遍」的合并掉，超量时淘汰最旧的。"
    "默认只出计划、不动文件，看清楚了再 apply=true。"
    "过时的条目只列出来、永远不自动删——一条错的旧事实比没有更坏，得人来看。",
    {
        "type": "object",
        "properties": {
            "section": {"type": "string",
                        "description": "只整某一节，如 agent-shell。空则整全部"},
            "apply": {"type": "boolean",
                      "description": "true 才真写盘（写前自动备份）。默认 false 出预览"},
        },
    },
    group="memory",
    mode="write",
)
def tidy_memory(section: str = "", apply: bool = False) -> str:
    return mem.tidy(section, apply)
