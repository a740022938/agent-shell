"""A1 异常收尾：模型链路抛错时，照样发 DONE 解锁前端，但保留断点账。

回归要点：
  1. stream 抛错后，事件流里既要有 ERROR，也要有 DONE（前端只认 DONE 解锁，漏了手机端一直卡忙）；
  2. 断点账不能被销掉：出错这一轮下次开机还能接着跑（clear_journal=False）；
  3. 历史里落一条 assistant 收口，别翻旧会话只剩一串工具流水。

跑法：venv\\Scripts\\python.exe tests\\test_error_finish.py
"""
from __future__ import annotations

import copy
import sys
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.agent import Agent        # noqa: E402
from core import config, events, tools, journal   # noqa: E402

PASS = FAIL = 0


def ok(cond, what: str) -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ok   {what}")
    else:
        FAIL += 1
        print(f"  FAIL {what}")


def boom_stream(*_a, **_k):
    raise RuntimeError("模拟链路断流：connection reset")


def main() -> int:
    cfg = config.load()
    cfg["provider"] = "mock"
    cfg.setdefault("providers", {})["mock"] = {
        "label": "mock", "base_url": "http://127.0.0.1:1/v1",
        "model": "mock", "api_key": "x", "temperature": 0.1,
        "request_timeout": 10, "thinking": False,
    }
    cfg["max_steps"] = 4
    tools.configure(cfg)
    tools.load_all()

    evs = []
    cleared = []
    with mock.patch("core.agent.journal.clear", lambda sid: cleared.append(sid)):
        ag = Agent(cfg, evs.append)
        ag.add_user("随便问一句，看看出错怎么收尾")
        ag.client.stream = boom_stream
        ag.run()

    types = [e["type"] for e in evs]
    err = next((e for e in evs if e["type"] == events.ERROR), None)
    done = next((e for e in evs if e["type"] == events.DONE), None)

    print("— 出错照样收尾 —")
    ok(err is not None, "推了 ERROR 事件")
    ok(done is not None, "推了 DONE 事件（前端据此解锁）")
    if err and done:
        ok(types.index(events.ERROR) < types.index(events.DONE),
           "顺序：先 ERROR 后 DONE")
    ok(done is not None and "出错" in (done.get("reason") or ""),
       f"DONE 原因写明出错：{done.get('reason') if done else '无'}")

    print("— 断点账保留 —")
    ok(not cleared, "出错收尾没销断点账（下次开机可接着跑）")

    print("— 历史落一条收口 —")
    # 出错不落 assistant：中途工具往返在断点账里，session 提前补 assistant 会让
    # 断点恢复误判成"已答完"。断因只靠一条 note 留在会话。
    roles = [m.get("role") for m in ag.session.messages]
    assistant = [m for m in ag.session.messages if m.get("role") == "assistant"]
    ok(not assistant, "出错收尾不落 assistant（保断点续跑口径）")
    ok(any(r == "note" for r in roles), "留了一条 note 说明断因")

    print(f"\n{PASS} 通过，{FAIL} 失败")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
