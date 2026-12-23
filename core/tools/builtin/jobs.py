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

# 非画面信号：跟 core/probes.py 的类型一一对应。
SIGNALS = (
    "window_present", "window_gone", "proc_present", "proc_gone",
    "port_open", "port_closed", "file_exists", "file_changed", "dir_idle",
)
# 哪些信号要带路径 / 进程名 / 端口
_TARGET_SIGNALS = {"window_present", "window_gone", "proc_present", "proc_gone",
                   "file_exists", "file_changed", "dir_idle"}
_PORT_SIGNALS = {"port_open", "port_closed"}


def _build_cond(signal: str, target: str, host: str, port: int) -> dict:
    """把工具参数拼成 probes 条件 dict；对不上号就抛 ValueError。"""
    sig = str(signal or "").strip()
    if sig not in SIGNALS:
        raise ValueError(f"signal 只能是：{', '.join(SIGNALS)}")
    cond: dict = {"type": sig}
    if sig in _TARGET_SIGNALS:
        if not str(target or "").strip():
            raise ValueError(f"{sig} 要给 target（窗口关键词 / 进程名 / 路径）")
        cond["target"] = str(target).strip()
    elif sig in _PORT_SIGNALS:
        if not port:
            raise ValueError(f"{sig} 要给 port（端口号）")
        cond["host"] = str(host or "127.0.0.1").strip() or "127.0.0.1"
        cond["port"] = int(port)
    return cond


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
    "到点自动跑一件事。两种动作任选：action_kind=\"flow\" 跑一份存好的流程（默认）；"
    "action_kind=\"run\" 到点直接跑一条命令，不用先存流程。\n"
    "时间三选一：at=\"09:00\" 每天这个点；every_minutes=30 每 30 分钟；"
    "once_in_minutes=10 十分钟后跑一次。跑完结果会直接出现在对话里。"
    "跑流程先 flow_list 看有哪些流程可跑。",
    {
        "type": "object",
        "properties": {
            "action_kind": {"type": "string", "enum": ["flow", "run"],
                            "description": "flow=跑到点流程（默认）；run=到点跑一条命令"},
            "flow": {"type": "string", "description": "action_kind=flow 时要跑的流程名（flow_list 里看到的）"},
            "cmd": {"type": "string", "description": "action_kind=run 时要跑的整条命令行"},
            "cwd": {"type": "string", "description": "action_kind=run 时在哪个目录跑，默认工作目录"},
            "timeout": {"type": "integer", "description": "action_kind=run 命令最多跑多少秒，默认 3600"},
            "verify": {"type": "string", "description": "action_kind=run 跑完还要核一遍什么，一行一条（同 job_run）"},
            "at": {"type": "string", "description": "每天几点跑，如 09:00"},
            "every_minutes": {"type": "integer", "description": "隔多少分钟跑一次"},
            "once_in_minutes": {"type": "integer", "description": "多少分钟后跑一次"},
            "vars": {"type": "object", "description": "流程里 {{变量}} 的值（flow 用）"},
            "title": {"type": "string", "description": "给这个任务起个名，方便认"},
            "retries": {"type": "integer", "description": "失败后自动重跑几次，默认 0 不重试"},
            "retry_delay": {"type": "integer", "description": "重试间隔秒数，默认 30"},
            "next": {"type": "string", "description": "本条成功后自动接力拉起的下一个任务 id（先建好、停用挂起）"},
        },
        "required": [],
    },
    group="job",
    mode="write",
)
def job_flow(action_kind: str = "flow", flow: str = "", cmd: str = "", cwd: str = "",
             timeout: int = 3600, verify: str = "", at: str = "", every_minutes: int = 0,
             once_in_minutes: int = 0, vars: dict = None, title: str = "",
             retries: int = 0, retry_delay: int = 30, next: str = "") -> str:
    kind = str(action_kind or "flow").strip().lower()
    if kind not in ("flow", "run"):
        return "action_kind 只能是 flow 或 run。"
    if not any([at.strip(), int(every_minutes or 0), int(once_in_minutes or 0)]):
        return ("没说什么时候跑。三选一：at=\"09:00\" / every_minutes=30 / "
                "once_in_minutes=10。")
    if kind == "flow" and not str(flow or "").strip():
        return "跑流程要给 flow（流程名）；要到点跑命令就把 action_kind 设成 run 并给 cmd。"
    if kind == "run" and not str(cmd or "").strip():
        return "到点跑命令要给 cmd（整条命令行）。"
    try:
        when = _when_at(at, every_minutes, once_in_minutes)
    except ValueError as e:
        return str(e)
    try:
        if kind == "run":
            job = jobs.add("run", cmd=cmd.strip(), when=when, cwd=(cwd or "").strip(),
                           timeout=max(1, int(timeout or 3600)), verify=(verify or "").strip(),
                           title=title.strip() or f"定时命令「{cmd.strip()[:20]}」",
                           retries=max(0, int(retries or 0)),
                           retry_delay=max(1, int(retry_delay or 30)),
                           next=str(next or "").strip())
        else:
            job = jobs.add("flow", flow=flow, when=when, vars=vars or {},
                           title=title or f"跑流程「{flow}」",
                           retries=max(0, int(retries or 0)),
                           retry_delay=max(1, int(retry_delay or 30)),
                           next=str(next or "").strip())
    except Exception as e:                              # noqa: BLE001
        return f"建不了任务：{e}"
    nxt = time.strftime("%m-%d %H:%M", time.localtime(job["next_ts"]))
    return (f"已排上（{job['id']}）：{jobs.describe(job)}。第一次在 {nxt}。"
            "跑完结果会自己出现在对话里；不想跑就说一声，用 job_remove 删掉。")


