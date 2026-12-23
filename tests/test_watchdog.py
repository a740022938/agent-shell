"""看门狗：参数一直在换、路一直没换，就别再喂步数了。

真实那一刀是这么烧掉的：clean 失败四次，每次换个编号、换个路径写法。
handoff 按 (工具名 + 参数) 计数，参数一变账就清零，每次都被算成"第一次"，
HARD_AT=3 永远够不着，20 步全跑在原地，最后停在"已达步数上限"，
中间一句正经话都没说。

这里验补上的一层：

1. 同一个工具**不管参数怎么变**，失败到 TOOL_LIMIT 就不再执行；
2. 拦到 BLOCK_LIMIT 次收工，复用现成的 _wall_stop；
3. 成功一次就把账清零，不给它"前面失败、后面成功"的假账；
4. 收工文案要分得清是"同一组参数撞同一堵墙"还是"参数换了路没换"。

跑法：venv\\Scripts\\python.exe tests\\test_watchdog.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.agent import Agent        # noqa: E402
from core import events, watchdog   # noqa: E402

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
    id = "test-dog"

    def __init__(self):
        self.msgs = []

    def add_assistant(self, text, ui=None, images=None):
        self.msgs.append({"role": "assistant", "text": text, "ui": ui, "images": images})

    def add_note(self, text):
        self.msgs.append({"role": "note", "text": text})


def make_agent():
    """最小的 Agent 壳：只装 _exec_one / _wall_stop 真正会碰到的那些属性。"""
    ag = Agent.__new__(Agent)
    ag.cfg = {"ui": {"thinking": False}}
    ag._fails = {}
    ag._dog = watchdog.Watchdog()
    ag._wall = None
    ag._artifacts = []
    ag._turn_imgs = []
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
    return ag


def call(name="mcp_disk_clean", args=None, cid="c1"):
    return {"id": cid, "function": {"name": name,
                                    "arguments": json.dumps(args or {"paths": ["D:\\x"]})}}


def main() -> int:
    with mock.patch("core.agent.journal.clear", lambda sid: None):
        print("— 单元：到第几次才拦 —")
        w = watchdog.Watchdog()
        ok(w.allow("clean")["ok"], "没失败过：放行")
        for _ in range(watchdog.TOOL_LIMIT - 1):
            w.feed("clean", False)
        ok(w.allow("clean")["ok"],
           f"失败 {watchdog.TOOL_LIMIT - 1} 次：还给最后一次机会")
        w.feed("clean", False)
        g = w.allow("clean")
        ok(not g["ok"], f"失败 {watchdog.TOOL_LIMIT} 次：不执行")
        ok(not g["hard"], "第一刀只拦，不硬停")
        ok(g["n"] == watchdog.TOOL_LIMIT, "拦截时把失败次数一并给出去")
        g2 = w.allow("clean")
        ok(g2["hard"], "拦到第二次：该收工了（BLOCK_LIMIT）")

        print("— 单元：成功清零、工具之间互不牵连 —")
        w = watchdog.Watchdog()
        for _ in range(watchdog.TOOL_LIMIT):
            w.feed("clean", False)
        w.feed("clean", True)
        ok(w.allow("clean")["ok"], "中间成功一次：账清了，重新给机会")
        w.feed("scan", False)
        ok(w.allow("scan")["ok"], "另一个工具刚失败一次，照常放行")
        ok(w.allow("write_file")["ok"], "没碰过的工具完全不受牵连")

        print("— 单元：断点恢复取最大，不求和 —")
        w = watchdog.Watchdog()
        w.seed({"clean|{a}": 2, "clean|{b}": 2, "clean|{c}": 1})
        ok(w.fails["clean"] == 2, "同一工具多条旧账取最大（求和会冤枉它）")
        ok(w.allow("clean")["ok"], "续跑第一刀不该被自己的旧账拦住")

        print("— 单元：reset 不带旧账、brief 说清拦了什么 —")
        w = watchdog.Watchdog()
        for _ in range(watchdog.TOOL_LIMIT):
            w.feed("clean", False)
        w.allow("clean")
        ok("clean" in w.brief() and "1 次" in w.brief(), "brief 点名工具和拦截次数")
        w.reset()
        ok(not w.fails and w.blocks == 0 and w.brief() == "", "reset 干干净净")

        print("— 集成：拦下来就不许真动手 —")
        ag = make_agent()
        hits = []

        def boom(*_a, **_k):
            hits.append(1)
            raise RuntimeError("返回码 120")

        with mock.patch("core.agent.tools.call", boom):
            for i in range(watchdog.TOOL_LIMIT):
                ag._exec_one(call(args={"paths": [f"D:\\x{i}"]}), [])
        ok(len(hits) == watchdog.TOOL_LIMIT, "前四次真跑了（参数各不相同）")
        ok(ag._dog.fails["mcp_disk_clean"] == watchdog.TOOL_LIMIT,
           "按工具名记到上限：参数不同也算同一把刀")
        ok(ag._wall is None, "这时候 handoff 那层毫不知情（它按参数数，一直是第一次）")

        ag.events_seen.clear()
        out, _ = ag._exec_one(call(args={"paths": ["D:\\x9"]}), [])
        ok(len(hits) == watchdog.TOOL_LIMIT, "第五次没再碰工具")
        ok("系统拦截" in out, "回给模型的是一条拦截说明，不是空")
        ok("不许再调" in out, "并且把话说死：这个工具现在别碰")
        res = [e for e in ag.events_seen
               if e.get("type") == events.TOOL_RESULT and not e.get("ok")]
        ok(bool(res) and res[-1]["name"] == "mcp_disk_clean",
           "界面上也看得到这次被拦")
        ok(ag._wall is None, "第一次拦只警告，还没收工")

        out2, _ = ag._exec_one(call(args={"paths": ["D:\\x10"]}), [])
        ok(len(hits) == watchdog.TOOL_LIMIT, "第二次照样不执行")
        ok(ag._wall is not None, "拦到第二次：记下这面墙")
        ok(ag._wall.get("src") == "dog", "标记来源是看门狗，不是参数撞墙")

        print("— 收工文案分得清两种墙 —")
        ag.session.msgs.clear()
        ag.events_seen.clear()
        ag._wall_stop()
        said = [e for e in ag.events_seen if e.get("type") == events.DELTA]
        text = said[0]["text"] if said else ""
        ok("参数换了、路没换" in text, "写清是同一类错反复，不是同一组参数被敲了 N 遍")
        ok("mcp_disk_clean" in text, "点名是哪个工具")
        done = [e for e in ag.events_seen if e.get("type") == events.DONE]
        ok(bool(done) and "看门狗" in (done[0].get("reason") or ""),
           "收工原因写明看门狗")
        ok(ag._wall is None, "墙记过就清掉，别带到下一轮")

        print("— 成功一次就清零：不让旧失败拖累新进展 —")
        ag = make_agent()
        with mock.patch("core.agent.tools.call", boom):
            for i in range(watchdog.TOOL_LIMIT - 1):
                ag._exec_one(call(args={"paths": [f"D:\\y{i}"]}), [])
        with mock.patch("core.agent.tools.call", lambda name, args: "ok"), \
                mock.patch("core.agent.verify.note", lambda *a, **k: None), \
                mock.patch.object(Agent, "_emit_artifact", lambda self, n, a: None):
            ag._exec_one(call(args={"paths": ["D:\\y9"]}), [])
        ok(ag._dog.fails["mcp_disk_clean"] == 0, "成功一次，账清零")
        ok(ag._dog.allow("mcp_disk_clean")["ok"], "接着再调是放行的")

    print(f"\n看门狗测试 {PASS + FAIL}/{PASS + FAIL}，通过 {PASS}，失败 {FAIL}")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
