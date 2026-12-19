"""把一次成功的桌面操作存成可重放的流程。

三个工具分工：
    flow_list   看有哪些流程、某个流程长什么样
    flow_save   存流程（不给 steps 就把刚才这一轮的动作直接存下来）
    flow_run    跑流程，一步一句报告，错在哪步就停在哪步

**给模型的坐标规矩（重要）**：步骤里的点击写 `window` + `dx` `dy`，
表示「在那个窗口里，从左上角往右 dx、往下 dy」。不要写绝对坐标 `x` `y`——
窗口一挪就全错。绝对坐标只在真要「点屏幕上固定位置」时才用。
"""
from __future__ import annotations

import json

from ... import flows
from ..registry import tool


@tool(
    "flow_list",
    "列出存过的桌面操作流程；给 name 就展开看它的每一步（含坐标、文字）。"
    "要复用以前做过的操作，先看这里有什么。",
    {
        "type": "object",
        "properties": {"name": {"type": "string", "description": "流程名，不填就列全部"}},
    },
    group="flow",
    mode="read",
)
def flow_list(name: str = "") -> str:
    if (name or "").strip():
        f = flows.load(name)
        if not f:
            names = "、".join(x["name"] for x in flows.list_flows()) or "（还没有）"
            return f"没有叫「{name}」的流程。现有的：{names}"
        lines = [f"流程「{f['name']}」{('— ' + f['note']) if f.get('note') else ''}",
                 f"存于 {f.get('saved') or '?'}，{len(f['steps'])} 步："]
        for i, st in enumerate(f["steps"], 1):
            lines.append(f"  {i}. {json.dumps(st, ensure_ascii=False)}")
        return "\n".join(lines)

    items = flows.list_flows()
    if not items:
        return ("还没有存过流程。做完一遍操作后调 flow_save 就能存下来，"
                "下次用 flow_run 一步跑完。")
    lines = [f"[{len(items)} 个流程]"]
    for it in items:
        note = f" — {it['note']}" if it["note"] else ""
        lines.append(f"- {it['name']}  {it['steps']} 步  {it['saved']}{note}")
    return "\n".join(lines)


@tool(
    "flow_save",
    "把一个操作序列存成流程，下次 flow_run 直接重放。"
    "不传 steps 时，会把刚才这一轮做过的桌面动作（激活窗口、点击、打字、按键、写剪贴板）"
    "自动整理成步骤存下来——坐标自动转成「窗口 + 偏移」，所以窗口挪了也不怕。"
    "传了 steps 就按你给的存。",
    {
        "type": "object",
        "properties": {
            "name": {"type": "string", "description": "流程名，中文也行，比如「记事本记一笔」"},
            "note": {"type": "string", "description": "一句话说明这流程是干什么的"},
            "steps": {
                "type": "array",
                "description": (
                    "步骤列表。每步一个对象，do 是动作："
                    "shell(命令) / focus(激活窗口) / click / double / right / middle / move / "
                    "drag / scroll / click_text(window+text，按画面上的字点，比坐标抗改版) / "
                    "type(打字) / key(按键) / clip_write / clip_read / "
                    "expect_clip(断言剪贴板含某串) / expect_window / wait(等) / shot(截图) / note。"
                    "点击类要写 window + dx + dy（窗口内偏移），或 x + y 绝对坐标；"
                    "再给一个 label（这点的是什么字）就更稳——位置偏了它能按字重新找到。"
                    "文字里可以用 {{变量}}，跑的时候传 vars。"
                ),
                "items": {"type": "object"},
            },
        },
        "required": ["name"],
    },
    group="flow",
    mode="write",
)
def flow_save(name: str, note: str = "", steps: list = None) -> str:
    captured = False
    labeled = 0
    if steps:
        try:
            path = flows.save(name, steps, note)
        except Exception as e:                          # noqa: BLE001
            return f"存不了：{e}"
    else:
        auto = flows.captured()
        if not auto:
            return ("这一轮还没有可存的动作。先做一遍（激活窗口 → 点击 → 打字…），"
                    "做完再说「存成流程」；或者直接把 steps 写给我。")
        # 顺手记下每处点的是什么字。只在「刚干完自动整理」时做：
        # 这时窗口还在原位、画面就是刚才那个，认出来的是准的
        try:
            labeled = flows.enrich_labels(auto)
        except Exception:                               # noqa: BLE001
            labeled = 0
        try:
            path = flows.save(name, auto, note)
        except Exception as e:                          # noqa: BLE001
            return f"自动整理的步骤存不了：{e}"
        captured = True
    flows.clear_notes()
    f = flows.load(name)
    n = len(f["steps"]) if f else 0
    # 简报一下坐标是锚在哪些窗口上的，好判断这份流程靠不靠谱
    wins = sorted({s.get("window") for s in (f or {}).get("steps", []) if s.get("window")})
    tail = f"锚在窗口：{'、'.join(wins)}" if wins else "全是屏幕绝对坐标（窗口挪了会失效）"
    if labeled:
        tail += f"；顺手记下 {labeled} 处目标文字（位置偏了能按字找回来）"
    head = "从刚才这一轮自动整理" if captured else "按你给的步骤"
    return (f"已存流程「{name}」（{head}，{n} 步）→ {path.name}\n"
            f"{tail}。下次 flow_run 就能重放。")


@tool(
    "flow_run",
    "重放一份存好的流程。一步一步做，每步一行结果；哪步失败就停在哪步，"
    "后面的不会硬跑（免得在错的位置乱点）。坐标按窗口现算，窗口挪过也点得准。",
    {
        "type": "object",
        "properties": {
            "name": {"type": "string", "description": "流程名"},
            "vars": {
                "type": "object",
                "description": "步骤里 {{变量}} 的值，比如 {\"文字\": \"今天下雨\"}",
            },
        },
        "required": ["name"],
    },
    group="flow",
    mode="exec",
)
def flow_run(name: str, vars: dict = None) -> str:
    try:
        return flows.run(name, vars or {})
    except Exception as e:                              # noqa: BLE001
        return f"跑流程出错了：{type(e).__name__}: {e}"


@tool(
    "flow_delete",
    "删掉一份流程。",
    {
        "type": "object",
        "properties": {"name": {"type": "string", "description": "流程名"}},
        "required": ["name"],
    },
    group="flow",
    mode="write",
)
def flow_delete(name: str) -> str:
    return f"已删除流程「{name}」" if flows.delete(name) else f"没有叫「{name}」的流程"
