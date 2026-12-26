"""后台任务：到点跑流程 / 盯住窗口画面。

两条腿，一个线程：
  flow   到点跑一份存好的流程（daily 每天几点 / every 每几秒 / once 某一次）
  watch  盯着某个窗口的画面，**变了**或者**安静下来了**就通知

「等编译结束」用 settle：画面连续几分钟没变，说明跑完了。
「盯盘」「等下载完」用 change：画面一变就叫，叫完自动停，不会一直骚扰。

任务存 `data/jobs.json`，人可以直接改。跑完通过回调交回界面，界面上插一条提示。

**为什么 watch 不激活窗口**：后台定时去抢前台，用户正在打字会被打断。
所以直接按窗口矩形截图，代价是窗口不能被别的窗口完全挡住——这一点在说明里写清。
"""
from __future__ import annotations

import json
import os
import subprocess
import re
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

from . import config, desktop, execenv, execproc, flows, logging as logmod, probes
from .tools import registry

ROOT = Path(__file__).resolve().parents[1]
# 测试期间（回归脚本设了 AGENT_LOG_DIR）任务账和跑批产物也一起改道，
# 不然跑一趟回归，用户的 data\jobs 里多出几个假任务日志、jobs.json 被重写成空表。
_ENV_DIR = (os.environ.get("AGENT_LOG_DIR") or "").strip()
_STATE = Path(_ENV_DIR) if _ENV_DIR else None
FILE = (_STATE / "jobs.json") if _STATE else (ROOT / "data" / "jobs.json")
LOG_DIR = (_STATE / "jobs") if _STATE else (ROOT / "data" / "jobs")

TICK = 1.0                 # 每秒看一次表
MIN_GAP = 5                # 再急也别快过 5 秒，不然截图都来不及
SIG = 128                  # 画面缩成 128×128 灰度再比
PIX_TOL = 10               # 单个像素灰度差超过 10 才算变了
SAME_RATIO = 0.002         # 变了的像素超过 0.2% 才算「画面变了」
TEXT_KEEP = config.exec_cfg("text_keep", 600)   # 结果只留这么多字给界面看
BG_TIMEOUT = config.exec_cfg("background_timeout", 3600)

# 跑完的任务要「回灌」给模型：界面那条提示只给人看（不进上下文、不烧 token），
# 模型下一轮并不知道它起了的活已经跑完，只能等人再问一句才去 job_tail。
# 所以顺手记一份待播报，Agent 每轮开头取走、拼成一条短消息塞进本次请求。
# 落盘是为了换轮次/重启后还认账；取走即删，模型只看一次，不重复喂。
PENDING_FILE = (_STATE / "jobs_pending.json") if _STATE else (ROOT / "data" / "jobs_pending.json")
PENDING_KEEP = 20          # 攒太多只留最近的，别把上下文撑爆

_lock = threading.Lock()


# ------------------------------------------------------------------ 存取

def load() -> list[dict]:
    if not FILE.exists():
        return []
    try:
        data = json.loads(FILE.read_text(encoding="utf-8"))
    except Exception:                                    # noqa: BLE001
        return []
    return data if isinstance(data, list) else []


def save_all(items: list[dict]) -> None:
    with _lock:
        FILE.parent.mkdir(parents=True, exist_ok=True)
        FILE.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")


# --------------------------------------------------- 待播报：跑完的事给模型看

def _read_pending() -> list[dict]:
    if not PENDING_FILE.exists():
        return []
    try:
        data = json.loads(PENDING_FILE.read_text(encoding="utf-8"))
    except Exception:                                    # noqa: BLE001
        return []
    return data if isinstance(data, list) else []


def push_pending(kind: str, title: str, text: str, jid: str = "") -> None:
    """记一条「跑完了」，等模型下一轮取走。

    只记三类：run（跑完了）/ fail（跑失败了）/ flow（流程跑完了）。
    watch 不记——盯梢本身就是一条通知，再回灌一遍等于同一件事说两遍。
    """
    if kind not in ("run", "fail", "flow"):
        return
    item = {"ts": time.time(), "kind": kind, "id": str(jid or ""),
            "title": str(title or ""), "text": str(text or "")}
    with _lock:
        items = _read_pending()
        items.append(item)
        try:
            PENDING_FILE.parent.mkdir(parents=True, exist_ok=True)
            PENDING_FILE.write_text(
                json.dumps(items[-PENDING_KEEP:], ensure_ascii=False, indent=1),
                encoding="utf-8")
        except Exception:                                # noqa: BLE001
            pass


def take_pending() -> list[dict]:
    """取走待播报并清空（模型只看一次，不重复喂）。"""
    with _lock:
        items = _read_pending()
        try:
            PENDING_FILE.unlink(missing_ok=True)
        except Exception:                                # noqa: BLE001
            pass
    return items


