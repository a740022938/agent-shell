r"""云端（deepseek-flash）自治护栏触顶 BLOCKED 真机压测：回炉到上限被拦，干净收口。

区别于 try_autonomy_exception_live.py（桩 agent 验单条护栏判决），这段走真实
Agent/Client 链路：模型正常动手，但验收判据故意不命中，回炉一次后触顶，验护栏
把任务拦成 BLOCKED、发 GUARD 事件、摘要落拦截原因、发结束事件，而不是无限回炉烧额度。

跑法：
    .\venv\Scripts\python.exe -X utf8 scripts\try_cloud_guard_live.py

口径：
  · 隔离会话/日志/自治账到临时目录跑完即清；产物落 D:\agent-work\cloud-guard-<时间戳>，留查。
  · 真实云端端点，先探活，不通则跳过退 0、不回落本地。
  · 回炉上限压到 1（max_rework=1），其余护栏放宽；ask/审批/授权自动放行；看门狗 240s。
  · 硬失败：终态非 BLOCKED、缺 GUARD 事件、摘要没落拦截原因、缺 TASK_DONE、ERROR/Traceback。
  · 观察项：轮次/回炉/工具刀/选型/计划条目/usage。
"""
from __future__ import annotations

import json
import shutil
import sys
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import config, events, tools          # noqa: E402
from core.autonomous import guard, task as taskmod  # noqa: E402
from core.autonomous.runtime import Runtime      # noqa: E402

# ── 隔离：数据目录与自治账改道临时夹，再 load 配置 ──────────────────────────
_TMP = Path(tempfile.mkdtemp(prefix="cloud-guard-"))
config.DATA_DIR = _TMP / "data"
taskmod._OVERRIDE_DIR = _TMP / "autonomous"
taskmod._OVERRIDE_DIR.mkdir(parents=True, exist_ok=True)

WORK = Path(r"D:\agent-work") / f"cloud-guard-{time.strftime('%Y%m%d-%H%M%S')}"
PER_ROUND_TIMEOUT = 240
MAX_STEPS = 12
CLOUD_PROVIDER = "deepseek"

checks: list[tuple] = []
records: list[dict] = []


def chk(level: str, name: str, ok: bool, detail: str = "") -> None:
    checks.append((level, name, bool(ok), detail))
    mark = "ok  " if ok else ("FAIL" if level == "hard" else "obs ")
    print(f"  [{mark}] {name}" + (f"   [{detail}]" if detail else ""))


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


def probe_online(cfg: dict) -> bool:
    prov = config.active(cfg)
    url = prov["base_url"].rstrip("/") + "/models"
    key = prov.get("api_key") or "sk-local"
    try:
        req = urllib.request.Request(url, headers={"Authorization": f"Bearer {key}"})
        with urllib.request.urlopen(req, timeout=5) as r:
            r.read()
        return True
    except Exception as e:  # noqa: BLE001
        print(f"验收跳过：{prov.get('label')}（{url}）没应答 —— {type(e).__name__}: {str(e)[:100]}")
        return False


# 任务是正常动手的小活；判据故意指向模型不会创建的文件，保证验收不命中、走向回炉触顶。
GOAL = (
    "在当前工作目录写一份 笔记.md：\n"
    "列出三条你认为做本地 Agent 时值得记住的注意事项，每条一行。\n"
    "只写 笔记.md，不要创建别的文件。"
)

# 壳侧验收判据：模型看不到这条，按 笔记.md 不会满足 needle.md 存在性，必不过。
ACCEPTANCE = [
    {"kind": "file", "path": "needle.md", "contains": ["回炉触顶", "护栏"]},
]

# 回炉上限压到 1；空回 / 打转 / 死循环 / 步数 / 时长 / 预算全放宽，确保只由 REWORK 触顶。
LIMITS = {
    "max_rework": 1, "max_empty": 99, "max_stall": 99, "max_stuck": 99,
    "max_total_steps": 0, "max_seconds": 0, "max_tokens": 0,
}


