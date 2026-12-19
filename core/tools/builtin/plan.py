"""任务计划工具：模型把「要分几步、走到哪了」写给界面看。

返回值有点特殊：开头是个带 __plan__ 键的 JSON，agent 见到它就把结构转成
PLAN 事件发给界面，然后把 text 部分当普通工具结果回灌给模型。
这样界面拿到干净的结构，模型拿到干净的一句话，两边都不别扭。
"""
import json

from ..registry import tool

STATES = ("todo", "doing", "done", "skip")
MAX_STEPS = 12


def _norm(steps) -> list:
    """把模型可能传的形状统一成 [{text, state}]。"""
    out = []
    for s in steps or []:
        if isinstance(s, str):
            out.append({"text": s.strip(), "state": ""})
        elif isinstance(s, dict):
            text = str(s.get("text") or s.get("title") or s.get("step") or "").strip()
            state = str(s.get("state") or "").strip()
            if text:
                out.append({"text": text,
                            "state": state if state in STATES else ""})
    out = [s for s in out if s["text"]][:MAX_STEPS]

    # 没标状态的就按位置补：第一个没完成的算"进行中"，其余"待办"
    has_doing = any(s["state"] == "doing" for s in out)
    for s in out:
        if s["state"]:
            continue
        s["state"] = "todo" if has_doing else "doing"
        has_doing = True
    # 全都标了状态却没一个"进行中"，把第一个待办提上来，免得进度看着像停了
    if not has_doing:
        for s in out:
            if s["state"] == "todo":
                s["state"] = "doing"
                break
    return out


@tool(
    "update_plan",
    "把当前任务的步骤清单和进度写给用户看。开始一个需要三步以上的任务时先列计划，"
    "之后每完成一步就再调一次更新状态。一步就能办完的小事不要用它。",
    {
        "type": "object",
        "properties": {
            "steps": {
                "type": "array",
                "description": "完整步骤清单，每次都要给全，不是只给变化的那一步",
                "items": {
                    "type": "object",
                    "properties": {
                        "text": {"type": "string", "description": "这一步做什么，一句话"},
                        "state": {
                            "type": "string",
                            "enum": ["todo", "doing", "done", "skip"],
                            "description": "todo 待办 / doing 正在做 / done 已完成 / skip 跳过",
                        },
                    },
                    "required": ["text"],
                },
            },
            "note": {"type": "string", "description": "可选：一句话说明为什么调整顺序或跳过某步"},
        },
        "required": ["steps"],
    },
    group="plan",
)
def update_plan(steps: list, note: str = "") -> str:
    items = _norm(steps)
    if not items:
        raise ValueError("steps 不能为空，至少给一步")

    done = sum(1 for s in items if s["state"] == "done")
    doing = next((s for s in items if s["state"] == "doing"), None)
    progress = f"{done}/{len(items)}"

    tail = f"，进行中：{doing['text']}" if doing else ""
    msg = f"计划已更新（{progress} 步完成{tail}）"
    if note:
        msg += f"\n说明：{note}"

    return json.dumps({
        "__plan__": {"steps": items, "progress": progress, "note": note},
        "text": msg,
    }, ensure_ascii=False)
