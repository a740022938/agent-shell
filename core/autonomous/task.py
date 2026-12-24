"""自治长程任务的账目与持久化。

一张任务一个 JSON，落 `data/autonomous/<tid>.json`，不塞进 jobs.json——
后台定时任务是「到点触发」，自治任务是「目标驱动、反复回炉」，两本账混在一起
谁都读不顺。

任务状态机见 `state` 段；本模块只管存、取、列、删，不推进流程。
"""
from __future__ import annotations

import json
import os
import re
import time
import uuid
from pathlib import Path

from .. import config, secret

SUBDIR = "autonomous"
_TID_OK = re.compile(r"^a[0-9A-Za-z][0-9A-Za-z\-]*$")
_OVERRIDE_DIR: Path | None = None   # 测试改道用，正常流程留空

# ── 状态 ──
IDLE = "idle"
PLANNING = "planning"        # 模型出计划、给验收建议
AWAITING = "awaiting"        # 等用户确认验收标准
RUNNING = "running"          # 执行中
CHECKING = "checking"        # 验收中
REWORK = "rework"            # 回炉：材料已喂回，下一轮再跑
DONE = "done"                # 验收通过
BLOCKED = "blocked"          # 护栏 / 死循环 / 空回 / 无可执行判据
STOPPED = "stopped"          # 用户手动停
FAILED = "failed"            # 异常终止

TERMINAL = {DONE, BLOCKED, STOPPED, FAILED}
ACTIVE = {IDLE, PLANNING, AWAITING, RUNNING, CHECKING, REWORK}


def _dir() -> Path:
    if _OVERRIDE_DIR is not None:
        return _OVERRIDE_DIR
    return config.data_dir(SUBDIR)


def path_of(tid: str) -> Path:
    return _dir() / f"{tid}.json"


def valid(tid: str) -> bool:
    return bool(_TID_OK.match((tid or "").strip()))


def new(goal: str, session_id: str = "") -> dict:
    """起一条自治任务账。goal 是人给的目标；验收标准先空着，规划阶段模型建议。"""
    now = time.time()
    return {
        "id": "a" + time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:4],
        "title": (goal or "").strip()[:24] or "自治任务",
        "goal": (goal or "").strip(),
        "session_id": session_id,
        "state": IDLE,
        "plan": [],                 # [{text, state}]
        "acceptance": [],           # [{kind, cmd, cwd, expect, timeout, note}]
        "workdir": "",              # 本轮隔离产物目录（绝对路径）；老账缺省回落工作目录根
        "accepted": False,          # 验收标准是否已被用户确认一次
        "acceptance_issues": [],   # 确认前体检出的判据问题 [{index, kind, msg}]
        "round": 0,                 # 已跑了几轮
        "rework": 0,                # 已回炉几次
        "artifacts": [],            # 产物 [{path, name, tool}]
        "evidence": [],             # 最近一轮验收证据 [{index, ok, evidence, bad}]
        "guard": {
            "started": now,
            "usage_total": 0,
            "steps_total": 0,
            "empty_rounds": 0,
            "stall_rounds": 0,
            "stuck_key": "",
            "stuck_count": 0,
        },
        "result": {"ok": False, "summary": "", "bad": []},
        "created": now,
        "updated": now,
    }


def load(tid: str) -> dict:
    if not valid(tid):
        raise ValueError(f"非法任务 id：{tid}")
    d = json.loads(path_of(tid).read_text(encoding="utf-8"))
    return _normalize(d)


