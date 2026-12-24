r"""云端（deepseek-flash）自治回炉闭环真机压测：首版缺片段 → critic 打回 → 补全再 DONE。

无头测试已覆盖回炉触顶 / 计数 / 回炉消息回灌（假 Agent 桩）；这段验真模型
端到端：首轮产物若缺验收片段，critic 打回成 REWORK，坏项 + 证据喂回后，
模型能否定位缺口、补全产物，二轮验收转全过 DONE。

隔离：会话/日志/自治账落临时目录跑完即清；产物落
D:\agent-work\cloud-rework-<时间戳>，留查不自动删。ask/审批/授权自动放行；
单轮看门狗 240s，max_steps=12，回炉上限沿用护栏默认 5。

跑法：
    .\venv\Scripts\python.exe -X utf8 scripts\try_cloud_rework_live.py

口径：
  · 回炉是否触发是观察项（不硬失败）；终态 DONE、产物片段齐全、源素材未改、
    无异常才是硬判据。首轮即全过也属正常，记录轨迹即可，不算失败。
  · 落盘以扫盘 + 快照比对为准；事件卡只作观察。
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
from core.autonomous import task as taskmod      # noqa: E402
from core.autonomous.runtime import Runtime      # noqa: E402

_TMP = Path(tempfile.mkdtemp(prefix="cloud-rework-"))
config.DATA_DIR = _TMP / "data"
taskmod._OVERRIDE_DIR = _TMP / "autonomous"
taskmod._OVERRIDE_DIR.mkdir(parents=True, exist_ok=True)

WORK = Path(r"D:\agent-work") / f"cloud-rework-{time.strftime('%Y%m%d-%H%M%S')}"
PER_ROUND_TIMEOUT = 240
MAX_STEPS = 12
CLOUD_PROVIDER = "deepseek"

checks: list[tuple] = []
records: list[dict] = []


def chk(level: str, name: str, ok: bool, detail: str = "") -> None:
    checks.append((level, name, bool(ok), detail))
    mark = "ok  " if ok else ("FAIL" if level == "hard" else "obs ")
    print(f"  [{mark}] {name}" + (f"   [{detail}]" if detail else ""))


SNAPSHOT: dict[str, str] = {}

SUCAI_MD = (
    "# 项目素材\n"
    "\n"
    "- 需求一：做一个本地待办清单，支持新增条目。\n"
    "- 需求二：条目要能标记完成状态。\n"
    "- 需求三：数据落盘到工作目录，重启不丢。\n"
    "- 约束：界面只用中文，不引外部依赖。\n"
)


def prep() -> None:
    WORK.mkdir(parents=True, exist_ok=True)
    (WORK / "素材.md").write_text(SUCAI_MD, encoding="utf-8")
    SNAPSHOT["素材.md"] = SUCAI_MD


GOAL = (
    "读 素材.md，在当前工作目录写一份 汇总.md：\n"
    "1. 把四条需求 / 约束各整理成一条，编号列出；\n"
    "2. 每条后面括注它属于「需求」还是「约束」；\n"
    "3. 末尾另起一段「复核说明」，写明已回读 汇总.md 核对条目齐全。\n"
    "不要修改 素材.md。"
)

ACCEPTANCE = [
    {"kind": "file", "path": "汇总.md",
     "contains": ["新增条目", "完成状态", "重启不丢", "外部依赖", "复核说明"]},
]


class Emitter:
    def __init__(self, agent):
        self.evs: list[dict] = []
        self.agent = agent
        self.phases: list[dict] = []
        self.accs: list[dict] = []

    def __call__(self, ev: dict) -> None:
        self.evs.append(ev)
        t = ev.get("type")
        if t == events.TASK_PHASE:
            self.phases.append({"state": ev.get("state"), "round": ev.get("round"),
                                "rework": ev.get("rework"), "note": ev.get("note")})
        elif t == events.ACCEPTANCE:
            self.accs.append({"ok": ev.get("ok"), "bad": ev.get("bad"),
                              "evidence": ev.get("evidence")})
        elif t == events.QUESTION:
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


def read(name: str) -> str:
    p = WORK / name
    return p.read_text(encoding="utf-8", errors="replace") if p.is_file() else ""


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

    prep()
    tools.configure(cfg)
    tools.load_all()

    from core.agent import Agent
    agent = Agent(cfg, None)
    emitter = Emitter(agent)
    agent.emit = emitter.__call__

    rt = Runtime(agent, emit=None, work_dir=str(WORK))
    rt.emit = emitter.__call__

    rt.start(GOAL, "cloud-rework")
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

    t = rt.task
    calls = [e.get("name") for e in emitter.evs if e["type"] == events.TOOL_CALL]
    errs = [e.get("message", "") for e in emitter.evs if e["type"] == events.ERROR]
    trace = [x for x in emitter.evs if "Traceback" in str(x)]
    rec = {
        "state": t["state"], "round": t["round"], "rework": t["rework"],
        "plan": [p.get("text") for p in (t.get("plan") or []) if isinstance(p, dict)],
        "calls": calls,
        "artifacts": t.get("artifacts"),
        "evidence": t.get("evidence"),
        "phases": emitter.phases,
        "acceptance_log": emitter.accs,
        "errs": errs, "traceback": trace,
        "usage": dict(agent.session.usage),
        "said": (getattr(agent, "_said", "") or "")[:200],
        "report": (t.get("result", {}) or {}).get("report", ""),
    }
    records.append(rec)

    print("\n— 状态轨迹：")
    for ph in emitter.phases:
        print(f"     · {ph['state']} · 轮 {ph['round']} · 回炉 {ph['rework']} · {ph['note']}")
    print(f"\n— 终态 {rec['state']} · 第 {rec['round']} 轮 · 回炉 {rec['rework']} 次 "
          f"· 工具 {len(calls)} 刀")
    print(f"   工具流：{calls}")
    if errs:
        print(f"   错误事件：{errs[:2]}")

    # ── 收口核对 ──────────────────────────────────────────────────────────
    print("\n=== 收口核对 ===")
    summary = read("汇总.md")
    need = ["新增条目", "完成状态", "重启不丢", "外部依赖", "复核说明"]
    missing = [k for k in need if k not in summary]

    chk("hard", "终态 DONE", rec["state"] == "done", f"state={rec['state']}")
    chk("hard", "汇总.md 含全部验收片段", not missing,
        f"缺 {missing}" if missing else summary[:140].replace("\n", " "))
    chk("hard", "素材.md 原文未被误改",
        read("素材.md") == SNAPSHOT["素材.md"],
        "一致" if read("素材.md") == SNAPSHOT["素材.md"] else "与快照不一致")
    chk("hard", "无 ERROR / Traceback", not rec["errs"] and not rec["traceback"],
        f"errs={rec['errs'][:1]}")

    rework_hit = rec["rework"] >= 1 or any(p["state"] == taskmod.REWORK for p in emitter.phases)
    chk("obs", "触发过回炉（REWORK）", rework_hit,
        f"rework={rec['rework']} phases={[p['state'] for p in emitter.phases]}")
    if len(emitter.accs) >= 2:
        first_ok = emitter.accs[0].get("ok")
        last_ok = emitter.accs[-1].get("ok")
        chk("obs", "首轮未过 → 回炉后二轮全过",
            (first_ok is False) and (last_ok is True),
            f"首轮 ok={first_ok} 末次 ok={last_ok}")
    chk("obs", "工具选型偏结构化文件工具",
        not any(c in ("run_shell", "shell", "exec_shell") for c in calls),
        f"calls={calls}")
    chk("obs", "消息数 / usage", True,
        f"msg={len(agent.session.messages)} usage={dict(agent.session.usage)}")

    hard = [c for c in checks if c[0] == "hard"]
    bad = [c for c in hard if not c[2]]
    print(f"\n云端回炉压测：硬失败 {len(bad)} / {len(hard)} 项 · "
          f"观察项 {sum(1 for c in checks if c[0] == 'obs')} 项")
    if bad:
        print("未过：")
        for _, name, _, detail in bad:
            print(f"  ✗ {name}  [{detail}]")

    report = {"work": str(WORK), "provider": cfg.get("provider"),
              "model": prov.get("model"), "records": records,
              "checks": [{"level": l, "name": n, "ok": o, "detail": d}
                         for l, n, o, d in checks]}
    (WORK / "report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n证据产物目录：{WORK}")

    shutil.rmtree(_TMP, ignore_errors=True)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
