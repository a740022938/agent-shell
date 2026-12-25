r"""自治长程任务异常链路回归：断连 / 护栏触顶 / 产物被删 / 窗口落空。

无头桩覆盖了单条护栏判决与判据异常；这段在 Runtime 端到端链路注入四类真机偶发
异常，验外壳干净复位、不卡死、不假装通过。**不起真模型、不花额度**，桩 agent
对齐 Runtime 实际碰到的接口。

跑法：
    .\venv\Scripts\python.exe -X utf8 scripts\try_autonomy_exception_live.py

口径：
  · 数据目录 / 自治账 / 项目卡改道临时夹，跑完清；证据 report.json 落
    D:\agent-work\auto-exc-<时间戳>，留着复查。
  · 四类用例：
      D 模型断连：run() 抛 ConnectionError → 兜底 FAILED，发 TASK_DONE，不抛穿
      E 空回 / 打转触顶：护栏一轮即拦 → BLOCKED，发 GUARD 事件
      F 产物被删：落盘后外部删掉 → 验收识别缺失、记「文件不存在」，不进 DONE
      G 目标窗口落空：找不到窗口明确返回 None，枚举不抛穿（UWP 抢前台的可注入替身）
  · 硬失败（终态错 / 假装通过 / 异常抛穿 / 收口事件缺）记红；观察项只记趋势。
"""
from __future__ import annotations

import json
import shutil
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import config, events, pending, projects, tools  # noqa: E402
from core.autonomous import guard, task as taskmod         # noqa: E402
from core.autonomous.runtime import Runtime                 # noqa: E402
from core.session import Session                            # noqa: E402

# ── 隔离：先把数据目录、自治账、项目卡改道临时夹，再 load 配置 ──
_TMP = Path(tempfile.mkdtemp(prefix="auto-exc-"))
config.DATA_DIR = _TMP / "data"
taskmod._OVERRIDE_DIR = _TMP / "autonomous"
taskmod._OVERRIDE_DIR.mkdir(parents=True, exist_ok=True)
projects.PATH = _TMP / "projects.md"
pending.PATH = _TMP / "pending.md"

WORK = Path(r"D:\agent-work") / f"auto-exc-{time.strftime('%Y%m%d-%H%M%S')}"

checks: list[tuple] = []
records: list[dict] = []


def chk(level: str, name: str, ok: bool, detail: str = "") -> None:
    checks.append((level, name, bool(ok), detail))
    mark = "ok  " if ok else ("FAIL" if level == "hard" else "obs ")
    print(f"  [{mark}] {name}" + (f"   [{detail}]" if detail else ""))


class StubAgent:
    """对齐 Runtime 接口的桩：行为由属性 / 闭包覆盖，不真调模型。"""

    def __init__(self, said: str = "做完了", artifacts: list | None = None,
                 trace: list | None = None, boom: Exception | None = None):
        self.cfg = {"max_steps": 8, "confirm_danger": True}
        self.session = Session()
        self._said = said
        self._artifacts = artifacts or []
        self._trace = trace or []
        self._plan_turn = False
        self._plan_steps = None
        self.boom = boom
        self.ran = 0

    def add_user(self, text, images=None):
        self.session.add_user(text, images)

    def run(self):
        self.ran += 1
        if self.boom:
            raise self.boom

    def stop(self):
        pass


def _collect():
    evs: list[dict] = []
    return evs, (lambda e: evs.append(e))


def case_disconnect() -> None:
    """D · 模型流中断：run 抛异常，Runtime 兜底 FAILED 并收口，不抛穿到上层。"""
    print("\n== D · 模型断连：run 抛异常 → FAILED 干净复位 ==")
    evs, sink = _collect()
    agent = StubAgent(boom=ConnectionError("peer closed connection"))
    rt = Runtime(agent, emit=sink, work_dir=str(WORK))
    rt.start("断连演练任务", "exc-d")

    raised: Exception | None = None
    try:
        rt.advance()                       # planning 轮 run 抛
    except Exception as e:                # noqa: BLE001
        raised = e

    chk("hard", "断连异常不抛穿到脚本层", raised is None,
        f"{type(raised).__name__}: {raised}" if raised else "")
    chk("hard", "终态 FAILED", rt.task["state"] == taskmod.FAILED,
        f"state={rt.task['state']}")
    chk("hard", "发了 TASK_DONE 收口事件",
        any(e["type"] == events.TASK_DONE for e in evs),
        [e["type"] for e in evs])
    report = (rt.task.get("result", {}) or {}).get("report", "")
    chk("hard", "终态摘要落账", bool(report), f"{len(report)} 字")
    records.append({"case": "D", "state": rt.task["state"],
                    "events": [e["type"] for e in evs], "report": report[:200]})


