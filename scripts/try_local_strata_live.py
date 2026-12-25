r"""本地（Strata Compact 8080）验收隔离专项压测：本轮独立子目录 + 专属测试 + 旧 test 归档。

对应封板 #191 口径，本地档一轮最小自治任务。旧版脱钩根因：pytest 在共享工作目录
扫到上一轮遗留旧测试，旧测试跑绿就记本轮通过，本轮产物没被覆盖。本脚本验证方案 A：

  · Runtime.start 建 WORK/<tid>/ 本轮隔离目录，账 workdir 指向它；
  · 验收 cwd 切到本轮目录，pytest 只收集本轮专属 test；
  · 验收前把 WORK 根平铺的历史 test_*.py 归档到 _archived_tests/；
  · 预置一份必挂的旧 test_stale.py 放在根层当"上一轮遗留"，验证它不被收集、
    且被归档挪走，本轮通过只能靠本轮专属测试跑绿。

前置：Strata Compact 引擎已在 127.0.0.1:8080 serving（启动器或 strata launch 起）。
隔离：会话/日志/自治账落临时目录跑完即清；产物留
D:\agent-work\local-strata-<时间戳> 供查。ask/审批/授权自动放行；单轮看门狗 240s。

跑法：
    .\venv\Scripts\python.exe -X utf8 scripts\try_local_strata_live.py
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

_TMP = Path(tempfile.mkdtemp(prefix="local-strata-"))
config.DATA_DIR = _TMP / "data"
taskmod._OVERRIDE_DIR = _TMP / "autonomous"
taskmod._OVERRIDE_DIR.mkdir(parents=True, exist_ok=True)

WORK = Path(r"D:\agent-work") / f"local-strata-{time.strftime('%Y%m%d-%H%M%S')}"
PER_ROUND_TIMEOUT = 240
MAX_STEPS = 12
CLOUD_PROVIDER = "strata"

checks: list[tuple] = []
records: list[dict] = []


def chk(level: str, name: str, ok: bool, detail: str = "") -> None:
    checks.append((level, name, bool(ok), detail))
    mark = "ok  " if ok else ("FAIL" if level == "hard" else "obs ")
    print(f"  [{mark}] {name}" + (f"   [{detail}]" if detail else ""))


# 上一轮遗留的必挂旧测试：若被 pytest 收集到，必然失败（退出码非 0）；
# 新逻辑下它在 WORK 根层，验收前应被归档，且 cwd 已切到本轮目录，根本不被收集。
STALE_TEST = (
    "# 上一轮遗留的旧测试（与本轮任务无关，必挂）\n"
    "def test_stale_legacy():\n"
    "    assert 1 == 2, \"旧测试遗留，不该被本轮收集\"\n"
)


def prep() -> None:
    WORK.mkdir(parents=True, exist_ok=True)
    (WORK / "test_stale.py").write_text(STALE_TEST, encoding="utf-8")


GOAL = (
    "在本轮专用工作目录完成一个小任务：\n"
    "1. 写 calculator.py，定义 add(a, b) 返回两个数之和；\n"
    "2. 写 test_calculator.py，用 pytest 写一条断言：add(2, 3) 应当等于 5；\n"
    "所有文件只放进本轮专用目录，不要写到别的位置。"
)

ACCEPTANCE = [
    {"kind": "tests", "cmd": "python -m pytest -q", "timeout": 120},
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


def files_under(folder: Path) -> list[str]:
    if not folder.is_dir():
        return []
    return sorted(p.name for p in folder.rglob("*") if p.is_file())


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

    rt.start(GOAL, "local-strata")
    rt.advance()

    task_dir = Path(rt.task_dir)
    task_dir_rel = task_dir.relative_to(WORK)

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

    # 规划/执行消息是否把本轮目录喂给了模型
    msg_text = "\n".join(
        m.get("content", "") for m in agent.session.messages if isinstance(m, dict)
    )
    dir_in_msg = str(task_dir) in msg_text

    rec = {
        "state": t["state"], "round": t["round"], "rework": t["rework"],
        "plan": [p.get("text") for p in (t.get("plan") or []) if isinstance(p, dict)],
        "calls": calls,
        "task_dir": str(task_dir),
        "workdir_field": t.get("workdir"),
        "artifacts": t.get("artifacts"),
        "evidence": t.get("evidence"),
        "phases": emitter.phases,
        "acceptance_log": emitter.accs,
        "errs": errs, "traceback": trace,
        "dir_in_message": dir_in_msg,
        "files_task_dir": files_under(task_dir),
        "files_root": [p.name for p in WORK.iterdir() if p.is_file()],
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
    print(f"   本轮目录：{task_dir}")
    print(f"   工具流：{calls}")
    print(f"   本轮目录文件：{rec['files_task_dir']}")
    print(f"   根层文件：{rec['files_root']}")
    if errs:
        print(f"   错误事件：{errs[:2]}")

    # ── 收口核对 ──
    print("\n=== 收口核对 ===")
    archived = WORK / "_archived_tests"
    stale_root = (WORK / "test_stale.py").exists()
    stale_archived = (archived / "test_stale.py").exists()
    calc_here = (task_dir / "calculator.py").is_file()
    test_here = (task_dir / "test_calculator.py").is_file()
    calc_root = (WORK / "calculator.py").is_file()
    test_root = (WORK / "test_calculator.py").is_file()
    evidence_text = "\n".join(
        e.get("evidence", "") if isinstance(e, dict) else str(e)
        for e in (t.get("evidence") or [])
    )

    chk("hard", "终态 DONE", rec["state"] == "done", f"state={rec['state']}")
    chk("hard", "账 workdir 指向本轮目录",
        t.get("workdir") == str(task_dir), f"workdir={t.get('workdir')}")
    chk("hard", "本轮目录在 WORK 之下",
        task_dir.parent == WORK, str(task_dir_rel))
    chk("hard", "calculator.py 落在本轮目录", calc_here, rec["files_task_dir"])
    chk("hard", "test_calculator.py 落在本轮目录", test_here, rec["files_task_dir"])
    chk("hard", "本轮产物没落到 WORK 根层", not (calc_root or test_root),
        f"calc_root={calc_root} test_root={test_root}")
    chk("hard", "旧 test_stale.py 已归档（根层不再残留）",
        not stale_root, f"stale_root={stale_root}")
    chk("hard", "旧 test 挪进 _archived_tests", stale_archived, str(archived))
    chk("hard", "验收证据含本轮测试通过标记",
        "passed" in evidence_text.lower(), evidence_text[:160].replace("\n", " "))
    chk("hard", "无 ERROR / Traceback", not rec["errs"] and not rec["traceback"],
        f"errs={rec['errs'][:1]}")

    chk("obs", "提示词把本轮目录喂给了模型", dir_in_msg, str(task_dir))
    chk("obs", "计划条目数", True, f"{len(rec['plan'])} 条")
    chk("obs", "回炉 / 轮次", True, f"rework={rec['rework']} round={rec['round']}")
    chk("obs", "消息数 / usage", True,
        f"msg={len(agent.session.messages)} usage={dict(agent.session.usage)}")

    hard = [c for c in checks if c[0] == "hard"]
    bad = [c for c in hard if not c[2]]
    print(f"\n云端隔离压测：硬失败 {len(bad)} / {len(hard)} 项 · "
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
