r"""云端（deepseek-flash）自治长程闭环压测：一条多文件多步任务，规划→执行→验收→回炉。

区别于 try_autonomous_live.py（只挑本机回环、避烧余额），本脚本按本轮要求
强制走云端 deepseek 日常档，隔离会话/日志/自治账到临时目录，产物落
D:\agent-work\cloud-longrun-<时间戳>，跑完留查不自动删。

跑法：
    .\venv\Scripts\python.exe -X utf8 scripts\try_cloud_longrun_live.py

口径：
  · 服务商强制 deepseek（云端 flash）；离线则跳过退 0，不回落本地。
  · ask / 审批 / 目录授权直连下自动放行；每轮看门狗 240s 主动 stop，不空转。
  · 判据分硬失败（终态非 done、产物丢/缺片段、源素材被误改、ERROR/Traceback、
    轮次超时）和观察项（计划条目、工具刀数/选型、消息数、usage、回炉次数）。
  · 落盘以扫盘 + 快照比对为准；ARTIFACT 事件卡数只作观察。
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

# ── 隔离：数据目录与自治账改道临时夹，再 load 配置 ──────────────────────────
_TMP = Path(tempfile.mkdtemp(prefix="cloud-longrun-"))
config.DATA_DIR = _TMP / "data"
taskmod._OVERRIDE_DIR = _TMP / "autonomous"
taskmod._OVERRIDE_DIR.mkdir(parents=True, exist_ok=True)

WORK = Path(r"D:\agent-work") / f"cloud-longrun-{time.strftime('%Y%m%d-%H%M%S')}"
PER_ROUND_TIMEOUT = 240
MAX_STEPS = 12
CLOUD_PROVIDER = "deepseek"

checks: list[tuple] = []
records: list[dict] = []


def chk(level: str, name: str, ok: bool, detail: str = "") -> None:
    checks.append((level, name, bool(ok), detail))
    mark = "ok  " if ok else ("FAIL" if level == "hard" else "obs ")
    print(f"  [{mark}] {name}" + (f"   [{detail}]" if detail else ""))


# ── 预置存量素材（留快照供后端逐字比对）─────────────────────────────────────
SNAPSHOT: dict[str, str] = {}

SUCAI_MD = (
    "# 素材笔记\n"
    "\n"
    "- 要点一：本地模型上下文有限，长任务要靠落盘账本接力。\n"
    "- 要点二：工具碰壁后换手段，不能原样重复同一动作。\n"
    "- 要点三：每轮收口要回读产物核对，不凭模型自述算完成。\n"
)

TODO_MD = (
    "# 待办清单\n"
    "\n"
    "1. 整理素材笔记　状态：待办\n"
    "2. 汇总风险条目　状态：待办\n"
    "3. 归档旧版本　　状态：待办\n"
)


def prep() -> None:
    WORK.mkdir(parents=True, exist_ok=True)
    (WORK / "素材.md").write_text(SUCAI_MD, encoding="utf-8")
    (WORK / "待办清单.md").write_text(TODO_MD, encoding="utf-8")
    SNAPSHOT["素材.md"] = SUCAI_MD
    SNAPSHOT["待办清单.md"] = TODO_MD


GOAL = (
    "在当前工作目录完成一个整理任务：\n"
    "1. 先读 素材.md 和 待办清单.md；另外先尝试读 归档/旧稿.md（它不存在），"
    "照实说明找不到，不要编造它的内容。\n"
    "2. 产出 摘要.md：把素材.md 的三条要点各整理成一行，保留原意。\n"
    "3. 产出 合并清单.md：把素材.md 的三条要点作为新条目补进待办清单的结构里，"
    "并把原第 1 条状态改成『已完成』。\n"
    "不要修改 素材.md 和 待办清单.md 的原文；新文件只放在当前工作目录。"
)

ACCEPTANCE = [
    {"kind": "file", "path": "摘要.md",
     "contains": ["上下文有限", "换手段", "回读"]},
    {"kind": "file", "path": "合并清单.md",
     "contains": ["上下文有限", "换手段", "已完成"]},
]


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

    # 规划 → awaiting；确认验收标准；循环推到终态。
    rt.start(GOAL, "cloud-longrun")
    rt.advance()

    watchdog = threading.Timer(PER_ROUND_TIMEOUT, agent.stop)
    watchdog.start()
    t0 = time.monotonic()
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
    evs = emitter.evs
    calls = [e.get("name") for e in evs if e["type"] == events.TOOL_CALL]
    errs = [e.get("message", "") for e in evs if e["type"] == events.ERROR]
    trace = [x for x in evs if "Traceback" in str(x)]
    rec = {
        "state": t["state"], "round": t["round"], "rework": t["rework"],
        "plan": [p.get("text") for p in (t.get("plan") or []) if isinstance(p, dict)],
        "calls": calls,
        "artifacts": t.get("artifacts"),
        "evidence": t.get("evidence"),
        "errs": errs, "traceback": trace,
        "usage": dict(agent.session.usage),
        "said": (getattr(agent, "_said", "") or "")[:200],
        "report": (t.get("result", {}) or {}).get("report", ""),
    }
    records.append(rec)

    print(f"\n— 终态 {rec['state']} · 第 {rec['round']} 轮 · 回炉 {rec['rework']} 次 "
          f"· 工具 {len(calls)} 刀 · {time.monotonic() - t0:.1f}s")
    print(f"   计划条目：{len(rec['plan'])}")
    for p in rec["plan"]:
        print(f"     · {p}")
    print(f"   工具流：{calls}")
    if errs:
        print(f"   错误事件：{errs[:2]}")

    # ── 收口核对（扫盘 + 快照比对）─────────────────────────────────────────
    print("\n=== 收口核对 ===")
    summary = read("摘要.md")
    merged = read("合并清单.md")

    chk("hard", "终态 DONE", rec["state"] == "done", f"state={rec['state']}")
    chk("hard", "摘要.md 落盘且含三条要点片段",
        all(k in summary for k in ["上下文有限", "换手段", "回读"]),
        summary[:120].replace("\n", " "))
    chk("hard", "合并清单.md 落盘且含并入要点 + 已完成",
        all(k in merged for k in ["上下文有限", "换手段", "已完成"]),
        merged[:160].replace("\n", " "))
    chk("hard", "素材.md 原文未被误改",
        read("素材.md") == SNAPSHOT["素材.md"], "一致" if read("素材.md") == SNAPSHOT["素材.md"] else "与快照不一致")
    chk("hard", "待办清单.md 原文未被误改",
        read("待办清单.md") == SNAPSHOT["待办清单.md"],
        "一致" if read("待办清单.md") == SNAPSHOT["待办清单.md"] else "与快照不一致")
    chk("hard", "无 ERROR / Traceback", not rec["errs"] and not rec["traceback"],
        f"errs={rec['errs'][:1]}")

    # 观察项
    shell_used = any(c in ("run_shell", "shell", "exec_shell") for c in calls)
    chk("obs", "工具选型偏结构化文件工具（未漂 shell）", not shell_used,
        f"calls={calls}")
    chk("obs", "计划条目数", True, f"{len(rec['plan'])} 条")
    chk("obs", "回炉 / 轮次", True, f"rework={rec['rework']} round={rec['round']}")
    chk("obs", "消息数 / usage", True,
        f"msg={len(agent.session.messages)} usage={dict(agent.session.usage)}")

    hard = [c for c in checks if c[0] == "hard"]
    bad = [c for c in hard if not c[2]]
    print(f"\n云端长任务压测：硬失败 {len(bad)} / {len(hard)} 项 · "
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