@tool(
    "job_watch",
    "盯住一件事，有结论就通知你。两种盯法二选一：\n"
    "① 盯窗口画面：给 window，mode=change 画面一变就报；mode=settle 连续几次没变才报"
    "（等编译/安装完）。后台按窗口矩形截图，**不激活窗口**，不打断打字。\n"
    "② 盯非画面信号：给 signal + target（或 port），不等画面——"
    "窗口出现/消失、进程在/不在、端口通/断、文件出现/改动、目录不再增长，命中就报。",
    {
        "type": "object",
        "properties": {
            "window": {"type": "string", "description": "窗口标题关键词，盯画面时用，如「Visual Studio」"},
            "signal": {"type": "string", "enum": list(SIGNALS),
                       "description": "非画面信号类型；给了它就不走画面盯梢"},
            "target": {"type": "string", "description": "信号目标：窗口关键词 / 进程名 / 文件或目录路径"},
            "host": {"type": "string", "description": "端口信号用，默认 127.0.0.1"},
            "port": {"type": "integer", "description": "端口信号用，端口号"},
            "mode": {"type": "string", "enum": ["change", "settle"],
                     "description": "仅画面盯梢：change 变了就报 / settle 安静下来才报"},
            "settle": {"type": "integer", "description": "mode=settle 时连续几次不变算结束，默认 3"},
            "interval": {"type": "integer", "description": "几秒看一眼，默认 5，最快 5"},
            "title": {"type": "string", "description": "任务名"},
        },
        "required": [],
    },
    group="job",
    mode="write",
)
def job_watch(window: str = "", signal: str = "", target: str = "",
              host: str = "127.0.0.1", port: int = 0, mode: str = "change",
              settle: int = 3, interval: int = 5, title: str = "") -> str:
    m = (mode or "change").strip().lower()
    if m not in ("change", "settle"):
        return "mode 只能是 change 或 settle。"
    try:
        if str(signal or "").strip():
            cond = _build_cond(signal, target, host, port)
            job = jobs.add("watch", cond=cond,
                           interval=max(5, int(interval or 5)),
                           title=title or f"盯 {jobs._cond_text(cond)}")
        else:
            if not str(window or "").strip():
                return "要么给 window（盯画面），要么给 signal + target（盯非画面信号）。"
            job = jobs.add("watch", window=window, mode=m, settle=int(settle or 3),
                           interval=max(5, int(interval or 5)),
                           title=title or f"盯「{window}」")
    except Exception as e:                              # noqa: BLE001
        return f"建不了任务：{e}"
    return (f"开始盯（{job['id']}）：{jobs.describe(job)}。"
            "有结论会直接出现在对话里。窗口不能被别的窗口完全挡住，不然看到的是挡它的那个画面。")