def tail(path, lines: int = 20, max_bytes: int = 65536) -> str:
    """读日志的最后几行，不整份读进来。

    一条压视频或装大软件的日志能有几十 MB，`read_text()` 整份读一次就是几百毫秒
    和一份白占的内存；而人/模型要看的永远只有尾巴。所以从文件末尾往回读一小块。
    """
    p = Path(path) if path else None
    if not p or not p.is_file():
        return ""
    try:
        size = p.stat().st_size
        with open(p, "rb") as fh:
            if size > max_bytes:
                fh.seek(size - max_bytes)
                # 从中间截开的那一行多半是半截，丢掉它，免得报一半的命令或一半的进度
                fh.readline()
            raw = fh.read()
        text = raw.decode("utf-8", "replace")
    except Exception:                                    # noqa: BLE001
        return ""
    rows = text.splitlines()
    return "\n".join(rows[-max(1, int(lines)):])


_PCT = re.compile(r"(\d{1,3}(?:\.\d+)?)\s*%")
_RATIO = re.compile(r"\b(\d{1,6})\s*/\s*(\d{1,6})\b")


def peek_progress(text: str) -> dict:
    """从日志里抓「大概到哪了」。抓不到就返回空 dict——**不猜**。

    为什么敢抓：下载器、编译器、安装器、ffmpeg 都爱打 `42%` 或 `[3/10]`。
    为什么只当线索：日志里的数字可能是任何东西（版本号、端口、毫秒数）。
    所以调用方必须原样标明「这是从日志里抄的，不一定准」，不能算成事实。
    """
    txt = str(text or "")
    pcts = [m for m in _PCT.finditer(txt) if 0 <= float(m.group(1)) <= 100]
    if pcts:
        m = pcts[-1]                       # 取最后一个：日志是往前走的
        return {"pct": float(m.group(1)), "src": m.group(0).strip()}
    ratios = [m for m in _RATIO.finditer(txt) if int(m.group(2)) >= 2
              and int(m.group(1)) <= int(m.group(2))]
    if ratios:
        m = ratios[-1]
        return {"i": int(m.group(1)), "n": int(m.group(2)), "src": m.group(0).strip()}
    return {}


# ---------- 失败时：第一处像错的地方 ----------
# 只认「一眼看就是坏了」的样子。宁可漏，不要乱指——指错一行比不指更坏：
# 人会照着那行去改，改完还是失败，然后开始怀疑整套东西。
_ERR_WORDS = re.compile(
    # 驼峰异常（`ModuleNotFoundError`、`PermissionError`、`IOException`）：贴在类名尾巴上的，
    # 单靠 \berror\b 一个都抓不到（前面是字母，没有词边界）。但**首字母必须大写**——
    # `const isError = true` 里的 `isError` 是变量名，日志里贴代码时极常见，不能当错。
    r"\b[A-Z][A-Za-z0-9_]*(?:Error|Exception)\b"
    # 普通整词，不分大小写；后面紧跟 `-` 或字母的不算——`error-stack-parser` 是 npm 包名，
    # 这种词在 warn / 依赖树里到处都是，认了就是一片假阳性。
    r"|(?i:\b(?:traceback|fatal|failed|failure|panic|denied)\b)"
    r"|(?i:\b(?:error|exception)\b)(?![-\w])"
    r"|错误|失败|异常|无法|不能|被拒绝|拒绝访问|未找到|找不到|不是内部或外部命令"
    r"|没有那个文件|权限不够|不允许"
)
# 「0 errors」「no errors」是在报平安，不能算错
_ERR_SAFE = re.compile(r"(?i)\b0\s*(errors?|failures?)\b|\bno\s+errors?\b|0 个错误")


def scan_error(path, max_bytes: int = 4 * 1024 * 1024) -> dict:
    """在日志里找**第一处**像错的地方，一行一行读，不整份进内存。

    为什么只找第一处：一次编译/安装失败，后面几百行多半是它的连锁反应。
    人要知道的是「从哪儿开始坏的」，不是「有多少行带 error」。

    Traceback 是特例：那行本身什么也没说，有用的是这堆栈的**最后一行**
    （`ModuleNotFoundError: No module named 'foo'`）。所以见到 Traceback 就
    往下找个顶格行交差。
    """
    p = Path(path) if path else None
    if not p or not p.is_file():
        return {}
    seen = 0
    no = 0

    def next_line(fh):
        """读一行，返回 (行号, 原文) 或 None（EOF / 超预算）。"""
        nonlocal seen, no
        raw = fh.readline()
        if not raw:
            return None
        seen += len(raw)
        if seen > max_bytes:
            return None
        no += 1
        return no, raw

    try:
        with open(p, "rb") as fh:
            while True:
                got = next_line(fh)
                if got is None:
                    return {}
                n, raw = got
                s = raw.decode("utf-8", "replace").strip()
                if not s or s.startswith("$ "):     # 命令回显里也可能带 error 字样
                    continue
                if not _ERR_WORDS.search(s) or _ERR_SAFE.search(s):
                    continue
                head = {"line": n, "text": s[:300]}
                if not s.lower().startswith("traceback"):
                    return head
                while True:                        # 翻到异常那一行
                    got = next_line(fh)
                    if got is None:
                        return head
                    n2, raw2 = got
                    s2 = raw2.decode("utf-8", "replace").rstrip("\r\n")
                    if not s2.strip() or s2[:1] in (" ", "\t"):
                        continue               # 空行、栈帧行，跳过
                    return {"line": n2, "text": s2.strip()[:300]}
    except Exception:                               # noqa: BLE001
        return {}
    return {}


