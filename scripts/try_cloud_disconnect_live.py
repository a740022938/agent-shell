r"""云端（deepseek-flash）自治断连异常收口真机压测：端点不可达，验干净收口、不卡死、不抛穿。

区别于 try_autonomy_exception_live.py（桩 agent 抛异常、不起真模型），这段走真实
Agent/Client 链路：把服务商端点改到不可达地址，模型请求在 Client 层抛 ModelError，
验自治外壳接住、收口到终态、发结束事件、断因可见，而不是把异常抛穿到脚本层或卡死空转。

真机口径（2026-12-25 摸底，方案 A 适配现状、不改内核）：agent.run() 内层会吞掉模型
请求错误走 _abort 收口（不落 assistant、不销断点账），不向 Runtime 冒泡；Runtime 按
空回转记账 → 验收不过 → 护栏 empty/stall 计数累加 → 触顶 BLOCKED。因此终态是 FAILED
还是 BLOCKED 记为观察项，硬判据只锁收口干净。

跑法：
    .\venv\Scripts\python.exe -X utf8 scripts\try_cloud_disconnect_live.py

口径：
  · 隔离会话/日志/自治账到临时目录跑完即清；产物落 D:\agent-work\cloud-disconnect-<时间戳>，留查。
  · 端点改不可达（127.0.0.1:1 拒绝连接），不探活、不回落本地；不烧云端额度。
  · ask/审批/授权自动放行；单轮看门狗 240s 主动 stop。
  · 硬失败：脚本层抛穿、未进终态、缺 TASK_DONE 收口事件、ERROR 断因事件缺失。
  · 观察项：终态 state、GUARD kind、摘要/报告、轮次/回炉/工具刀、usage、会话断因 note。
"""
from __future__ import annotations

import json
import shutil
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import config, events, tools          # noqa: E402
from core.autonomous import task as taskmod      # noqa: E402
from core.autonomous.runtime import Runtime      # noqa: E402

# ── 隔离：数据目录与自治账改道临时夹，再 load 配置 ──────────────────────────
_TMP = Path(tempfile.mkdtemp(prefix="cloud-disconnect-"))
config.DATA_DIR = _TMP / "data"
taskmod._OVERRIDE_DIR = _TMP / "autonomous"
taskmod._OVERRIDE_DIR.mkdir(parents=True, exist_ok=True)

WORK = Path(r"D:\agent-work") / f"cloud-disconnect-{time.strftime('%Y%m%d-%H%M%S')}"
PER_ROUND_TIMEOUT = 240
CLOUD_PROVIDER = "deepseek"
# 不可达地址：本地回环拒绝连接，Client 层抛连接错误 → ModelError，模拟服务中途断连。
DEAD_ENDPOINT = "http://127.0.0.1:1/v1"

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


GOAL = (
    "在当前工作目录完成一个小整理任务：\n"
    "1. 先读 素材.md；\n"
    "2. 写一份 结论.md，把素材里的要点各整理成一行，保留原意。\n"
    "不要创建别的文件，也不要改动 素材.md。"
)

ACCEPTANCE = [
    {"kind": "file", "path": "结论.md", "contains": ["要点"]},
]

# 快速收口：空回 / 无产物一两轮即拦；其余护栏放宽，避免把断连误判成别的类别。
LIMITS = {
    "max_empty": 1, "max_stall": 1, "max_rework": 99, "max_stuck": 99,
    "max_total_steps": 0, "max_seconds": 0, "max_tokens": 0,
}


