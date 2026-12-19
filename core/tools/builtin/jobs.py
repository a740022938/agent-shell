"""后台任务的工具：定时跑流程、盯窗口画面。

分工：
    job_flow    到点跑一份流程（每天几点 / 每几分钟 / 几分钟后一次）
    job_watch   盯住某个窗口：画面变了或安静下来就通知
    job_list    看有哪些任务、上次结果
    job_remove  删掉一个

**跑完怎么让用户知道**：结果会直接插进对话里（一条提示），不占模型的上下文，
也不花 token——后台线程跑，跑完就报。
"""
from __future__ import annotations

import time

from ... import jobs
from ..registry import tool


def _when_at(at: str, every_minutes: int, once_in_minutes: int) -> dict:
    picked = [bool(at.strip()), int(every_minutes or 0) > 0, int(once_in_minutes or 0) > 0]
    if sum(picked) != 1:
        raise ValueError("at / every_minutes / once_in_minutes 只能给一个")
    if at.strip():
        return {"type": "daily", "at": at.strip()}
    if int(every_minutes or 0) > 0:
        return {"type": "every", "seconds": int(every_minutes) * 60}
    return {"type": "once", "ts": time.time() + int(once_in_minutes) * 60}


@tool(
    "job_flow",
    "让一份存好的流程自己到点跑。三种时间任选一个："
    "at=\"09:00\" 每天这个点；every_minutes=30 每 30 分钟；once_in_minutes=10 十分钟后跑一次。"
    "跑完结果会直接出现在对话里。先 flow_list 看有哪些流程可跑。",
    {
        "type": "object",
        "properties": {
            "flow": {"type": "string", "description": "要跑的流程名（flow_list 里看到的）"},
            "at": {"type": "string", "description": "每天几点跑，如 09:00"},
            "every_minutes": {"type": "integer", "description": "隔多少分钟跑一次"},
            "once_in_minutes": {"type": "integer", "description": "多少分钟后跑一次"},
            "vars": {"type": "object", "description": "流程里 {{变量}} 的值"},
            "title": {"type": "string", "description": "给这个任务起个名，方便认"},
        },
        "required": ["flow"],
    },
    group="job",
    mode="write",
)
def job_flow(flow: str, at: str = "", every_minutes: int = 0,
             once_in_minutes: int = 0, vars: dict = None, title: str = "") -> str:
    if not any([at.strip(), int(every_minutes or 0), int(once_in_minutes or 0)]):
        return ("没说什么时候跑。三选一：at=\"09:00\" / every_minutes=30 / "
                "once_in_minutes=10。")
    try:
        when = _when_at(at, every_minutes, once_in_minutes)
    except ValueError as e:
        return str(e)
    try:
        job = jobs.add("flow", flow=flow, when=when, vars=vars or {},
                       title=title or f"跑流程「{flow}」")
    except Exception as e:                              # noqa: BLE001
        return f"建不了任务：{e}"
    nxt = time.strftime("%m-%d %H:%M", time.localtime(job["next_ts"]))
    return (f"已排上（{job['id']}）：{jobs.describe(job)}。第一次在 {nxt}。"
            "跑完结果会自己出现在对话里；不想跑就说一声，用 job_remove 删掉。")


@tool(
    "job_watch",
    "盯住某个窗口的画面，有结论就告诉你。"
    "mode=change：画面一变就报（盯盘、等下载条动起来），报完自动停；"
    "mode=settle：连续几次没变化才报（等编译结束、等安装完），不会因为动画一直刷。"
    "后台直接按窗口矩形截图，**不会激活窗口**，不会打断你打字。",
    {
        "type": "object",
        "properties": {
            "window": {"type": "string", "description": "窗口标题的关键词，如「Visual Studio」"},
            "mode": {"type": "string", "enum": ["change", "settle"],
                     "description": "change 变了就报 / settle 安静下来才报"},
            "settle": {"type": "integer", "description": "mode=settle 时连续几次不变算结束，默认 3"},
            "interval": {"type": "integer", "description": "几秒看一眼，默认 2，最快 5"},
            "title": {"type": "string", "description": "任务名"},
        },
        "required": ["window"],
    },
    group="job",
    mode="write",
)
def job_watch(window: str, mode: str = "change", settle: int = 3,
              interval: int = 2, title: str = "") -> str:
    m = (mode or "change").strip().lower()
    if m not in ("change", "settle"):
        return "mode 只能是 change 或 settle。"
    try:
        job = jobs.add("watch", window=window, mode=m, settle=int(settle or 3),
                       interval=max(5, int(interval or 5)),
                       title=title or f"盯「{window}」")
    except Exception as e:                              # noqa: BLE001
        return f"建不了任务：{e}"
    return (f"开始盯（{job['id']}）：{jobs.describe(job)}。"
            "有结论会直接出现在对话里。窗口不能被别的窗口完全挡住，不然看到的是挡它的那个画面。")


@tool(
    "job_list",
    "看现在有哪些后台任务（定时跑流程 / 盯窗口），以及它们上次跑的结果。",
    {"type": "object", "properties": {}},
    group="job",
    mode="read",
)
def job_list() -> str:
    items = jobs.load()
    if not items:
        return "现在没有后台任务。要定时跑流程用 job_flow，要盯窗口用 job_watch。"
    lines = [f"[{len(items)} 个任务]"]
    for j in items:
        state = "开着" if j.get("enabled") else "已停"
        lines.append(f"- {j.get('id')}  [{state}]  {jobs.describe(j)}")
        last = j.get("last") or {}
        if last:
            when = time.strftime("%m-%d %H:%M", time.localtime(float(last.get("ts") or 0)))
            mark = "成" if last.get("ok") else "败"
            body = (last.get("text") or "").strip().splitlines()
            tail = body[-1][:80] if body else ""
            lines.append(f"    上次 {when} {mark}：{tail}")
    return "\n".join(lines)


@tool(
    "job_remove",
    "删掉一个后台任务（id 从 job_list 拿，形如 j1）。想暂停但留着记录，也用它——不跑就是删。",
    {
        "type": "object",
        "properties": {"id": {"type": "string", "description": "任务 id，如 j1"}},
        "required": ["id"],
    },
    group="job",
    mode="write",
)
def job_remove(id: str) -> str:
    return (f"已删掉任务 {id}" if jobs.remove(id)
            else f"没有 {id} 这个任务，job_list 看一下？")