def _normalize(d: dict) -> dict:
    """老结构 / 缺字段兜底，读旧账不至于 KeyError。

    轻量类型收口：已知列表段 / guard / result 写成非列表 / 非 dict 时回落空段，
    避免恢复后运行时迭代 dict 取键字符串、`.get` 抛 AttributeError；不做数据清洗、
    不校验条目内部字段、不改写落盘文件。
    """
    g = new(d.get("goal", ""), d.get("session_id", ""))
    g.update({k: v for k, v in d.items() if k in g})

    list_keys = ("plan", "acceptance", "artifacts", "evidence", "acceptance_issues")
    for k in list_keys:
        if not isinstance(g.get(k), list):
            g[k] = []

    raw_guard = d.get("guard")
    empty_guard = {"started": time.time(), "usage_total": 0,
                   "steps_total": 0, "empty_rounds": 0, "stall_rounds": 0,
                   "stuck_key": "", "stuck_count": 0}
    g["guard"] = {**empty_guard, **(raw_guard if isinstance(raw_guard, dict) else {})}

    raw_result = d.get("result")
    empty_result = {"ok": False, "summary": "", "bad": []}
    g["result"] = {**empty_result, **(raw_result if isinstance(raw_result, dict) else {})}
    if not isinstance(g["result"].get("bad"), list):
        g["result"]["bad"] = []
    # 终态摘要老账兜底：report 缺省 / 非空串回落 summary；summary 做 str 兜底。
    summary = g["result"].get("summary")
    g["result"]["summary"] = summary if isinstance(summary, str) else str(summary or "")
    report = g["result"].get("report")
    if not isinstance(report, str) or not report.strip():
        g["result"]["report"] = g["result"]["summary"]
    return g


def save(task: dict) -> Path:
    task["updated"] = time.time()
    p = path_of(task["id"])
    # 落盘前抹密钥：命令 / 证据里可能贴着路径和 key，文件会被翻出来拷走。
    data = secret.scrub_deep(task, secret.known(config.load()))
    p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return p


def list_meta(limit: int = 200) -> list[dict]:
    """按最近更新倒序：[{id, title, goal, state, round, rework, updated}]。"""
    out = []
    for p in _dir().glob("*.json"):
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except Exception:                    # noqa: BLE001
            continue
        out.append({
            "id": d.get("id") or p.stem,
            "title": d.get("title") or "未命名",
            "goal": d.get("goal") or "",
            "state": d.get("state") or IDLE,
            "round": d.get("round", 0),
            "rework": d.get("rework", 0),
            "updated": d.get("updated") or d.get("created") or 0,
        })
    out.sort(key=lambda x: x["updated"], reverse=True)
    return out[:limit]


def list_active(limit: int = 200) -> list[dict]:
    """未完成（ACTIVE）任务，按最近更新倒序。开机恢复扫描只认这一批。"""
    return [m for m in list_meta(limit=limit) if m["state"] in ACTIVE]


def verify_artifacts(task: dict, work_dir: str = None) -> dict:
    """恢复前核对已登记产物：还在不在、是否为空。只看文件系统，不跑命令。

    返回 `{present: [...], missing: [...]}`；missing 每条带 reason。核对不抛异常——
    对账是保险，不该反过来把恢复流程弄挂。
    """
    base = Path(work_dir or (config.load().get("work_dir")) or Path.cwd())
    present, missing = [], []
    for a in task.get("artifacts") or []:
        if not isinstance(a, dict):
            # 坏账条目（str/None/数字等）：记一条可见缺失，不抛穿恢复流程。
            missing.append({"path": "", "reason": "产物条目格式非法",
                            "raw": str(a)[:80]})
            continue
        raw = (a.get("path") or "").strip()
        if not raw:
            missing.append({**a, "reason": "账上无路径"})
            continue
        p = Path(os.path.expandvars(raw)).expanduser()
        if not p.is_absolute():
            p = base / p
        try:
            p = p.resolve()
        except OSError:
            pass
        try:
            if not p.exists():
                missing.append({**a, "path": str(p), "reason": "文件不存在"})
            elif p.is_file() and p.stat().st_size == 0:
                missing.append({**a, "path": str(p), "reason": "文件为空"})
            else:
                present.append({**a, "path": str(p)})
        except OSError as e:
            missing.append({**a, "path": str(p), "reason": f"读取失败：{e}"})
    return {"present": present, "missing": missing}


def delete(tid: str) -> None:
    try:
        path_of(tid).unlink()
    except FileNotFoundError:
        pass


def patch(task: dict, **kw) -> dict:
    """原地改字段并记时间。嵌套段（guard/result）用整段替换，不做深合并。"""
    for k, v in kw.items():
        task[k] = v
    task["updated"] = time.time()
    return task