@tool(
    "job_wait",
    "等一个事件发生，再自动跑一个动作——不靠定时。比如：等某进程退出后清理、"
    "等某个端口通了再连、等下载目录不再增长后整理、等某窗口出现后操作。\n"
    "命中后动作只跑一次，跑完自动停。动作是流程给 action_kind=flow + flow；"
    "是命令给 action_kind=run + cmd。",
    {
        "type": "object",
        "properties": {
            "signal": {"type": "string", "enum": list(SIGNALS), "description": "要等的信号类型"},
            "target": {"type": "string", "description": "信号目标：窗口关键词 / 进程名 / 文件或目录路径"},
            "host": {"type": "string", "description": "端口信号用，默认 127.0.0.1"},
            "port": {"type": "integer", "description": "端口信号用，端口号"},
            "action_kind": {"type": "string", "enum": ["flow", "run"],
                            "description": "命中后跑流程还是跑命令"},
            "flow": {"type": "string", "description": "action_kind=flow 时的流程名"},
            "cmd": {"type": "string", "description": "action_kind=run 时要跑的命令行"},
            "vars": {"type": "object", "description": "流程里 {{变量}} 的值（flow 用）"},
            "cwd": {"type": "string", "description": "命令在哪个目录跑（run 用）"},
            "timeout": {"type": "integer", "description": "命令最多跑多少秒（run 用），默认 3600"},
            "interval": {"type": "integer", "description": "几秒看一眼条件，默认 5"},
            "title": {"type": "string", "description": "任务名"},
            "retries": {"type": "integer", "description": "动作失败后自动重跑几次，默认 0"},
            "retry_delay": {"type": "integer", "description": "重试间隔秒数，默认 30"},
            "next": {"type": "string", "description": "动作成功后接力的下一个任务 id"},
        },
        "required": ["signal", "action_kind"],
    },
    group="job",
    mode="write",
)
def job_wait(signal: str, action_kind: str, target: str = "", host: str = "127.0.0.1",
             port: int = 0, flow: str = "", cmd: str = "", vars: dict = None,
             cwd: str = "", timeout: int = 3600, interval: int = 5, title: str = "",
             retries: int = 0, retry_delay: int = 30, next: str = "") -> str:
    kind = str(action_kind or "").strip().lower()
    if kind not in ("flow", "run"):
        return "action_kind 只能是 flow 或 run。"
    try:
        cond = _build_cond(signal, target, host, port)
    except ValueError as e:
        return str(e)
    action: dict = {"kind": kind}
    if kind == "flow":
        if not str(flow or "").strip():
            return "action_kind=flow 要给 flow（流程名）。"
        action["flow"] = str(flow).strip()
        action["vars"] = vars or {}
    else:
        if not str(cmd or "").strip():
            return "action_kind=run 要给 cmd（命令行）。"
        action["cmd"] = cmd.strip()
        action["cwd"] = (cwd or "").strip()
        action["timeout"] = max(1, int(timeout or 3600))
    try:
        job = jobs.add("wait", cond=cond, action=action,
                       interval=max(5, int(interval or 5)),
                       title=title or f"等 {jobs._cond_text(cond)}",
                       retries=max(0, int(retries or 0)),
                       retry_delay=max(1, int(retry_delay or 30)),
                       next=str(next or "").strip())
    except Exception as e:                              # noqa: BLE001
        return f"建不了任务：{e}"
    return (f"已排上（{job['id']}）：{jobs.describe(job)}。"
            "条件命中后自动跑动作，结果会出现在对话里；不想等了用 job_remove 删掉。")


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
            "retries": {"type": "integer", "description": "失败后自动重跑几次，默认 0 不重试"},
            "retry_delay": {"type": "integer", "description": "重试间隔秒数，默认 30"},
            "next": {"type": "string", "description": "本条成功后自动接力拉起的下一个任务 id（先建好、停用挂起）"},
        },
        "required": ["cmd"],
    },
    group="job",
    mode="exec",
)
def job_run(cmd: str, title: str = "", cwd: str = "", timeout: int = 3600,
            verify: str = "", retries: int = 0, retry_delay: int = 30,
            next: str = "") -> str:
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
                       title=title.strip() or "后台命令",
                       retries=max(0, int(retries or 0)),
                       retry_delay=max(1, int(retry_delay or 30)),
                       next=str(next or "").strip())
    except Exception as e:                               # noqa: BLE001
        return f"起不了这个后台任务：{e}"
    extra = "，跑完还要核一遍你写的那些" if (verify or "").strip() else ""
    # 截断要标出来：不然一条被截到 80 字的命令看起来像「原样就这么长」，
    # 人和模型都会以为参数到那儿就结束了（第一次真机就是这种半截回显）。
    brief = text[:80] + ("…" if len(text) > 80 else "")
    return (f"已经丢到后台跑了（{job['id']}）：{brief}\n"
            f"日志在 {job.get('log')}{extra}。\n"
            "跑完结果会自己出现在对话里；想知道现在到哪一步了，用 job_tail 问它，"
            "或者到右边「任务」面板那行点「看」。")