def explain_error(hit: dict) -> str:
    """把 scan_error 的结果说成一句人话；没找到就老实说没找到，不编。"""
    if not hit:
        return "日志里没找到像错的行（要是被超时掐断的，就属于这种）"
    return f"第一处像错的地方（第 {hit['line']} 行）：{hit['text']}"


def failure_brief(job: dict, tail_lines: int = 30) -> str:
    """把「这条任务挂了」整理成一段能直接发给模型的话。

    只给**看清这个错需要的东西**：命令、退出码、第一处错行、日志尾。
    不贴整份日志——几千行贴进去既烧上下文，又把关键那几行淹掉。
    每一步由人在失败提示上点一下才发生，不自动发。
    """
    jid = str(job.get("id") or "")
    name = str(job.get("title") or "后台命令")
    cmd = " ".join(str(job.get("cmd") or "").split())
    out = [f"后台任务 {jid}「{name}」跑失败了。", f"命令：{cmd}"]

    code = job.get("code")
    secs = job.get("seconds")
    if code is not None:
        out.append(f"退出码 {code}" + (f"，跑了 {secs} 秒" if secs is not None else ""))
    hit = scan_error(job.get("log"))
    out.append(explain_error(hit))

    body = tail(job.get("log"), max(5, int(tail_lines)))
    if body:
        rows = [ln[:300] for ln in body.splitlines()]
        out.append(f"--- 日志最后 {len(rows)} 行 ---")
        out.extend(rows)
    out.append("")
    out.append("帮我看看是哪出了问题、怎么修。要动文件就直接改，改完再跑一遍验收。")
    return "\n".join(out)


def add(kind: str, **kw) -> dict:
    """加一条任务，next_ts 立刻算好。

    kind:
      flow  到点跑一份存好的流程
      run   后台跑一条命令
      watch 盯画面（旧）或非画面信号，命中只通知
      wait  等一个事件信号，命中后跑绑定的动作（flow / run），一次性

    向后兼容：retries / retry_delay / next / attempt 这些新字段不给就走旧行为——
    不重试、不接力、从零开始。
    """
    if kind not in ("flow", "watch", "run", "wait"):
        raise ValueError(f"不认识的任务类型 {kind}，只有 flow / watch / run / wait")
    items = load()
    n = 1
    while any(j.get("id") == f"j{n}" for j in items):
        n += 1
    job = {"id": f"j{n}", "kind": kind, "enabled": True, "created": time.time()}
    job.update(kw)
    # 重试与接力的默认值：缺省即旧行为（不重试、不接力）
    job.setdefault("retries", 0)
    job.setdefault("retry_delay", 30)
    job.setdefault("next", "")
    job.setdefault("attempt", 0)

    if kind == "flow":
        if not str(job.get("flow") or "").strip():
            raise ValueError("flow 任务要给 flow（流程名）")
        job.setdefault("when", {"type": "once", "ts": time.time() + 30})
    elif kind == "run":
        if not str(job.get("cmd") or "").strip():
            raise ValueError("run 任务要给 cmd（要跑的命令行）")
        job.setdefault("timeout", BG_TIMEOUT)
        job.setdefault("cwd", "")
        job.setdefault("verify", "")
        job["state"] = "pending"
        job["log"] = str(LOG_DIR / f"{job['id']}.log")
    elif kind == "wait":
        cond = job.get("cond") or {}
        if not str(cond.get("type") or "").strip():
            raise ValueError("wait 任务要给 cond（事件条件，见 probes）")
        action = job.get("action") or {}
        if action.get("kind") not in ("flow", "run"):
            raise ValueError("wait 任务要给 action（flow 或 run 动作）")
        job.setdefault("interval", 5)
    else:
        if not str(job.get("window") or "").strip() and not job.get("cond"):
            raise ValueError("watch 任务要给 window（窗口关键词）或 cond（非画面条件）")
        job.setdefault("mode", "change")
        job.setdefault("interval", 2)
        job.setdefault("settle", 3)
    if kind == "run" and not job.get("when"):
        job["next_ts"] = time.time()          # 一次性后台命令：立刻起跑，不等表
    else:
        when = (job.get("when") if kind in ("flow", "run") else
                {"type": "every", "seconds": job.get("interval", 2)})
        job["next_ts"] = next_time(when, time.time()) or (time.time() + MIN_GAP)
    items.append(job)
    save_all(items)
    return job


def patch(job_id: str, **kw) -> dict | None:
    """改一条任务并落盘。后台线程靠它把「跑完了」写回去。"""
    items = load()
    hit = None
    for j in items:
        if j.get("id") == job_id:
            j.update(kw)
            hit = j
    if hit is not None:
        save_all(items)
    return hit


def remove(job_id: str) -> bool:
    items = load()
    keep = [j for j in items if j.get("id") != job_id]
    if len(keep) == len(items):
        return False
    save_all(keep)
    return True


def set_enabled(job_id: str, on: bool) -> bool:
    items = load()
    hit = False
    for j in items:
        if j.get("id") == job_id:
            j["enabled"] = bool(on)
            j["next_ts"] = time.time() + MIN_GAP if on else 0
            hit = True
    if hit:
        save_all(items)
    return hit


