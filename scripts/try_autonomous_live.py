r"""自治长程任务真机稳定性验收：一次通过闭环 / 回炉闭环 / 跨实例中断恢复。

代码层的回炉、恢复、坏账兜底已被无头测试覆盖；这段只验真模型跑出来的端到端
闭环：执行 → （失败则回炉）→ 重验收 → DONE，以及中断后换实例按账恢复续跑。

跑法：
    .\venv\Scripts\python.exe -X utf8 scripts\try_autonomous_live.py

口径：
  · 只用当前配置在线的本机服务商，不碰云端余额；离线则跳过、退 0。
  · 会话 / 日志 / 自治账落临时目录，跑完连目录一起清；产物落
    D:\agent-work\auto-stability-<时间戳>，留着复查，脚本不自动删。
  · ask / 审批 / 目录授权在直连下自动放行；每轮看门狗超时主动 stop，不空转。
  · 判据分硬失败（终态 FAILED/BLOCKED、产物丢/空、验收证据缺、Traceback/ERROR、
    轮次超时、恢复抛异常）和观察项（耗时、工具刀数、消息、token、RSS、回炉次数、
    计划条目数）。观察项只记趋势，不一刀切红。
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import config, events, tools  # noqa: E402
from core.autonomous import task as taskmod  # noqa: E402
from core.autonomous.runtime import Runtime  # noqa: E402

# ── 隔离：先把数据目录与自治账改道临时夹，再 load 配置 ──
_TMP = Path(tempfile.mkdtemp(prefix="auto-stab-"))
config.DATA_DIR = _TMP / "data"
taskmod._OVERRIDE_DIR = _TMP / "autonomous"
taskmod._OVERRIDE_DIR.mkdir(parents=True, exist_ok=True)

WORK = Path(r"D:\agent-work") / f"auto-stability-{time.strftime('%Y%m%d-%H%M%S')}"
PER_ROUND_TIMEOUT = 300          # 单轮秒数上限：超时主动 stop，不空转
MAX_STEPS = 16

checks: list[tuple] = []
records: list[dict] = []


def chk(level: str, name: str, ok: bool, detail: str = "") -> None:
    checks.append((level, name, bool(ok), detail))
    mark = "ok  " if ok else ("FAIL" if level == "hard" else "obs ")
    print(f"  [{mark}] {name}" + (f"   [{detail}]" if detail else ""))


def _is_local(url: str) -> bool:
    u = (url or "").lower()
    return u.startswith("http://127.0.0.1") or u.startswith("http://localhost")


def pick_online_provider(cfg: dict) -> str | None:
    """挑一个在线的**本机回环**服务商；云端不参与，避免烧线上余额。

    先试当前配置，离线再遍历其余本机 providers。都离线返回 None。
    """
    names = [cfg.get("provider") or "local"]
    names += [n for n in (cfg.get("providers") or {}) if n not in names]
    for name in names:
        p = (cfg.get("providers") or {}).get(name) or {}
        url = (p.get("base_url") or "").rstrip("/") + "/models"
        if not _is_local(url):
            continue
        key = p.get("api_key") or "sk-local"
        try:
            req = urllib.request.Request(url, headers={"Authorization": f"Bearer {key}"})
            with urllib.request.urlopen(req, timeout=3) as r:
                r.read()
            cfg["provider"] = name
            print(f"选用服务商：{p.get('label', name)}（{url}）")
            return name
        except Exception as e:  # noqa: BLE001
            print(f"  离线：{p.get('label', name)}（{url}）— {type(e).__name__}")
    return None


class Emitter:
    """收事件流水；直连没人点，ask 选首选、审批/授权一律放行。"""

    def __init__(self, agent):
        self.evs: list[dict] = []
        self.agent = agent

    def __call__(self, ev: dict) -> None:
        self.evs.append(ev)
        t = ev.get("type")
        if t == events.QUESTION:
            opts = ev.get("options") or []
            first = opts[0] if opts else {}
            label = first.get("label", "") if isinstance(first, dict) else str(first)
            self.agent.resolve_answer(ev.get("call_id", ""), [label])
        elif t == events.APPROVAL:
            self.agent.resolve_approval(ev.get("call_id", ""), True)
        elif t == events.GRANT:
            self.agent.resolve_grant(ev.get("call_id", ""), True)


def make_agent(cfg: dict, emitter: Emitter | None = None) -> object:
    from core.agent import Agent
    return Agent(cfg, emitter.__call__ if emitter else None)


def _wire(agent, rt: Runtime) -> Emitter:
    """挂事件回调解发：agent 内部事件走 agent.emit，自治阶段事件走 rt.emit。

    必须在第一次 advance() 之前挂——规划轮 run() 一开头就发 STATUS 事件，
    晚挂则 agent.emit 还是 None，首个事件即崩、被运行时吞成 FAILED。
    """
    emitter = Emitter(agent)
    agent.emit = emitter.__call__
    rt.emit = emitter.__call__
    return emitter


def _drive(agent, rt: Runtime, acceptance: list[dict], tag: str) -> dict:
    """从 AWAITING 之后循环推进到终态；返回回收账快照。"""
    emitter = _wire(agent, rt)

    while True:
        t = rt.task
        if t["state"] in taskmod.TERMINAL:
            break
        if t["state"] == taskmod.AWAITING:
            rt.confirm_acceptance(acceptance)
            continue
        watchdog = threading.Timer(PER_ROUND_TIMEOUT, agent.stop)
        watchdog.start()
        t0 = time.monotonic()
        timed_out = False
        try:
            rt.advance()
        finally:
            watchdog.cancel()
            timed_out = time.monotonic() - t0 > PER_ROUND_TIMEOUT
        if timed_out:
            chk("hard", f"[{tag}] 单轮未超时", False, f"超过 {PER_ROUND_TIMEOUT}s")
            break

    return _snapshot(agent, rt, emitter.evs, tag)


def _snapshot(agent, rt: Runtime, evs: list[dict], tag: str) -> dict:
    t = rt.task
    errs = [e.get("message", "") for e in evs if e.get("type") == events.ERROR]
    trace = [x for x in evs if "Traceback" in str(x)]
    calls = [e.get("name") for e in evs if e.get("type") == events.TOOL_CALL]
    evidence = t.get("evidence") or []
    rec = {
        "tag": tag,
        "state": t["state"],
        "round": t["round"],
        "rework": t["rework"],
        "artifacts": t.get("artifacts"),
        "evidence": evidence,
        "plan": [p.get("text") for p in (t.get("plan") or []) if isinstance(p, dict)],
        "errs": errs,
        "traceback": trace,
        "calls": calls,
        "said": (getattr(agent, "_said", "") or "")[:200],
        "usage": dict(agent.session.usage),
        "report": (t.get("result", {}) or {}).get("report", ""),
    }
    records.append(rec)
    return rec


def _file_exists_nonempty(name: str) -> Path | None:
    for d in (WORK, config.DATA_DIR / "artifacts"):
        if d.exists():
            p = d / name
            if p.is_file() and p.stat().st_size > 0:
                return p
    return None


def main() -> int:
    cfg = config.load()
    # 可用 AGENT_PROVIDER=strata 临时切服务商，不改 config.json。
    prov = os.environ.get("AGENT_PROVIDER", "").strip()
    if prov:
        cfg["provider"] = prov
    cfg["work_dir"] = str(WORK)
    cfg["ask_timeout"] = 20
    cfg["max_steps"] = MAX_STEPS
    cfg["access"] = "full"

    print(f"工作夹 {WORK}")
    if pick_online_provider(cfg) is None:
        shutil.rmtree(_TMP, ignore_errors=True)
        return 0

    WORK.mkdir(parents=True, exist_ok=True)
    tools.configure(cfg)
    tools.load_all()

    # ── 用例 A：一次通过闭环 ──────────────────────────────────────────
    print("\n== A · 一次通过闭环 ==")
    agent_a = make_agent(cfg)
    rt_a = Runtime(agent_a, emit=None, work_dir=str(WORK))
    _wire(agent_a, rt_a)
    rt_a.start("在当前工作目录写一份 auto-A.md，标题为『自治稳定性-A』，"
               "正文用一句话说明这个自治任务的目标。", "stab-a")
    rt_a.advance()  # planning → awaiting
    acc_a = [{"kind": "file", "path": "auto-A.md", "contains": ["自治稳定性-A"]}]
    rec_a = _drive(agent_a, rt_a, acc_a, "A")

    # ── 用例 B：回炉闭环（首版若缺片段应触发一次回炉，补全后再验收 DONE）──
    print("\n== B · 回炉闭环 ==")
    agent_b = make_agent(cfg)
    rt_b = Runtime(agent_b, emit=None, work_dir=str(WORK))
    _wire(agent_b, rt_b)
    rt_b.start("在当前工作目录写一份 auto-B.md，标题为『自治稳定性-B』，"
               "正文分三条要点，分别讲：内存、重试、验收。", "stab-b")
    rt_b.advance()
    acc_b = [{"kind": "file", "path": "auto-B.md",
              "contains": ["自治稳定性-B", "内存", "重试", "验收"]}]
    rec_b = _drive(agent_b, rt_b, acc_b, "B")

    # ── 用例 C：跨实例中断恢复 ───────────────────────────────────────
    print("\n== C · 中断后换实例按账恢复续跑 ==")
    # seed 段：起任务到 AWAITING 就丢弃实例，不 confirm、不 stop，账留在临时目录。
    agent_c1 = make_agent(cfg)
    rt_c1 = Runtime(agent_c1, emit=None, work_dir=str(WORK))
    _wire(agent_c1, rt_c1)
    rt_c1.start("在当前工作目录写一份 auto-C.md，标题为『自治稳定性-C』，"
                "正文写一句交付说明。", "stab-c")
    rt_c1.advance()  # planning → awaiting
    tid = rt_c1.task["id"]
    print(f"  seed 段落账 {tid}（{rt_c1.task['state']}），丢弃实例模拟中断")
    del agent_c1, rt_c1

    # resume 段：新实例按账 load，确认验收标准后续跑到终态。
    load_ok = True
    load_err = ""
    agent_c2 = make_agent(cfg)
    rt_c2 = Runtime(agent_c2, emit=None, work_dir=str(WORK))
    _wire(agent_c2, rt_c2)
    try:
        rt_c2.load(tid)
        resume_check = rt_c2.resume_check
    except Exception as e:  # noqa: BLE001
        load_ok, load_err = False, f"{type(e).__name__}: {e}"
        resume_check = {"present": [], "missing": []}
    if load_ok:
        acc_c = [{"kind": "file", "path": "auto-C.md", "contains": ["自治稳定性-C"]}]
        rec_c = _drive(agent_c2, rt_c2, acc_c, "C")
    else:
        rec_c = {"tag": "C", "state": "FAILED", "round": 0, "rework": 0,
                 "artifacts": [], "evidence": [], "plan": [], "errs": [load_err],
                 "traceback": [], "calls": [], "said": "", "usage": {}, "report": ""}
        records.append(rec_c)

    # ── 收口核对 ──────────────────────────────────────────────────────
    print("\n=== 收口核对 ===")
    for name in ("auto-A.md", "auto-B.md", "auto-C.md"):
        p = _file_exists_nonempty(name)
        chk("hard", f"{name} 落盘且非空", p is not None, p.name if p else "没落盘")

    def ev_all_ok(rec: dict) -> bool:
        ev = rec.get("evidence") or []
        return bool(ev) and all(e.get("ok") for e in ev if isinstance(e, dict))

    # A / B 预期 DONE
    for rec, name in ((rec_a, "A"), (rec_b, "B")):
        chk("hard", f"[{name}] 终态 DONE", rec["state"] == "done",
            f"state={rec['state']}")
        chk("hard", f"[{name}] 验收证据齐全且全部通过", ev_all_ok(rec),
            f"evidence={len(rec['evidence'])}")
        chk("hard", f"[{name}] 无 ERROR / Traceback",
            not rec["errs"] and not rec["traceback"],
            f"errs={rec['errs'][:1]}")
        chk("obs", f"[{name}] 回炉次数 / 轮次", True,
            f"rework={rec['rework']} round={rec['round']}")
        chk("obs", f"[{name}] 计划条目", True, f"{len(rec['plan'])} 条")
        chk("obs", f"[{name}] 工具刀数 / 消息", True,
            f"calls={len(rec['calls'])} msg={len(agent_a.session.messages if name == 'A' else agent_b.session.messages)}")

    # C 恢复链路
    chk("hard", "[C] 恢复 load 未抛异常", load_ok, load_err)
    chk("hard", "[C] 恢复后续跑到 DONE", rec_c["state"] == "done",
        f"state={rec_c['state']}")
    chk("hard", "[C] 无 ERROR / Traceback",
        not rec_c["errs"] and not rec_c["traceback"], f"errs={rec_c['errs'][:1]}")
    chk("obs", "[C] 现场核对 present/missing", True,
        f"present={len(resume_check.get('present', []))} "
        f"missing={len(resume_check.get('missing', []))}")

    # ── 汇总 ──────────────────────────────────────────────────────────
    hard = [c for c in checks if c[0] == "hard"]
    bad = [c for c in hard if not c[2]]
    print(f"\n自治稳定性验收：硬失败 {len(bad)} / {len(hard)} 项 · "
          f"观察项 {sum(1 for c in checks if c[0] == 'obs')} 项")
    if bad:
        print("未过：")
        for _, name, _, detail in bad:
            print(f"  ✗ {name}  [{detail}]")

    # 证据落盘：结构化记录供长程验收文档引用。
    report = {"work": str(WORK), "records": records,
              "checks": [{"level": l, "name": n, "ok": o, "detail": d}
                         for l, n, o, d in checks]}
    (WORK / "report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n证据产物目录：{WORK}")

    shutil.rmtree(_TMP, ignore_errors=True)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
