"""记忆工具：remember 记一条，recall 查一查。

开工时记忆已经自动注入 system prompt，不用模型主动查；
recall 是给「想找更早某条细节」用的。
"""
from ... import memory as mem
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
    return mem.remember(section, text)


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
)
def recall(query: str = "", section: str = "") -> str:
    return mem.recall(query, section)