@tool(
    "job_tail",
    "看一个后台命令现在跑到哪了：还在跑 / 跑完了、已经跑了多久、日志最后几行。"
    "日志里如果有进度数字（`42%`、`[3/10]`），会一并抓出来给你看——那是抄日志的，不一定准。"
    "不给 id 就看现在有几个在跑。",
    {
        "type": "object",
        "properties": {
            "id": {"type": "string", "description": "任务 id，如 j1；不填就看在跑的"},
            "lines": {"type": "integer", "description": "日志给最后几行，默认 12"},
        },
        "required": [],
    },
    group="job",
    mode="read",
)
def job_tail(id: str = "", lines: int = 12) -> str:
    items = jobs.load()
    if not items:
        return "现在没有后台任务。要跑命令用 job_run，要装软件用 install_app。"
    n = max(1, min(80, int(lines or 12)))
    jid = str(id or "").strip()

    head_note = ""
    if not jid:
        live = [j for j in items
                if j.get("kind") == "run" and j.get("state") in ("pending", "running")]
        if live:
            if len(live) == 1:
                jid = str(live[0].get("id"))
            else:
                return ("同时有 %d 个在跑，说要哪个：\n" % len(live)
                        + "\n".join(f"- {j.get('id')}  {jobs.describe(j)}" for j in live))
        else:
            done = [j for j in items if j.get("kind") == "run"]
            if not done:
                return "现在没有在跑的命令。"
            # 刚问过的任务跑完了，人下一句还是「跑到哪了」——这时候回一句「没有在跑的」
            # 等于让人再问一遍。所以直接把最近结束的那条展开给他。
            def _end_ts(j):
                last = j.get("last") or {}
                return float(j.get("ended") or last.get("ts") or 0)

            recent = max(done, key=_end_ts)
            jid = str(recent.get("id"))
            head_note = (f"现在没有在跑的了，最近跑完的是 {jid}"
                         f"（{_hms(max(0, time.time() - _end_ts(recent)))}前）。")

    job = next((j for j in items if str(j.get("id")) == jid), None)
    if not job:
        have = "、".join(str(j.get("id")) for j in items) or "（没有）"
        return f"没有 {jid} 这个任务。现有的：{have}"

    state = str(job.get("state") or "")
    if job.get("kind") != "run":
        return f"{jid} 不是后台命令，是{jobs.describe(job)}。job_tail 只用于 job_run 起的那类。"
    if state == "lost":
        return (f"{jid}：程序重启前就在跑，退出码和结尾输出没接住。\n"
                f"只能翻日志看它跑到哪儿了：{job.get('log')}")

    # 已经跑了多久：在跑的从开始算到现在，跑完的直接用落账的秒数
    spent = ""
    if state == "running" and job.get("started"):
        secs = max(0.0, time.time() - float(job["started"]))
        spent = f"已跑 {_hms(secs)}"
    elif state == "pending":
        spent = "还没起跑"
    elif job.get("seconds") is not None:
        spent = f"跑了 {job.get('seconds')} 秒"

    # 头部别把状态说两遍：describe 里已经带「（在跑）」，这里只用它的名字那部分
    title = str(job.get("title") or "后台命令")
    cmd_brief = " ".join(str(job.get("cmd") or "").split())
    if len(cmd_brief) > 70:
        cmd_brief = cmd_brief[:67] + "…"

    facts = []
    if spent:
        facts.append(spent)
    code = job.get("code")
    if state in ("done", "failed") and code is not None:
        facts.append(f"退出码 {code}")
        try:
            from ... import install
            cmd_s = str(job.get("cmd") or "")
            facts.append(install.explain(int(code), install.kind_of(cmd_s)))
        except Exception:                                # noqa: BLE001
            pass

    log = job.get("log") or ""
    body = jobs.tail(log, max(n * 4, 200))               # 多读一点给抓进度用
    prog = jobs.peek_progress(body)
    prog_line = ""
    if prog:
        if "pct" in prog:
            prog_line = f"进度线索：日志里最后看到 {prog['src']}（抄日志的，不一定准）"
        else:
            prog_line = (f"进度线索：日志里最后看到 {prog['src']}"
                         f"（第 {prog['i']}/{prog['n']} 个，抄日志的，不一定准）")

    rows = [ln for ln in (body or "").splitlines() if ln.strip()]
    tail_rows = rows[-n:] if rows else []
    out = []
    if head_note:
        out.append(head_note)
    out.append(f"[{jid} {_state_word(state)}] {title}")
    out.append(f"命令：{cmd_brief}")
    if facts:
        out.append(" · ".join(facts))
    # 失败了先说「从哪儿开始坏的」：真正的 ERROR 常夹在几千行中间，
    # 只给末尾 12 行等于让人往回扒。没找到就明说没找到，不硬凑一行。
    if state == "failed":
        try:
            out.append(jobs.explain_error(jobs.scan_error(log)))
        except Exception:                                # noqa: BLE001
            pass
    if prog_line:
        out.append(prog_line)
    if tail_rows:
        out.append(f"--- 日志最后 {len(tail_rows)} 行（{log}）---")
        out.extend(tail_rows)
    else:
        out.append(f"日志还是空的（{log}），可能刚开始跑。")
    if job.get("verify"):
        out.append(f"跑完还要核：{job.get('verify')}")
    return "\n".join(out)


def _state_word(state: str) -> str:
    return {"pending": "还没起跑", "running": "在跑", "done": "跑完了",
            "failed": "跑失败了", "lost": "没接住"}.get(state, "状态不明")


def _hms(secs: float) -> str:
    """秒数说成人话：85 秒说「1 分 25 秒」，别让人自己换算。"""
    s = int(max(0, secs))
    if s < 60:
        return f"{s} 秒"
    m, s = divmod(s, 60)
    if m < 60:
        return f"{m} 分 {s} 秒"
    h, m = divmod(m, 60)
    return f"{h} 小时 {m} 分"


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
        return ("现在没有后台任务。定时跑流程用 job_flow，盯梢用 job_watch，"
                "等事件再跑用 job_wait，后台跑命令用 job_run。")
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
