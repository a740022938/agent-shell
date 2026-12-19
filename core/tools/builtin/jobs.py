"""后台任务的工具：定时跑流程、盯窗口画面。

分工：
    job_flow    到点跑一份流程（每天几点 / 每几分钟 / 几分钟后一次）
    job_watch   盯住某个窗口：画面变了或安静下来就通知
    job_run     把一条命令丢到后台跑（装软件、编译、压视频、跑长脚本），跑完通知
    job_list    看有哪些任务、上次结果
    job_remove  删掉一个

**跑完怎么让用户知道**：结果会直接插进对话里（一条提示），不占模型的上下文，
也不花 token——后台线程跑，跑完就报。
"""
from __future__ import annotations

import re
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
    "job_run",
    "把一条命令丢到后台跑，立刻回来，不用等它跑完——装软件、编东西、压视频、跑长脚本都用这个。"
    "跑完（或失败）结果会自己出现在对话里，中途想看进度用 job_list。"
    "只是一两秒就完事的命令，直接用 run_shell 更快。",
    {
        "type": "object",
        "properties": {
            "cmd": {"type": "string", "description": "要跑的命令行（整条，带参数）"},
            "title": {"type": "string", "description": "任务名，方便认"},
            "cwd": {"type": "string", "description": "在哪个目录跑，默认工作目录"},
            "timeout": {"type": "integer",
                        "description": "最多跑多少秒，超了就被掐掉，默认 3600"},
            "verify": {"type": "string",
                       "description": "跑完还要核一遍什么，一行一条，可多条："
                                      "file:C:\\路径\\程序.exe / cmd:程序 --version / "
                                      "reg:HKLM\\SOFTWARE\\...\\Uninstall\\某软件。不想核就留空"},
        },
        "required": ["cmd"],
    },
    group="job",
    mode="exec",
)
def job_run(cmd: str, title: str = "", cwd: str = "", timeout: int = 3600,
            verify: str = "") -> str:
    if not str(cmd or "").strip():
        return "没给命令。cmd 要写整条命令行，比如 python D:\\脚本.py --all"
    text = cmd.strip()
    if ("\n" in text or "\r" in text) and re.search(r'(?:^|\s)(?:-c|-Command|-e)\s+"', text):
        return ("这条命令把多行代码塞进了引号里（-c \"…\"），cmd.exe 装不下：引号内的换行"
                "会被拆断，程序只拿到半截代码、退出码 0、其实什么都没干。\n"
                "改成两步：先用 write_file 把代码写成 .py 文件，再 job_run 那个文件。")
    try:
        job = jobs.add("run", cmd=text, cwd=(cwd or "").strip(),
                       timeout=max(1, int(timeout or 3600)),
                       verify=(verify or "").strip(),
                       title=title.strip() or "后台命令")
    except Exception as e:                               # noqa: BLE001
        return f"起不了这个后台任务：{e}"
    extra = "，跑完还要核一遍你写的那些" if (verify or "").strip() else ""
    # 截断要标出来：不然一条被截到 80 字的命令看起来像「原样就这么长」，
    # 人和模型都会以为参数到那儿就结束了（第一次真机就是这种半截回显）。
    brief = text[:80] + ("…" if len(text) > 80 else "")
    return (f"已经丢到后台跑了（{job['id']}）：{brief}\n"
            f"日志在 {job.get('log')}{extra}。\n"
            "跑完结果会自己出现在对话里；想知道现在到哪一步了，用 job_list 看。")


@tool(
    "job_list",
    "看现在有哪些后台任务（定时跑流程 / 盯窗口 / 后台跑命令），以及它们上次跑的结果。",
    {"type": "object", "properties": {}},
    group="job",
    mode="read",
)
def job_list() -> str:
    items = jobs.load()
    if not items:
        return ("现在没有后台任务。定时跑流程用 job_flow，盯窗口用 job_watch，"
                "后台跑命令用 job_run。")
    lines = [f"[{len(items)} 个任务]"]
    for j in items:
        if j.get("kind") == "run":
            # 一次性任务没有「开关」这回事，跑完就是跑完了，别拿「已停」糊人
            state = {"pending": "等着跑", "running": "在跑", "done": "跑完了",
                     "failed": "跑失败了", "lost": "没接住"}.get(
                         str(j.get("state") or ""), "状态不明")
        else:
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
