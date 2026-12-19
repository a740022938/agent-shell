"""向用户提问的工具：让 Agent 主动停下来问一句，用户在界面上点选。

它本身不读写任何东西（mode="read"），真正干活的是 agent 挂上来的
ASK_HANDLER：那边会把当前线程挂起，等界面把答案送回来。
所以没有界面（纯命令行、测试脚本）时调用它会直接报错。
"""
from .. import registry
from ..registry import tool


def _norm(options) -> list:
    """把模型可能传的各种选项写法统一成 [{label, description}]。"""
    out = []
    for o in options or []:
        if isinstance(o, str):
            out.append({"label": o.strip(), "description": ""})
        elif isinstance(o, dict):
            label = str(o.get("label") or o.get("text") or o.get("value") or "").strip()
            if label:
                out.append({"label": label,
                            "description": str(o.get("description") or "").strip()})
    return out[:8]                       # 选项太多用户也看不完


@tool(
    "ask_user",
    "当需要用户拍板时（选方案、选路径、选要不要继续），停下来把选项摆给用户点选，"
    "而不是自己替用户决定。用户答完你会拿到结果。"
    "能自己查证的（读文件、列目录）不要问，只有真的取决于用户偏好时才问。",
    {
        "type": "object",
        "properties": {
            "question": {"type": "string", "description": "要问的问题，一句话说清"},
            "options": {
                "type": "array",
                "description": "2~4 个候选，按推荐顺序排，第一个放你建议的那个",
                "items": {
                    "type": "object",
                    "properties": {
                        "label": {"type": "string", "description": "选项短名，如「A. 先备份再改」"},
                        "description": {"type": "string", "description": "一句话说明这个选项的后果"},
                    },
                    "required": ["label"],
                },
            },
            "multi": {"type": "boolean", "description": "是否允许多选，默认否"},
            "hint": {"type": "string", "description": "可选的补充说明，显示在选项下方"},
        },
        "required": ["question", "options"],
    },
    group="ask",
)
def ask_user(question: str, options: list, multi: bool = False,
             hint: str = "") -> str:
    opts = _norm(options)
    if len(opts) < 2:
        raise ValueError("ask_user 至少需要两个选项，否则直接问就行")

    handler = registry.ASK_HANDLER
    if handler is None:
        raise RuntimeError("当前环境没有界面，无法向用户提问，请自行决定并说明理由")
    return handler(question=str(question).strip(), options=opts,
                   multi=bool(multi), hint=str(hint).strip())