def next_time(when: dict, now: float) -> float:
    """下一次该跑的时刻（秒）。算不出来返回 0。"""
    when = when or {}
    t = str(when.get("type") or "")
    if t == "every":
        return now + max(MIN_GAP, float(when.get("seconds") or 60))
    if t == "daily":
        try:
            hh, mm = [int(x) for x in str(when.get("at") or "09:00").split(":")[:2]]
        except Exception:                                # noqa: BLE001
            hh, mm = 9, 0
        hh, mm = max(0, min(23, hh)), max(0, min(59, mm))
        d = datetime.fromtimestamp(now).replace(hour=hh, minute=mm, second=0, microsecond=0)
        if d.timestamp() <= now + 1:
            d += timedelta(days=1)
        return d.timestamp()
    if t == "once":
        return float(when.get("ts") or 0)
    return 0


class _Skip(Exception):
    """内部用：已经知道这条命令跑不了（比如多行代码塞在引号里），
    跳过「起进程」那一步，直接去收尾把原因写回账上。"""


def _as_bat(cmd: str, jid: str) -> tuple[str, str]:
    """命令行里有换行就落地成 .bat 再跑。返回 (实际要执行的命令, 说明)。

    为什么必须这么做：shell=True 是交给 cmd.exe，而 cmd.exe 把一条命令里的换行
    当成「命令分隔符」。`python -c "import time\\nfor i ..."` 这种多行写法会被拆成
    好几条：python 只收到半截代码，退出码 0，什么都没干——账上却写着「跑完了」。
    第一次真机就撞上了：0.1 秒「成功」，日志里只有一行回显。这种假成功比报错更坏，
    因为没人会去看它。
    """
    raw = str(cmd or "")
    if "\n" not in raw and "\r" not in raw:
        return raw, ""
    # 把多行代码塞进引号参数（python -c "…"、pwsh -Command "…"）这种，
    # 落成 bat 也救不了：bat 是逐行读的，引号里的换行照样把一行掰成几行，
    # python 收到半截代码、退出码 0、什么都没干。这种「跑完了」比报错更害人。
    # 所以宁可明确失败，并给出路（先写文件再跑），也不假装成功。
    if re.search(r'(?:^|\s)(?:-c|-Command|-e)\s+"', raw):
        raise ValueError(
            "这条命令把多行代码塞进了引号里（-c \"…\"），cmd.exe 装不下："
            "引号内的换行会被拆断，python 只拿到半截代码，退出码 0、其实什么都没干。\n"
            "要跑多行：先用 write_file 写成 .py（或 .ps1）文件，再 job_run 那个文件。")
    bat = LOG_DIR / f"{jid}.bat"
    bat.parent.mkdir(parents=True, exist_ok=True)
    body = ("@echo off\r\nchcp 65001 >nul\r\n"
            + raw.replace("\r\n", "\n").replace("\n", "\r\n") + "\r\n")
    bat.write_text(body, encoding="utf-8")
    return f'cmd /c "{bat}"', f"（多行命令，已存成 {bat} 再跑）"


_COND_ZH = {
    "window_present": "窗口出现", "window_gone": "窗口消失",
    "proc_present": "进程在跑", "proc_gone": "进程退出",
    "port_open": "端口通了", "port_closed": "端口断开",
    "file_exists": "文件出现", "file_changed": "文件改动",
    "dir_idle": "目录不再增长",
}


def _cond_text(cond: dict) -> str:
    cond = cond or {}
    kind = str(cond.get("type") or "")
    tgt = str(cond.get("target") or cond.get("path") or cond.get("port") or "")
    zh = _COND_ZH.get(kind, kind)
    return f"{zh}「{tgt}」" if tgt else zh


def _tail_extras(job: dict) -> str:
    """重试 / 接力这两条附加说明，拼在描述尾巴上。"""
    bits = []
    if int(job.get("retries") or 0) > 0:
        bits.append(f"失败重试 {int(job['retries'])} 次")
    if str(job.get("next") or "").strip():
        bits.append(f"成了接力 {job['next']}")
    return ("（" + " · ".join(bits) + "）") if bits else ""