def case_guard_stall() -> None:
    """E · 空回 / 打转：护栏一轮即拦，BLOCKED 并发 GUARD 事件。"""
    print("\n== E · 空回 / 打转触顶：护栏拦停 → BLOCKED ==")
    evs, sink = _collect()
    agent = StubAgent(said="", artifacts=[], trace=[])   # 空转：无正文、无产物、无工具步
    limits = {"max_empty": 1, "max_stall": 1, "max_rework": 99, "max_stuck": 99,
              "max_seconds": 0, "max_total_steps": 0, "max_tokens": 0}
    rt = Runtime(agent, emit=sink, limits=limits, work_dir=str(WORK))
    rt.start("空转演练", "exc-e")
    rt.advance()                            # planning → awaiting
    rt.confirm_acceptance([{"kind": "file", "path": "nope.md"}])
    rt.advance()                            # running 轮 1（空回转账）
    rt.advance()                            # running 轮 2 → 护栏拦

    chk("hard", "护栏触顶 → BLOCKED", rt.task["state"] == taskmod.BLOCKED,
        f"state={rt.task['state']}")
    guard_ev = [e for e in evs if e["type"] == events.GUARD]
    chk("hard", "发了 GUARD 拦停事件", bool(guard_ev),
        [e.get("kind") for e in guard_ev])
    chk("obs", "护栏归类为空回 / 打转",
        any(e.get("kind") in (guard.EMPTY, guard.STALL) for e in guard_ev),
        [e.get("kind") for e in guard_ev])
    records.append({"case": "E", "state": rt.task["state"],
                    "guard": [e.get("kind") for e in guard_ev]})


def case_artifact_deleted() -> None:
    """F · 产物落盘后被外部删掉：验收识别缺失、记「文件不存在」，不进 DONE。"""
    print("\n== F · 产物被删：验收识别缺失，不假装通过 ==")
    evs, sink = _collect()
    agent = StubAgent()

    rt = Runtime(agent, emit=sink, limits={"max_rework": 1, "max_empty": 99,
                                          "max_stall": 99, "max_stuck": 99},
                 work_dir=str(WORK))
    rt.start("产物删除演练", "exc-f")
    rt.advance()                            # planning → awaiting

    target = Path(rt.task_dir) / "lost.md"

    def _run():
        agent.ran += 1
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("# 临时\n", encoding="utf-8")
        agent._artifacts = [{"path": str(target), "name": "lost.md",
                             "tool": "write_file"}]
    agent.run = _run

    rt.confirm_acceptance([{"kind": "file", "path": str(target), "contains": ["临时"]}])
    rt.advance()                            # running → checking（落盘 + 登记）
    target.unlink(missing_ok=True)          # 外部删掉产物
    rt.advance()                            # checking → 验收判文件不存在

    evidence = rt.task.get("evidence") or []
    all_ok = all(e.get("ok") for e in evidence if isinstance(e, dict))
    chk("hard", "产物被删后验收未过", not all_ok, f"evidence={len(evidence)}")
    chk("hard", "证据记文件不存在",
        any("不存在" in (e.get("evidence") or "") for e in evidence),
        [e.get("evidence") for e in evidence][:1])
    chk("hard", "不进 DONE", rt.task["state"] != taskmod.DONE,
        f"state={rt.task['state']}")
    records.append({"case": "F", "state": rt.task["state"],
                    "evidence": [e.get("evidence") for e in evidence]})


def case_window_missing() -> None:
    """G · 目标窗口落空：找不到明确返回 None，枚举不抛穿（抢前台的可注入替身）。"""
    print("\n== G · 目标窗口落空：找不到窗口明确返回，不抛穿 ==")
    try:
        from core import desktop
        hit = desktop.find_window("__no_such_window_exc_probe__")
        wins = desktop.windows(limit=50)
        chk("hard", "找不到窗口返回 None", hit is None, f"hit={hit}")
        chk("obs", "枚举窗口不抛穿", isinstance(wins, list), f"{len(wins)} 个")
        records.append({"case": "G", "found": None, "windows": len(wins)})
    except Exception as e:                  # noqa: BLE001
        chk("hard", "窗口探测不抛穿", False, f"{type(e).__name__}: {e}")
        records.append({"case": "G", "error": f"{type(e).__name__}: {e}"})


def main() -> int:
    WORK.mkdir(parents=True, exist_ok=True)
    # 桩不强依赖在线服务商；配置加载失败也不拦脚本。work_dir 对齐 WORK，
    # file 判据相对路径才 resolve 到本轮目录，不落到进程 cwd 根。
    try:
        cfg = config.load()
    except Exception:                      # noqa: BLE001
        cfg = {}
    cfg["work_dir"] = str(WORK)
    tools.configure(cfg)

    case_disconnect()
    case_guard_stall()
    case_artifact_deleted()
    case_window_missing()

    hard = [c for c in checks if c[0] == "hard"]
    bad = [c for c in hard if not c[2]]
    print(f"\n自治异常链路回归：硬失败 {len(bad)} / {len(hard)} 项 · "
          f"观察项 {sum(1 for c in checks if c[0] == 'obs')} 项")
    if bad:
        print("未过：")
        for _, name, _, detail in bad:
            print(f"  ✗ {name}  [{detail}]")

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