def main() -> int:
    cfg = config.load()
    cfg["provider"] = CLOUD_PROVIDER
    cfg["work_dir"] = str(WORK)
    cfg["ask_timeout"] = 20
    cfg["max_steps"] = MAX_STEPS
    cfg["access"] = "full"

    prov = config.active(cfg)
    print(f"服务商 {cfg.get('provider')} / 模型 {prov.get('model')} · 工作夹 {WORK}")
    if not probe_online(cfg):
        shutil.rmtree(_TMP, ignore_errors=True)
        return 0

    WORK.mkdir(parents=True, exist_ok=True)
    tools.configure(cfg)
    tools.load_all()

    from core.agent import Agent
    agent = Agent(cfg, None)
    emitter = Emitter(agent)
    agent.emit = emitter.__call__

    rt = Runtime(agent, emit=None, limits=LIMITS, work_dir=str(WORK))
    rt.emit = emitter.__call__

    raised: Exception | None = None
    t0 = time.monotonic()
    try:
        rt.start(GOAL, "cloud-guard")
        rt.advance()

        watchdog = threading.Timer(PER_ROUND_TIMEOUT, agent.stop)
        watchdog.start()
        try:
            rt.confirm_acceptance(ACCEPTANCE)
            while rt.task["state"] not in taskmod.TERMINAL:
                wd = threading.Timer(PER_ROUND_TIMEOUT, agent.stop)
                wd.start()
                try:
                    rt.advance()
                finally:
                    wd.cancel()
        finally:
            watchdog.cancel()
    except Exception as e:  # noqa: BLE001  脚本层兜底：任何向上抛穿都要记红
        raised = e

    t = rt.task
    evs = emitter.evs
    calls = [e.get("name") for e in evs if e["type"] == events.TOOL_CALL]
    errs = [e.get("message", "") for e in evs if e["type"] == events.ERROR]
    guard_ev = [e for e in evs if e["type"] == events.GUARD]
    guard_kinds = [e.get("kind") for e in guard_ev]
    traceback = [x for x in evs if "Traceback" in str(x)]
    summary = (t.get("result", {}) or {}).get("summary", "")
    report = (t.get("result", {}) or {}).get("report", "")

    rec = {
        "state": t["state"], "round": t["round"], "rework": t["rework"],
        "raised": f"{type(raised).__name__}: {raised}" if raised else "",
        "calls": calls, "errs": errs, "guard": guard_kinds,
        "summary": summary[:200], "report": report[:200],
        "traceback": traceback, "usage": dict(agent.session.usage),
    }
    records.append(rec)

    print(f"\n— 终态 {rec['state']} · 第 {rec['round']} 轮 · 回炉 {rec['rework']} 次 "
          f"· 工具 {len(calls)} 刀 · {time.monotonic() - t0:.1f}s")
    print(f"   计划条目：{len(t.get('plan') or [])}")
    if errs:
        print(f"   错误事件：{errs[:2]}")

    # ── 硬判据 ──
    print("\n=== 收口核对 ===")
    chk("hard", "脚本层未抛穿", raised is None, rec["raised"] or "未抛穿")
    chk("hard", "终态 BLOCKED", t["state"] == taskmod.BLOCKED, f"state={t['state']}")
    chk("hard", "发了 GUARD 拦停事件", bool(guard_ev), f"kinds={guard_kinds}")
    chk("hard", "护栏类别为回炉触顶", guard.REWORK in guard_kinds,
        f"kinds={guard_kinds}")
    chk("hard", "摘要落了拦截原因", bool(summary.strip()), f"summary={summary[:120]}")
    chk("hard", "发了 TASK_DONE 收口事件",
        any(e["type"] == events.TASK_DONE for e in evs),
        [e["type"] for e in evs if e["type"] == events.TASK_DONE])
    chk("hard", "无 ERROR / Traceback", not errs and not traceback,
        f"errs={errs[:1]}")

    # ── 观察项 ──
    shell_used = any(c in ("run_shell", "shell", "exec_shell") for c in calls)
    chk("obs", "工具选型偏结构化文件工具（未漂 shell）", not shell_used, f"calls={calls}")
    chk("obs", "计划条目数", True, f"{len(t.get('plan') or [])} 条")
    chk("obs", "回炉 / 轮次", True, f"rework={rec['rework']} round={rec['round']}")
    chk("obs", "usage / 消息数", True,
        f"msg={len(agent.session.messages)} usage={dict(agent.session.usage)}")

    hard = [c for c in checks if c[0] == "hard"]
    bad = [c for c in hard if not c[2]]
    print(f"\n云端护栏触顶压测：硬失败 {len(bad)} / {len(hard)} 项 · "
          f"观察项 {sum(1 for c in checks if c[0] == 'obs')} 项")
    if bad:
        print("未过：")
        for _, name, _, detail in bad:
            print(f"  ✗ {name}  [{detail}]")

    report_out = {"work": str(WORK), "provider": cfg.get("provider"),
                  "model": prov.get("model"), "records": records,
                  "checks": [{"level": l, "name": n, "ok": o, "detail": d}
                             for l, n, o, d in checks]}
    (WORK / "report.json").write_text(
        json.dumps(report_out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n证据产物目录：{WORK}")

    shutil.rmtree(_TMP, ignore_errors=True)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