def describe(job: dict) -> str:
    """给界面/模型看的一行说明。"""
    kind = job.get("kind")
    if kind == "flow":
        w = job.get("when") or {}
        t = str(w.get("type") or "")
        if t == "every":
            every = int(w.get("seconds") or 0)
            when = f"每 {every} 秒" if every < 120 else f"每 {every // 60} 分钟"
        elif t == "daily":
            when = f"每天 {w.get('at')}"
        elif t == "once":
            when = "一次 @" + datetime.fromtimestamp(float(w.get("ts") or 0)).strftime("%m-%d %H:%M")
        else:
            when = "时间没设对"
        return f"{when} 跑流程「{job.get('flow')}」{_tail_extras(job)}"
    if kind == "run":
        # 名字要在前面：任务是「装 某某」「压 4K」这种，命令一长就全被截掉，
        # 只剩一串路径，界面上根本分不清哪条是哪条。
        name = str(job.get("title") or "后台命令")
        cmd = " ".join(str(job.get("cmd") or "").split())
        cmd = cmd if len(cmd) <= 50 else cmd[:47] + "…"
        state = {"pending": "等着起跑", "running": "在跑",
                 "done": "跑完了", "failed": "跑失败了",
                 "lost": "重启前就在跑，结果没接住"}.get(str(job.get("state") or ""), "状态不明")
        when = job.get("when") or {}
        t = str(when.get("type") or "")
        if t == "daily":
            prefix = f"每天 {when.get('at')} 跑命令"
        elif t == "every":
            every = int(when.get("seconds") or 0)
            prefix = f"每 {every // 60 if every >= 120 else every} {'分钟' if every >= 120 else '秒'}跑命令"
        elif t == "once":
            prefix = "一次跑命令 @" + datetime.fromtimestamp(
                float(when.get("ts") or 0)).strftime("%m-%d %H:%M")
        else:
            prefix = "后台命令"
        return f"{prefix}（{state}）：{name} {cmd}{_tail_extras(job)}"
    if kind == "wait":
        act = job.get("action") or {}
        if act.get("kind") == "flow":
            what = f"跑流程「{act.get('flow')}」"
        else:
            what = "跑后台命令"
        return f"等 {_cond_text(job.get('cond'))}，就{what}（每 {job.get('interval', 5)} 秒看一眼）{_tail_extras(job)}"
    # watch：有 cond 走非画面信号，否则是旧的盯窗口画面
    if job.get("cond"):
        return f"盯 {_cond_text(job.get('cond'))}（每 {job.get('interval')} 秒看一眼）"
    mode = "变了就叫" if job.get("mode") == "change" else f"连续 {job.get('settle')} 次不变就叫"
    return f"盯「{job.get('window')}」{mode}（每 {job.get('interval')} 秒看一眼）"


# ------------------------------------------------------------------ 画面比较

def signature(im, size: int = SIG) -> list:
    """把画面压成 size×size 灰度指纹。

    为什么不用 dHash：dHash 看的是「大体布局」，记事本里多打一行小字，
    布局一点没变——它压根看不见。实测就是「我明明改了画面，后台说没变」。
    逐像素比灰度对「一小块区域出现内容」敏感得多，又不至于被抗锯齿抖动带跑。
    """
    from PIL import Image

    g = im.convert("L").resize((size, size), Image.LANCZOS)
    return list(g.getdata())


def changed_ratio(prev: list, cur: list, tol: int = PIX_TOL) -> float:
    """两张指纹里「明显不同的像素」占多少（0~1）。"""
    if not prev or len(prev) != len(cur):
        return 1.0
    hit = 0
    for a, b in zip(prev, cur):
        if abs(int(a) - int(b)) > tol:
            hit += 1
    return hit / len(cur)


def grab_window(title: str):
    """按窗口矩形截图，不激活（后台抢前台会打断用户）。"""
    d = desktop.find_window(title)
    if not d:
        raise LookupError(f"找不到窗口「{title}」")
    x, y, w, h = desktop._rect(d["hwnd"])
    if w < 40 or h < 30:
        raise LookupError(f"「{d['title']}」太小或最小化了（{w}×{h}）")
    vx, vy, vw, vh = desktop.virtual_screen()
    x1, y1 = max(x, vx), max(y, vy)
    x2, y2 = min(x + w, vx + vw), min(y + h, vy + vh)
    if x2 - x1 < 40 or y2 - y1 < 30:
        raise LookupError(f"「{d['title']}」基本在屏幕外，截不到")
    im, _ox, _oy = desktop.grab((x1, y1, x2 - x1, y2 - y1))
    return im, d["title"]


# ------------------------------------------------------------------ 跑表的线程

