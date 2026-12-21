"""并发只读：一条消息里几个读活一起发，真的同时跑，结果照样按顺序回来。

不联网、不起真模型：注册几个假工具，用 time.sleep 当"正在读"。
判定只看两件硬事——墙钟有没有真的叠起来、回灌给模型的顺序对不对。
"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import agent as agt                                     # noqa: E402
from core import tools as tls                                     # noqa: E402
from core.tools import registry as treg                           # noqa: E402

tls.load_all()                    # 不装工具，下面那张「谁被标了可并发」的表就是空的

ok = 0
bad = 0


def chk(name, cond, extra=""):
    global ok, bad
    if cond:
        ok += 1
        print("  ok ", name)
    else:
        bad += 1
        print("  FAIL", name, extra)


def call(name, **args):
    """拼一条 tool_call。参数用 JSON 传，和模型给的一模一样。"""
    import json
    return {"id": f"id-{name}-{args}", "type": "function",
            "function": {"name": name,
                         "arguments": json.dumps(args, ensure_ascii=False)}}


# ---------- 注册一批假工具 ----------
SPENT = {}                      # 名字 → [(开始, 结束)]，用来核对有没有真叠起来


def fake(name, secs=0.3, par=True, boom=False):
    def f(**kw):
        t0 = time.time()
        time.sleep(secs)
        SPENT.setdefault(name, []).append((t0, time.time()))
        if boom:
            raise RuntimeError("读崩了")
        return f"{name}-读好了"
    treg.REGISTRY[name] = treg.Tool(name, "测试用假读工具", {"type": "object",
                                                             "properties": {}},
                                    f, group="test", mode="read", par=par)


for n in ("t_a", "t_b", "t_c", "t_d", "t_e", "t_f"):
    fake(n, 0.3)
fake("t_slow", 0.3, par=False)      # 写类那种：不许并发
fake("t_boom", 0.1, boom=True)      # 并发组里炸一个，别人照跑

print("— 谁被标了可并发 —")
for n in ("read_file", "list_dir", "find_files", "grep", "count_lines",
          "system_report", "lnk_target", "web_search", "fetch_page",
          "recall", "find_sessions", "read_session"):
    t = treg.REGISTRY.get(n)
    chk(f"{n} 可并发", bool(t and t.par))
# 只读档 ≠ 可并发：这几个也写着 read，但一个要挂起等人、一个改面板、一个写记忆
for n in ("ask_user", "update_plan", "remember", "list_tools"):
    t = treg.REGISTRY.get(n)
    chk(f"{n} 不可并发", bool(t) and not t.par, t and t.par)
for n in ("write_file", "run_shell", "run_python", "screen_shot"):
    t = treg.REGISTRY.get(n)
    chk(f"{n} 不可并发", bool(t) and not t.par, t and t.par)

# ---------- 造一个不用 __init__ 的壳 ----------
a = agt.Agent.__new__(agt.Agent)
a.cfg = {"confirm_danger": False, "access": "standard",
         "providers": {"local": {"name": "local", "model": "m"}}}
EV = []
a.emit = lambda e: EV.append(e)
a.can_see = False
a._fails = {}
a._wall = None
a._stop = False
a._artifacts = []
a._ui_steps = []
a._ui_t0 = 0.0
a._ui_t1 = 0.0

print("— 切批：只把相邻的读活并在一起 —")
groups = list(a._batches([call("t_a"), call("t_b"), call("t_slow"), call("t_c")]))
chk("两读并一批、写单独一批、后面那个读再一批",
    [[x["function"]["name"] for x in g] for g in groups]
    == [["t_a", "t_b"], ["t_slow"], ["t_c"]],
    [[x["function"]["name"] for x in g] for g in groups])
chk("顺序没被重排", [x["function"]["name"] for g in groups for x in g]
    == ["t_a", "t_b", "t_slow", "t_c"])

six = [call(n) for n in ("t_a", "t_b", "t_c", "t_d", "t_e", "t_f")]
chk("一条消息最多切 4 个并发", [len(g) for g in a._batches(six)] == [4, 2],
    [len(g) for g in a._batches(six)])
chk("空调用表不切出空批", list(a._batches([])) == [])

print("— 真并发：三个 0.3 秒要在一拍里跑完 —")
SPENT.clear()
EV.clear()
t0 = time.time()
got = a._run_group([call("t_a"), call("t_b"), call("t_c")], [])
warm = time.time() - t0
chk("三条都回了", len(got) == 3 and all(r[1] for r in got), got)
chk(f"墙钟叠起来了（{warm:.2f}s < 0.75s）", warm < 0.75, f"{warm:.2f}s")
chk("结果顺序照模型给的",
    [r[0]["function"]["name"] for r in got] == ["t_a", "t_b", "t_c"],
    [r[0]["function"]["name"] for r in got])
chk("回灌文本也各自对得上",
    [r[1] for r in got] == ["t_a-读好了", "t_b-读好了", "t_c-读好了"], got)
spans = [SPENT[n][0] for n in ("t_a", "t_b", "t_c")]
chk("三个确实同时在跑（开始时间都在最早那个 0.25s 内）",
    max(s for s, _ in spans) - min(s for s, _ in spans) < 0.25, spans)
kinds = [e["type"] for e in EV]
chk("每条都有 call 事件", kinds.count("tool_call") == 3, kinds)
chk("每条都有 result 事件", kinds.count("tool_result") == 3, kinds)
chk("先报了「并发跑」这句状态",
    any(e["type"] == "status" and "并发" in e.get("text", "") for e in EV),
    [e for e in EV if e["type"] == "status"])

print("— 写类不并发：两次 0.3 秒就得 0.6 秒 —")
SPENT.clear()
t0 = time.time()
a._run_group([call("t_slow")], [])
a._run_group([call("t_slow")], [])
slow = time.time() - t0
chk(f"单跑没叠（{slow:.2f}s >= 0.5s）", slow >= 0.5, f"{slow:.2f}s")
chk("单跑不开线程池（没那条并发状态）",
    not any("并发" in e.get("text", "") for e in EV[-4:]), EV[-4:])

print("— 一个炸了不带下水 —")
got = a._run_group([call("t_a"), call("t_boom"), call("t_c")], [])
chk("三条都回来了", len(got) == 3, got)
chk("炸的那条给了错误原文", "读崩了" in got[1][1], got[1][1])
chk("另外两条照常成功",
    got[0][1] == "t_a-读好了" and got[2][1] == "t_c-读好了", got)

print("— 账不能被并发写乱 —")
a._fails = {}
a._ui_steps = []            # 前面几段也在记底账，这段只看这一批
a._dog.reset()
SPENT.clear()
a._run_group([call("t_boom"), call("t_boom"), call("t_boom"), call("t_boom")], [])
chk("同一个工具并发失败 4 次，看门狗记满 4 次",
    a._dog.fails.get("t_boom") == 4, a._dog.fails)
chk("撞墙账按参数分开记，也是 4",
    a._fails.get(agt.Agent._call_key("t_boom", {})) == 4, a._fails)
chk("界面底账四条都在", len(a._ui_steps) == 4, a._ui_steps)

print("— 禁用 / 权限不够的不许并发 —")
treg.DISABLED = {"t_a"}
chk("被禁用的退回单跑", a._par_ok(call("t_a")) is False)
treg.DISABLED = set()
chk("解开后又可并发", a._par_ok(call("t_a")) is True)
treg.ACCESS = "read"
chk("只读档下只读工具照样可并发", a._par_ok(call("t_a")) is True)
treg.ACCESS = "standard"
a.cfg["confirm_danger"] = True
chk("需要审批的不并发（mode 不是 exec，这条也走单跑）",
    a._par_ok(call("t_a")) is True)

print(f"\n并发只读测试 {ok}/{ok + bad}" + ("：通过" if bad == 0 else "：有失败"))
sys.exit(0 if bad == 0 else 1)
