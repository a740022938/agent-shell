"""看门狗真机验证：真实工具表 + 真实 _exec_one，不连模型、不连 MCP。

要证的就三件事：

1. **不误伤**：正常工具连着调几次，看门狗一次都不该拦；
2. **该拦就拦**：一个总失败的工具，参数每次都不一样，到上限后不再执行；
3. **收工有个说法**：拦到第二次记下墙，文案要能和「同一组参数撞墙」分开。

跑法：venv\\Scripts\\python.exe scripts\\try_watchdog.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.agent import Agent            # noqa: E402
from core import events, tools, watchdog  # noqa: E402

PASS = FAIL = 0


def ok(cond, what: str) -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ok   {what}")
    else:
        FAIL += 1
        print(f"  FAIL {what}")


class FakeSession:
    id = "try-dog"

    def __init__(self):
        self.msgs = []

    def add_assistant(self, text, ui=None):
        self.msgs.append({"role": "assistant", "text": text, "ui": ui})

    def add_note(self, text):
        self.msgs.append({"role": "note", "text": text})


def make_agent():
    ag = Agent.__new__(Agent)
    ag.cfg = {"ui": {"thinking": False}}
    ag._fails = {}
    ag._dog = watchdog.Watchdog()
    ag._wall = None
    ag._artifacts = []
    ag._said = ""
    ag._turn_saved = False
    ag._ui_steps = []
    ag._ui_t0 = 0.0
    ag._ui_t1 = 0.0
    ag._ui_reason = 0
    ag.can_see = False
    ag.session = FakeSession()
    ag.events_seen = []
    ag.emit = ag.events_seen.append
    ag._need_confirm = lambda name: False
    ag._emit_artifact = lambda name, args: None
    return ag


def call(name, args=None, cid="c1"):
    return {"id": cid, "function": {"name": name,
                                    "arguments": json.dumps(args or {})}}


def main() -> int:
    from core import config
    cfg = config.load()
    # 真实工作目录是 D:\agent-work，读项目里的 README 会越界；
    # 这里照界面上「额外目录」的做法把项目根加进去，不绕开权限闸门。
    cfg["extra_roots"] = list(cfg.get("extra_roots") or []) + [str(ROOT)]
    tools.configure(cfg)
    tools.load_builtin()          # 工具表是懒加载的，不 load 就是空的
    print(f"工作目录：{tools.WORK_DIR}")
    print(f"工具表：{len(tools.REGISTRY)} 个")
    print(f"看门狗阈值：工具失败 {watchdog.TOOL_LIMIT} 次拦，拦 {watchdog.BLOCK_LIMIT} 次收工")

    with mock.patch("core.agent.journal.clear", lambda sid: None):
        print("\n— 真工具连着跑：一次都不该拦 —")
        ag = make_agent()
        target = ROOT / "README.md"
        ran = 0
        for i in range(4):
            out, _ = ag._exec_one(
                call("read_file", {"path": str(target)}, cid=f"r{i}"), [])
            if out:
                ran += 1
        ok(ran == 4, "四次都真跑到了工具（返回非空）")
        ok(ag._dog.blocks == 0, "看门狗一次没拦")
        ok(ag._dog.fails.get("read_file", 0) == 0, "账是 0：成功就清零")

        print("\n— 不存在的工具：参数每次不同，到上限停 —")
        ag = make_agent()
        blocked = []
        for i in range(watchdog.TOOL_LIMIT + 2):
            out, _ = ag._exec_one(
                call("no_such_tool_xyz", {"i": i}, cid=f"n{i}"), [])
            if "系统拦截" in out:
                blocked.append(i)
        ok(blocked == [watchdog.TOOL_LIMIT, watchdog.TOOL_LIMIT + 1],
           f"第 {watchdog.TOOL_LIMIT}~{watchdog.TOOL_LIMIT + 1} 次被拦，前面照常跑")
        ok(ag._dog.fails["no_such_tool_xyz"] == watchdog.TOOL_LIMIT,
           "账停在阈值上（拦截本身不再加账）")
        ok(ag._wall is not None and ag._wall.get("src") == "dog",
           "拦到第二次记下这面墙，来源标成 dog")

        print("\n— 收工文案 —")
        ag.events_seen.clear()
        ag._wall_stop()
        said = [e for e in ag.events_seen if e.get("type") == events.DELTA]
        text = said[0]["text"] if said else ""
        ok("参数换了、路没换" in text, "说清是同一类错反复")
        ok("no_such_tool_xyz" in text, "点名是哪个工具")
        done = [e for e in ag.events_seen if e.get("type") == events.DONE]
        ok(bool(done) and "看门狗" in (done[0].get("reason") or ""),
           "收工原因写明看门狗")
        rows = [m for m in ag.session.msgs if m["role"] == "assistant"]
        ok(len(rows) == 1 and "停在这里" in rows[0]["text"],
           "这一轮落进会话，翻记录能看见为什么停")

        print("\n— 另一个工具不受牵连 —")
        ag = make_agent()
        with mock.patch("core.agent.tools.call", lambda n, a: "同一条错"):
            for i in range(watchdog.TOOL_LIMIT):
                ag._exec_one(call("broken_a", {"i": i}, cid=f"a{i}"), [])
        out, _ = ag._exec_one(call("read_file", {"path": str(target)}, cid="ok"), [])
        ok("系统拦截" not in out, "broken_a 被记账，没牵连 read_file")

    print(f"\n真机验证 {PASS + FAIL}/{PASS + FAIL}，通过 {PASS}，失败 {FAIL}")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