def main() -> int:
    cfg = config.load()
    cfg["provider"] = CLOUD_PROVIDER
    cfg["work_dir"] = str(WORK)
    cfg["ask_timeout"] = 20
    cfg["access"] = "full"

    # 断连注入：只改端点，保留真实 api_key（不触发前置缺 key 校验，走真实网络拒绝连接路径）。
    providers = cfg.setdefault("providers", {})
    dead = dict(providers.get(CLOUD_PROVIDER) or {})
    dead["base_url"] = DEAD_ENDPOINT
    providers[CLOUD_PROVIDER] = dead
    cfg["providers"] = providers

    prov = config.active(cfg)
    print(f"服务商 {cfg.get('provider')} / 模型 {prov.get('model')} · 死端点 {DEAD_ENDPOINT}")
    WORK.mkdir(parents=True, exist_ok=True)
    (WORK / "素材.md").write_text(
        "# 素材\n\n- 要点一：断连也要干净收口。\n", encoding="utf-8")

    tools.configure(cfg)
    tools.load_all()

    from core.agent import Agent
    agent = Agent(cfg, None)
    emitter = Emitter(agent)
    agent.emit = emitter.__call__

    rt = Runtime(agent, emit=None, limits=LIMITS, work_dir=str(WORK))
    rt.emit = emitter.__call__

    raised: Exception | None = None
    try:
        rt.start(GOAL, "cloud-disconnect")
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
    traceback = [x for x in evs if "Traceback" in str(x)]
    notes = [m.get("content", "") for m in agent.session.messages
             if m.get("role") == "note"]
    summary = (t.get("result", {}) or {}).get("summary", "")
    report = (t.get("result", {}) or {}).get("report", "")

    rec = {
        "state": t["state"], "round": t["round"], "rework": t["rework"],
        "raised": f"{type(raised).__name__}: {raised}" if raised else "",
        "calls": calls, "errs": errs,
        "guard": [e.get("kind") for e in guard_ev],
        "summary": summary[:200], "report": report[:200],
        "notes": notes[:3], "traceback": traceback,
        "usage": dict(agent.session.usage),
    }
    records.append(rec)

    print(f"\n— 终态 {rec['state']} · 第 {rec['round']} 轮 · 回炉 {rec['rework']} 次 "
          f"· 工具 {len(calls)} 刀")
    if errs:
        print(f"   错误事件：{errs[:2]}")
    if notes:
        print(f"   会话断因 note：{notes[:2]}")

    # ── 硬判据：收口干净（不锁 FAILED/BLOCKED，终态类别记观察项）────────────────
    print("\n=== 收口核对 ===")
    chk("hard", "脚本层未抛穿", raised is None,
        rec["raised"] or "未抛穿")
    chk("hard", "终态落在 TERMINAL", t["state"] in taskmod.TERMINAL,
        f"state={t['state']}")
    chk("hard", "发了 TASK_DONE 收口事件",
        any(e["type"] == events.TASK_DONE for e in evs),
        [e["type"] for e in evs if e["type"] == events.TASK_DONE])
    chk("hard", "ERROR 事件落了断因", bool(errs), f"errs={errs[:1]}")

    # ── 观察项 ──
    chk("obs", "终态类别（FAILED/BLOCKED/STOPPED）", True, f"state={t['state']}")
    chk("obs", "GUARD 拦停类别", True, f"kinds={rec['guard']}")
    chk("obs", "摘要 / 报告落账", bool(summary or report), f"summary={len(summary)} 字")
    chk("obs", "轮次 / 回炉 / 工具刀", True, f"rework={rec['rework']} calls={len(calls)}")
    chk("obs", "usage / 消息数", True,
        f"msg={len(agent.session.messages)} usage={dict(agent.session.usage)}")
    chk("obs", "无 Traceback 事件", not traceback, f"traceback={len(traceback)}")

    hard = [c for c in checks if c[0] == "hard"]
    bad = [c for c in hard if not c[2]]
    print(f"\n云端断连收口压测：硬失败 {len(bad)} / {len(hard)} 项 · "
          f"观察项 {sum(1 for c in checks if c[0] == 'obs')} 项")
    if bad:
        print("未过：")
        for _, name, _, detail in bad:
            print(f"  ✗ {name}  [{detail}]")

    report_out = {"work": str(WORK), "provider": cfg.get("provider"),
                  "endpoint": DEAD_ENDPOINT, "records": records,
                  "checks": [{"level": l, "name": n, "ok": o, "detail": d}
                             for l, n, o, d in checks]}
    (WORK / "report.json").write_text(
        json.dumps(report_out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n证据产物目录：{WORK}")

    shutil.rmtree(_TMP, ignore_errors=True)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