class Scheduler:
    """一个后台线程，每秒扫一遍表。on_event(kind, title, text) 交回界面。

    kind: "flow"（流程跑完）/ "watch"（盯的东西有结论）/ "fail"（跑错了）
    """

    def __init__(self, on_event=None):
        self._cb = on_event
        self._stop = threading.Event()
        self._thread = None
        self._state: dict[str, dict] = {}      # job id → {hash, same}
        self._runs: dict[str, threading.Thread] = {}   # job id → 正在跑命令的线程
        self._armed: dict[str, float] = {}     # 接力待启用：job id → 起跑时刻

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="jobs", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _emit(self, kind: str, title: str, text: str, jid: str = "") -> None:
        # 先记待播报：界面那条提示只给人看，模型得靠这条才知道活干完了
        push_pending(kind, title, text, jid)
        try:
            if self._cb:
                self._cb(kind, title, text)
        except Exception:                                # noqa: BLE001
            pass

    def _loop(self) -> None:
        while not self._stop.wait(TICK):
            try:
                self.tick()
            except Exception as e:                       # noqa: BLE001
                logmod.log(f"后台任务出错：{type(e).__name__}: {e}")

    def tick(self) -> None:
        items = load()
        if not items:
            return
        now = time.time()
        dirty = False
        for j in items:
            if not j.get("enabled"):
                continue
            nxt = float(j.get("next_ts") or 0)
            if nxt and now < nxt - 0.2:
                continue
            if j.get("kind") == "flow":
                dirty |= self._run_flow(j, now)
            elif j.get("kind") == "watch":
                dirty |= self._watch(j, now)
            elif j.get("kind") == "run":
                dirty |= self._run_cmd(j, now)
            elif j.get("kind") == "wait":
                dirty |= self._wait(j, now)
        if dirty:
            # 接力待启用的任务，在本轮快照里一并拉起，再随快照落盘
            for x in items:
                if x.get("id") in self._armed:
                    x["enabled"] = True
                    x["next_ts"] = self._armed.pop(x["id"])
            # temp 的任务（面板上点「跑一次」排的）跑完就不留痕，
            # 不然点十次就攒十条「停 · 成」的残行，还得手删
            keep = [j for j in items if not j.get("_gone")]
            for j in keep:
                j.pop("_gone", None)
            save_all(keep)

    def _trigger_next(self, j: dict) -> None:
        """当前任务成了，把接力的下一条拉起来。

        被接力的那条建好时是停用挂起的；这里只启用、排到马上起跑。
        接力只是启动另一条后台任务，不替你给模型发消息（那条分界线见 ask_about_job）。
        """
        nid = str(j.get("next") or "").strip()
        if not nid:
            return
        # 先登记到本轮快照（tick 末尾存盘时一并落下，不被开头快照覆盖）；
        # 同时直接改盘，让立刻下一次扫描也能看到。
        self._armed[nid] = time.time() + MIN_GAP
        items = load()
        for nxt in items:
            if nxt.get("id") == nid:
                nxt["enabled"] = True
                nxt["next_ts"] = self._armed[nid]
                save_all(items)
                logmod.log(f"任务 {j.get('id')} 成了，接力 {nid}")
                return

    def _retry_or_stop(self, j: dict, now: float, ok: bool, out: str) -> bool:
        """动作失败后的重试判定。返回 True 表示这一轮要按「还会再试」留着。

        有额度：attempt 加一、排 retry_delay 后再跑，记 last 但不外送（不吵）；
        没额度：停用，交给调用方 emit fail。
        """
        if ok:
            j["attempt"] = 0
            return False
        attempt = int(j.get("attempt") or 0)
        retries = int(j.get("retries") or 0)
        if attempt < retries:
            j["attempt"] = attempt + 1
            j["enabled"] = True
            j["next_ts"] = now + max(MIN_GAP, int(j.get("retry_delay") or 30))
            j["last"] = {"ts": now, "ok": False,
                         "text": f"第 {attempt + 1} 次没成，{j['next_ts'] - now:.0f} 秒后重试："
                                 + out[:TEXT_KEEP]}
            logmod.log(f"任务 {j.get('id')} 第 {attempt + 1}/{retries} 次失败，待重试")
            return True
        j["attempt"] = attempt
        return False

    def _run_flow(self, j: dict, now: float) -> bool:
        name = j.get("flow") or ""
        title = j.get("title") or f"流程「{name}」"
        try:
            out = flows.run(name, j.get("vars") or {})
            ok = "✗" not in out
        except Exception as e:                           # noqa: BLE001
            out = f"{type(e).__name__}: {e}"
            ok = False
        j["last"] = {"ts": now, "ok": ok, "text": out[:TEXT_KEEP]}
        when = j.get("when") or {}

        if self._retry_or_stop(j, now, ok, out):
            return True          # 还会重试，这轮不外送

        if ok:
            self._trigger_next(j)
        if j.get("temp"):
            j["_gone"] = True          # 面板上点的一次，跑完就别留行
        elif str(when.get("type") or "") == "once":
            j["enabled"] = False       # 定时的一次性任务留着，方便回看结果
        j["next_ts"] = next_time(when, now) if j.get("enabled") else 0
        logmod.log(f"定时流程「{name}」{'OK' if ok else 'FAIL'}")
        self._emit("flow" if ok else "fail", title, out, jid=str(j.get("id") or ""))
        return True

    def _run_cmd(self, j: dict, now: float) -> bool:
        """后台跑一条命令。真正干活在 _do_run 里，这里只负责「起一次、别起第二次」。

        为什么另起线程而不是 tick 里同步等：一条命令可能跑一小时（装软件、训练、
        压视频），tick 被它占住的话，所有定时任务全停摆，界面也会以为任务系统死了。
        """
        jid = j.get("id") or ""
        live = self._runs.get(jid)
        if live is not None and live.is_alive():
            return False
        if j.get("state") == "running":
            # 线程没了但账上写着在跑：这是程序重启前留下的，Popen 已经跟着进程走了，
            # 退出码拿不回来。如实说，别假装还在跑，也别假装成功。
            self._runs.pop(jid, None)
            j["state"] = "lost"
            j["enabled"] = False
            j["next_ts"] = 0
            self._emit("fail", j.get("title") or "后台命令",
                       "这条命令在程序重启前就在跑，退出码和结尾输出没接住。\n"
                       f"要看它到底跑完没有，翻日志：{j.get('log') or '（没记日志路径）'}",
                       jid=jid)
            return True
        if j.get("state") in ("done", "failed"):
            return False
        j["state"] = "running"
        j["started"] = now
        t = threading.Thread(target=self._do_run, args=(jid, dict(j)),
                             name=f"run-{jid}", daemon=True)
        self._runs[jid] = t
        t.start()
        return True

    def _do_run(self, jid: str, j: dict) -> None:
        """跑命令 → 等退出码 → 读日志尾巴 → 校验 → 把结果写回账上并通知界面。"""
        cmd = str(j.get("cmd") or "")
        title = j.get("title") or "后台命令"
        logp = Path(j.get("log") or (LOG_DIR / f"{jid}.log"))
        timeout = max(1, int(j.get("timeout") or BG_TIMEOUT))
        code, err = None, ""
        t0 = time.time()
        raw_cmd = cmd
        # cwd 起前过目录围栏：越界不起进程，按失败写账（对齐 exec_once 回包口径）。
        cwd_arg = str(j.get("cwd") or "").strip()
        if cwd_arg and not registry.is_inside(cwd_arg):
            code, err = -1, (f"目录越界：{cwd_arg} 不在工作目录或已授权目录内"
                             "（要放行请到 设置→额外目录）")
        try:
            cmd, bat_note = _as_bat(cmd, jid)
        except ValueError as e:
            # 这条命令根本没法按原样跑（多行代码塞引号里）。不跑，直接拿它当失败结论，
            # 并且要说的是「怎么改」，不是「出异常了」。
            cmd, bat_note, err = raw_cmd, "", str(e)
        except Exception as e:                           # noqa: BLE001
            bat_note = f"（多行命令落地失败：{type(e).__name__}: {e}）"

        try:
            logp.parent.mkdir(parents=True, exist_ok=True)
            with open(logp, "wb") as fh:
                fh.write(f"$ {raw_cmd}\n{bat_note}\n".encode("utf-8", "replace"))
                fh.flush()
                if err:
                    raise _Skip()                        # 已经知道跑不了，别再起进程
                env = execenv.child_env()
                p = subprocess.Popen(
                    cmd, shell=True, cwd=(j.get("cwd") or None),
                    stdout=fh, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                    env=env,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                job = execproc.attach_memory_limit(p, execproc.memory_limit_mb())
                try:
                    code = p.wait(timeout=timeout)
                except subprocess.TimeoutExpired:
                    # 超时按进程树杀透：孙进程（命令再拉起的程序）不漏网
                    execproc.kill_tree(p.pid)
                    try:
                        p.wait(timeout=5)
                    except Exception:                    # noqa: BLE001
                        pass
                    err = f"跑超时了（{timeout} 秒），已经掐掉"
                    code = -1
                finally:
                    execproc.close_job(job)
        except _Skip:
            pass
        except FileNotFoundError as e:
            err = f"起不来：{e}"
        except Exception as e:                           # noqa: BLE001
            err = f"{type(e).__name__}: {e}"

        tail_text_ = ""
        try:
            # 只读尾巴：日志可能是几十 MB（装大软件、压视频），整份读进来纯属浪费
            tail_text_ = tail(logp, 200)[-TEXT_KEEP:]
        except Exception:                                # noqa: BLE001
            pass

        ok = (code == 0) and not err
        # 装软件那种「跑完还得看看东西在不在」的活，交给 verify 判；它只能加分不能翻案：
        # 命令本身失败就是失败，命令成功但校验不通过也算失败（装了个假的）。
        check_note = ""
        if ok and str(j.get("verify") or "").strip():
            try:
                from . import install
                good, check_note = install.check(j.get("verify") or "")
                ok = good
            except Exception as e:                       # noqa: BLE001
                check_note = f"装后校验没跑成：{type(e).__name__}: {e}"
                ok = False

        secs = round(time.time() - t0, 1)
        text = err or (tail_text_.strip() or "（命令没说任何话）")
        if check_note:
            text = f"{text}\n\n{check_note}"

        # 失败重试：还有额度就排一次重跑，记 last 但不外送（不吵）；不替你找模型诊断。
        attempt = int(j.get("attempt") or 0)
        retries = int(j.get("retries") or 0)
        if not ok and attempt < retries:
            patch(jid, state="pending", enabled=True,
                  next_ts=time.time() + max(MIN_GAP, int(j.get("retry_delay") or 30)),
                  attempt=attempt + 1, code=code, seconds=secs,
                  last={"ts": time.time(), "ok": False,
                        "text": f"第 {attempt + 1} 次没成，稍后重试：{text[:TEXT_KEEP]}"})
            self._runs.pop(jid, None)
            logmod.log(f"后台命令「{title}」第 {attempt + 1}/{retries} 次失败，待重试")
            return

        if ok:
            j["attempt"] = 0
            self._trigger_next(j)

        when = j.get("when") or {}
        sched = str(when.get("type") or "")
        if when and sched in ("daily", "every"):
            # 定时命令：跑完不销户，重置回 pending 并排下一次（失败也等下一个周期）。
            nxt = next_time(when, time.time())
            patch(jid, state="pending", enabled=True, next_ts=nxt,
                  code=code, seconds=secs, attempt=attempt,
                  last={"ts": time.time(), "ok": ok, "text": text[:TEXT_KEEP]})
        else:
            # 一次性后台命令（或定时的一次性任务）：跑完停用留痕，不再起跑。
            patch(jid, state=("done" if ok else "failed"), enabled=False, next_ts=0,
                  ended=time.time(), code=code, seconds=secs, attempt=attempt,
                  last={"ts": time.time(), "ok": ok, "text": text[:TEXT_KEEP]})
        # 线程跑完了就把登记撤掉：不撤的话每个跑过的任务都留一条死线程在字典里，
        # 跑一天下来几十条，还会让「同 id 再起一次」判成「已经在跑」。
        self._runs.pop(jid, None)
        logmod.log(f"后台命令「{title}」{'OK' if ok else 'FAIL'} code={code} {secs}s")
        self._emit("run" if ok else "fail", title, text[:TEXT_KEEP], jid=jid)

    def _probe(self, j: dict) -> tuple[bool, str]:
        """跑一次非画面探测。返回 (是否命中, 说明)；基线存在 _state 里。"""
        jid = j.get("id") or ""
        st = self._state.setdefault(jid, {})
        baseline = st.get("probe")
        try:
            hit, detail, new_base = probes.evaluate(j.get("cond") or {}, baseline)
        except Exception as e:                           # noqa: BLE001
            return False, f"探测没跑成：{type(e).__name__}: {e}"
        st["probe"] = new_base
        return hit, detail

    def _watch(self, j: dict, now: float) -> bool:
        jid = j.get("id") or ""
        interval = max(MIN_GAP, float(j.get("interval") or 2))
        j["next_ts"] = now + interval

        # 非画面信号：窗口/进程/端口/文件/目录，走 probes 判定，命中即通知并自停
        if j.get("cond"):
            title = j.get("title") or f"盯 {_cond_text(j.get('cond'))}"
            hit, detail = self._probe(j)
            if hit:
                j["enabled"] = False
                j["next_ts"] = 0
                j["last"] = {"ts": now, "ok": True, "text": detail}
                self._emit("watch", title, f"{detail}。盯梢到此结束。")
            return True

        title = j.get("title") or f"盯「{j.get('window')}」"
        try:
            im, real = grab_window(j.get("window") or "")
            sig = signature(im)
        except Exception as e:                           # noqa: BLE001
            # 窗口没了也值得说一句——「等它关掉」本身就是一种等法
            miss = int(j.get("missing") or 0) + 1
            j["missing"] = miss
            if miss >= 3 and j.get("enabled"):
                j["enabled"] = False
                j["next_ts"] = 0
                self._emit("watch", title, f"窗口「{j.get('window')}」不在了（{e}），盯梢停了。")
            return True

        j["missing"] = 0
        st = self._state.setdefault(jid, {"sig": None, "same": 0})
        prev = st.get("sig")
        st["sig"] = sig
        if prev is None:
            st["same"] = 1
            return True

        ratio = changed_ratio(prev, sig)
        changed = ratio >= SAME_RATIO
        st["same"] = 0 if changed else st["same"] + 1

        if j.get("mode") == "change":
            if changed:
                j["enabled"] = False
                j["next_ts"] = 0
                self._emit("watch", title,
                           f"「{real}」的画面变了（{ratio * 100:.1f}% 的像素不一样了）。盯梢到此结束。")
                return True
        else:                                            # settle
            need = max(2, int(j.get("settle") or 3))
            if st["same"] >= need:
                j["enabled"] = False
                j["next_ts"] = 0
                self._emit("watch", title,
                           f"「{real}」已经连续 {st['same']} 次没变化，应该跑完了。")
                return True
        return True

    def _wait(self, j: dict, now: float) -> bool:
        """事件触发：条件命中后跑绑定的动作（flow / run），一次性，跑完结自停。"""
        jid = j.get("id") or ""
        interval = max(MIN_GAP, float(j.get("interval") or 5))
        j["next_ts"] = now + interval
        title = j.get("title") or f"等 {_cond_text(j.get('cond'))}"

        hit, detail = self._probe(j)
        if not hit:
            return True

        # 条件命中：wait 自己停掉，动作交给对应执行路径
        j["enabled"] = False
        j["next_ts"] = 0
        j["last"] = {"ts": now, "ok": True, "text": detail}
        action = j.get("action") or {}

        if action.get("kind") == "flow":
            self._emit("watch", title, f"{detail}，开始跑流程「{action.get('flow')}」。")
            # 直接复用流程执行：把动作包成一条临时 flow 任务交给 _run_flow
            flow_job = {"id": f"{jid}-act", "kind": "flow", "flow": action.get("flow"),
                        "vars": action.get("vars") or {}, "title": title,
                        "when": {"type": "once"}, "temp": True,
                        "retries": j.get("retries", 0), "retry_delay": j.get("retry_delay", 30),
                        "next": j.get("next", ""), "attempt": 0, "enabled": True}
            self._run_flow(flow_job, now)
            return True

        # run 动作：落一条临时 run 任务起跑，跑完按现有 _gone 清理
        act = dict(action)
        act.update({"title": title, "temp": True, "retries": j.get("retries", 0),
                    "retry_delay": j.get("retry_delay", 30), "next": j.get("next", ""),
                    "attempt": 0})
        sub = add("run", **{k: v for k, v in act.items()
                            if k in ("cmd", "cwd", "timeout", "verify", "title", "temp",
                                     "retries", "retry_delay", "next", "attempt")})
        self._emit("watch", title, f"{detail}，已启动后台命令。")
        self._run_cmd(sub, now)
        return True
