"""撞墙硬停 + 收尾落盘：这一轮不管怎么断，历史里都得留一条。

三件事，都是"屏幕上说了、历史里没有"的漏洞：

1. **同一组参数撞到第三次就停**。前两次给建议（换哪只手），第三次不再
   把结果丢回去让它接着撞——真机上就是这么把 20 步跑光的。
2. **停下时必须说清卡在哪**：哪个工具、什么参数、第一行报错。
   只说"停下了"等于把问题原样还回去。
3. **每一路收场都落一条 assistant**。以前只有"正常答完"落，
   跑满 / 被中止 / 撞墙都是空的，翻旧会话只看到一串失败工具和一个产物卡。

跑法：venv\\Scripts\\python.exe tests\\test_wall.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.agent import Agent        # noqa: E402
from core import events, handoff     # noqa: E402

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
    id = "test-wall"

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


def call(name="read_file", args=None, cid="c1"):
    return {"id": cid, "function": {"name": name,
                                    "arguments": json.dumps(args or {"path": "D:\\no\\such.txt"})}}


def boom(*_a, **_k):
    raise PermissionError("拒绝访问: 路径越界")


def main() -> int:
    # 落盘/断点都不是这轮要验的，别让它碰真实 data 目录
    with mock.patch("core.agent.journal.clear", lambda sid: None):
        print("— 前两次只给建议，第三次才停 —")
        ag = make_agent()
        with mock.patch("core.agent.tools.call", boom):
            out1, _ = ag._exec_one(call(), [])
            ok(ag._wall is None, "第 1 次失败：只记账，不停")
            ok("换手" in out1, "并且把换哪只手贴在错误现场")

            out2, _ = ag._exec_one(call(), [])
            ok(ag._wall is None, "第 2 次照样只给建议，还有机会自己拐")

            out3, _ = ag._exec_one(call(), [])
            ok(ag._wall is not None, "第 3 次同一组参数：记下这面墙")
            ok(ag._wall.get("name") == "read_file", "记的是哪个工具撞的")
            ok(ag._wall.get("n") == handoff.HARD_AT,
               f"记了撞了几次（{handoff.HARD_AT}）")
            ok("连续失败" in out3, "回给模型的那条也把话说死了")

        print("— 停下时要说清卡在哪 —")
        ag.session.msgs.clear()
        ag.events_seen.clear()
        ag._wall_stop()
        said = [e for e in ag.events_seen if e.get("type") == events.DELTA]
        ok(bool(said), "对话里出一段说明")
        text = said[0]["text"] if said else ""
        ok("read_file" in text, "点名是哪个工具")
        ok("拒绝访问" in text, "把第一行报错原样摆出来")
        ok("换个办法" in text or "先不做" in text, "给出下一步的两个方向")
        done = [e for e in ag.events_seen if e.get("type") == events.DONE]
        ok(bool(done) and "撞墙" in (done[0].get("reason") or ""),
           "收工原因写明是撞墙，不是笼统的「完成」")
        ok(ag._wall is None, "墙记过就清掉，别带到下一轮")

        print("— 撞墙这一轮必须落进会话 —")
        rows = [m for m in ag.session.msgs if m["role"] == "assistant"]
        ok(len(rows) == 1, "只落一条，不重复")
        ok("停在这里" in rows[0]["text"], "历史里能看见当时为什么停")

        print("— 收尾不许重复记 —")
        ag.session.msgs.clear()
        ag._finish("再来一次")
        ok(not ag.session.msgs, "已经落过的那一轮，_finish 不再补第二条")

        print("— 跑满 / 被中止：说过话就落原话 —")
        ag = make_agent()
        ag._said = "我先扫一遍目录看看。"
        ag._finish("已达步数上限 20，停在这里")
        rows = [m for m in ag.session.msgs if m["role"] == "assistant"]
        ok(len(rows) == 1, "留了一条")
        ok("扫一遍目录" in rows[0]["text"], "留的是它真说过的那句，不是我编的总结")

        print("— 一句话没说就断了：也得留个明白 —")
        ag = make_agent()
        ag._finish("已停止")
        rows = [m for m in ag.session.msgs if m["role"] == "assistant"]
        ok(len(rows) == 1, "空着也补一条")
        ok("没走到结论" in rows[0]["text"] and "已停止" in rows[0]["text"],
           "并且写明是哪一种断法")

        print("— 参数不同的失败不累计（handoff 只管同一组参数） —")
        ag = make_agent()
        with mock.patch("core.agent.tools.call", boom):
            for i in range(3):
                ag._exec_one(call(args={"path": f"D:\\x{i}.txt"}), [])
        ok(ag._wall is None, "换了参数的失败是新的一堵墙，不该凑成三次")
        ok(ag._dog.fails.get("read_file") == 3,
           "但看门狗按工具名另有账（到 4 次才拦，那一层由 test_watchdog 验）")

        print("— 成功一次就把账清掉 —")
        ag = make_agent()
        with mock.patch("core.agent.tools.call", boom):
            ag._exec_one(call(), [])
            ag._exec_one(call(), [])
        with mock.patch("core.agent.tools.call", lambda name, args: "ok"), \
                mock.patch("core.agent.verify.note", lambda *a, **k: None), \
                mock.patch.object(Agent, "_emit_artifact", lambda self, n, a: None):
            ag._exec_one(call(), [])
        with mock.patch("core.agent.tools.call", boom):
            ag._exec_one(call(), [])
            ag._exec_one(call(), [])
            ok(ag._wall is None, "中间通过一次，撞墙计数重新数")
            ag._exec_one(call(), [])
            ok(ag._wall is not None, "再从 1 数到 3 才停")

    print(f"\n撞墙硬停测试 {PASS + FAIL}/{PASS + FAIL}，通过 {PASS}，失败 {FAIL}")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
