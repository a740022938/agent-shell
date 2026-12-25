"""自治长程任务内核回归：账目 / 护栏 / 执行级验收。

不依赖 Agent 与 Qt；命令执行用注入的假 runner，文件判据把 WORK_DIR 改道临时目录。

跑法：venv\\Scripts\\python.exe tests\\test_autonomous.py
"""
from __future__ import annotations

import json
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.tools import registry                      # noqa: E402
from core.tools.loader import load_builtin           # noqa: E402
from core import projects, pending, events, config          # noqa: E402
from core.autonomous import critic, guard, task as taskmod  # noqa: E402
from core.autonomous.runtime import (                # noqa: E402
    Runtime, clean_plan, _plan_tool_allow)
from core.session import Session                     # noqa: E402

load_builtin()


class FakeAgent:
    """跑状态机用的假 Agent：只实现 Runtime 碰到的接口，不真调模型。"""

    def __init__(self, said="做完了", artifacts=None):
        self.cfg = {"max_steps": 8, "confirm_danger": True}
        self.session = Session()
        self._said = said
        self._artifacts = artifacts or []
        self._trace = []
        self._plan_turn = False
        self.run_calls = 0

    def add_user(self, text, images=None):
        self.session.add_user(text, images)

    def run(self):
        self.run_calls += 1

    def stop(self):
        pass


def main() -> int:
    passed = failed = 0

    def check(name, cond, detail=""):
        nonlocal passed, failed
        if cond:
            passed += 1
            print(f"  ok   {name}")
        else:
            failed += 1
            print(f"  FAIL {name}  {detail}")

    tmp = Path(tempfile.mkdtemp(prefix="auto-test-"))
    saved_dir = taskmod._OVERRIDE_DIR
    saved_work = registry.WORK_DIR
    saved_proj = projects.PATH
    saved_pending = pending.PATH
    saved_config_load = config.load
    taskmod._OVERRIDE_DIR = tmp
    projects.PATH = tmp / "projects.md"
    pending.PATH = tmp / "pending.md"

    # Runtime 缺省 work_dir 走 config.load()；一并改道临时目录，避免测试在
    # 真实工作目录建本轮子目录、误触发归档旧测试。
    def _cfg_load():
        cfg = saved_config_load()
        cfg["work_dir"] = str(tmp)
        return cfg
    config.load = _cfg_load

    try:
        # ── 0. 计划行过滤 ──
        print("== 0. 计划过滤 ==")
        messy = (
            "1. 先写回文判断函数\n"
            "2. 再补 pytest 测试\n"
            "| 这一问 | 结果 |\n"
            "|---|---|\n"
            "| 落盘 | x.py |\n"
            "怎样算做成：跑 pytest 全绿\n"
            "---"
        )
        lines = clean_plan(messy)
        check("剥掉表格/分隔线/验收句",
              lines == ["1. 先写回文判断函数", "2. 再补 pytest 测试"], lines)

        only_noise = (
            "| a | b |\n"
            "|---|---|\n"
            "怎样算做成：跑 pytest"
        )
        lines = clean_plan(only_noise)
        check("全被剥光时兜底首行", lines == ["| a | b |"], lines)

        check("空输入返回空", clean_plan("") == [], clean_plan(""))

        # 带 Markdown 装饰的验收句也要剥：加粗星号 / 斜体 / 列表符 / 序号
        decorated = (
            "1. 先写回文判断函数\n"
            "**怎样算做成**：跑 pytest 看到 7 passed\n"
            "*完成标准*：两个文件都在\n"
            "- 验收标准：退出码 0\n"
        )
        lines = clean_plan(decorated)
        check("剥掉带装饰的验收句",
              lines == ["1. 先写回文判断函数"], lines)

        # 引导句 / 收尾总结句不是步骤，也要剥；祈使动词开头的真步骤留着
        lead_tail = (
            "下面是完成这个任务的计划：\n"
            "1. 先写回文判断函数\n"
            "2. 再补 pytest 测试\n"
            "按照以上步骤执行，即可完成任务。\n"
        )
        lines = clean_plan(lead_tail)
        check("剥掉引导句/收尾总结句",
              lines == ["1. 先写回文判断函数", "2. 再补 pytest 测试"], lines)

        overview = (
            "完成这个目标的步骤如下：\n"
            "1. 写回文判断函数\n"
            "以上安排即可达成目标。\n"
        )
        lines = clean_plan(overview)
        check("剥掉概述引导句/总结句", lines == ["1. 写回文判断函数"], lines)

        # ── 0.1 规划轮只读白名单 ──
        print("== 0.1 规划轮工具白名单 ==")
        allow = _plan_tool_allow()
        check("白名单非空", len(allow) > 0, len(allow))
        # 写 / 执行类工具一律不下发
        for banned in ("write_file", "edit_file", "run_shell", "run_python",
                       "authorize_path", "doc_write", "download_file"):
            check(f"规划轮不含 {banned}", banned not in allow, banned)
        # 挂起 / 写状态 / 动态挂组的 read 档也排除
        for banned in ("ask_user", "remember", "update_plan", "enable_group"):
            check(f"规划轮排除 {banned}", banned not in allow, banned)
        # 典型只读工具在列
        for kept in ("read_file", "list_dir", "grep", "web_search"):
            check(f"规划轮保留 {kept}", kept in allow, kept)
        # 白名单里不该混进 write / exec 模式工具
        leaked = [t.name for t in registry.REGISTRY.values()
                  if t.name in allow and t.mode != "read"]
        check("白名单无 write/exec 工具", not leaked, leaked)

        # ── 1. 账目往返 ──
        print("== 1. 账目存取 ==")
        t = taskmod.new("写一个求和脚本", "s1")
        check("新任务起 idle", t["state"] == taskmod.IDLE, t["state"])
        check("验收标准先空", t["acceptance"] == [] and not t["accepted"])
        check("id 前缀 a", t["id"].startswith("a"), t["id"])

        taskmod.save(t)
        back = taskmod.load(t["id"])
        check("落盘往返一致", back["goal"] == t["goal"] and back["rework"] == 0)
        metas = taskmod.list_meta()
        check("列表能查到", any(m["id"] == t["id"] for m in metas), metas)

        # 老账目缺字段兜底
        (tmp / "aold-1.json").write_text(json.dumps(
            {"id": "aold-1", "goal": "老任务"}), encoding="utf-8")
        legacy = taskmod.load("aold-1")
        check("老账目 guard 段补齐", "started" in legacy["guard"] and legacy["state"])

        # 脏账类型收口：列表段写成 dict/str/None、guard/result 写成 list/str，
        # 读回回落空 list / 空 dict，不抛、迭代不拿到键字符串。
        (tmp / "adirty-1.json").write_text(json.dumps({
            "id": "adirty-1", "goal": "坏账",
            "plan": {"text": "不是列表"}, "acceptance": "也不是列表",
            "artifacts": {"path": "x.py"}, "evidence": "一条字符串",
            "acceptance_issues": None,
            "guard": ["不是dict"], "result": "不是dict",
        }), encoding="utf-8")
        dirty = taskmod.load("adirty-1")
        check("脏账 plan 回落空 list", dirty["plan"] == [], dirty["plan"])
        check("脏账 acceptance 回落空 list", dirty["acceptance"] == [], dirty["acceptance"])
        check("脏账 artifacts 回落空 list", dirty["artifacts"] == [], dirty["artifacts"])
        check("脏账 evidence 回落空 list", dirty["evidence"] == [], dirty["evidence"])
        check("脏账 acceptance_issues 回落空 list",
              dirty["acceptance_issues"] == [], dirty["acceptance_issues"])
        check("脏账 guard 回落空 dict", isinstance(dirty["guard"], dict)
              and "started" in dirty["guard"], dirty["guard"])
        check("脏账 result 回落空 dict", isinstance(dirty["result"], dict)
              and dirty["result"]["bad"] == [], dirty["result"])
        # 迭代 artifacts 不再抛 AttributeError
        taskmod.verify_artifacts(dirty, work_dir=str(tmp))

        # result.bad 写成非 list 回落空 list
        (tmp / "adirty-2.json").write_text(json.dumps({
            "id": "adirty-2", "goal": "坏结果", "result": {"ok": False, "bad": "字符串"}
        }), encoding="utf-8")
        dirty2 = taskmod.load("adirty-2")
        check("result.bad 回落空 list", dirty2["result"]["bad"] == [], dirty2["result"]["bad"])

        # 终态摘要老账兜底：缺 report 时回落 summary；report 非空串回落 summary
        (tmp / "areport-1.json").write_text(json.dumps({
            "id": "areport-1", "goal": "摘要老账", "state": taskmod.DONE,
            "result": {"ok": True, "summary": "全部判据通过", "bad": []},
        }), encoding="utf-8")
        rep1 = taskmod.load("areport-1")
        check("缺 report 回落 summary",
              rep1["result"]["report"] == "全部判据通过", rep1["result"])

        (tmp / "areport-2.json").write_text(json.dumps({
            "id": "areport-2", "goal": "摘要坏账", "state": taskmod.DONE,
            "result": {"ok": True, "summary": "通过", "report": 123, "bad": []},
        }), encoding="utf-8")
        rep2 = taskmod.load("areport-2")
        check("report 非串回落 summary", rep2["result"]["report"] == "通过", rep2["result"])

        check("非法 id 拒载", not taskmod.valid("../../etc"))
        taskmod.delete(t["id"])
        check("删除后列表空", all(m["id"] != t["id"] for m in taskmod.list_meta()))

        # ── 1.1 ACTIVE 扫描 / 产物现场核对（4.1 恢复中心）──
        print("== 1.1 恢复扫描与现场核对 ==")
        ta = taskmod.new("未完成的活", "sa")
        ta["state"] = taskmod.RUNNING
        taskmod.save(ta)
        td = taskmod.new("已做完的活", "sd")
        td["state"] = taskmod.DONE
        taskmod.save(td)
        active = taskmod.list_active()
        check("list_active 只出未完成",
              any(m["id"] == ta["id"] for m in active)
              and all(m["id"] != td["id"] for m in active), active)
        taskmod.delete(ta["id"])
        taskmod.delete(td["id"])

        # 产物核对：真实存在非空 → present；不存在 / 空文件 → missing 并带原因
        good = tmp / "good.py"
        good.write_text("x = 1\n", encoding="utf-8")
        blank = tmp / "blank.py"
        blank.write_text("", encoding="utf-8")
        sample = {"artifacts": [
            {"path": "good.py", "name": "good.py"},
            {"path": "ghost.py", "name": "ghost.py"},
            {"path": "blank.py", "name": "blank.py"},
            {"path": "", "name": "无路径"},
            "一条字符串坏账", None, 7,
        ]}
        v = taskmod.verify_artifacts(sample, work_dir=str(tmp))
        check("存在非空入 present",
              any(a["path"].endswith("good.py") for a in v["present"]), v)
        miss_paths = [m["path"] for m in v["missing"]]
        check("不存在 / 空文件 / 无路径入 missing",
              any("ghost.py" in p for p in miss_paths)
              and any("blank.py" in p for p in miss_paths)
              and any("无路径" in (m.get("reason") or "") for m in v["missing"]),
              v["missing"])
        check("非 dict 条目记可见缺失不抛穿",
              sum("格式非法" in (m.get("reason") or "") for m in v["missing"]) == 3,
              v["missing"])

        # ── 2. 护栏 ──
        print("== 2. 护栏 ==")
        g = guard.Guard({"max_seconds": 100, "max_tokens": 500, "max_rework": 5,
                         "max_stuck": 3, "max_empty": 2,
                         "max_total_steps": 5, "max_stall": 3})

        t2 = taskmod.new("护栏任务")
        now = time.time()
        t2["guard"]["started"] = now - 1000
        ok, reason, kind = g.check(t2, now=now)
        check("超时拦得住", not ok and kind == guard.TIMEOUT, kind)

        t2["guard"]["started"] = now
        t2["guard"]["usage_total"] = 999
        ok, _, kind = g.check(t2, now=now)
        check("超预算拦得住", not ok and kind == guard.BUDGET, kind)

        t2["guard"]["usage_total"] = 0
        t2["rework"] = 5
        ok, _, kind = g.check(t2, now=now)
        check("回炉触顶拦得住", not ok and kind == guard.REWORK, kind)

        t2["rework"] = 0
        g.note_action(t2, "run_shell:pytest")
        g.note_action(t2, "run_shell:pytest")
        g.note_action(t2, "run_shell:pytest")
        ok, _, kind = g.check(t2, now=now)
        check("死循环拦得住", not ok and kind == guard.STUCK, kind)

        # 换动作，死循环计数清零
        g.note_action(t2, "read_file:main.py")
        ok, _, _ = g.check(t2, now=now)
        check("换动作后计数归零", ok, t2["guard"])

        g.note_empty(t2)
        g.note_empty(t2)
        ok, _, kind = g.check(t2, now=now)
        check("空回拦得住", not ok and kind == guard.EMPTY, kind)

        g.note_progress(t2)
        ok, _, _ = g.check(t2, now=now)
        check("有进展后空回清零", ok, t2["guard"])

        g.record_usage(t2, 120)
        check("用量累进", t2["guard"]["usage_total"] == 120, t2["guard"])

        # 跨轮全局步数护栏：步数累进，触顶判 STEPS。
        t3 = taskmod.new("步数护栏")
        g.record_steps(t3, 3)
        g.record_steps(t3, 2)
        check("步数累进", t3["guard"]["steps_total"] == 5, t3["guard"])
        ok, _, kind = g.check(t3, now=now)
        check("全局步数触顶拦得住", not ok and kind == guard.STEPS, kind)

        # 连续无新产物护栏：有进展清零，连续无进展累加判 STALL（步数不触顶）。
        t4 = taskmod.new("打转护栏")
        g.note_stall(t4, True)
        check("有进展 stall 清零", t4["guard"]["stall_rounds"] == 0, t4["guard"])
        g.note_stall(t4, False)
        g.note_stall(t4, False)
        g.note_stall(t4, False)
        ok, _, kind = g.check(t4, now=now)
        check("连续无新产物拦得住", not ok and kind == guard.STALL, kind)

        # 阈值 0 = 不判：步数 / stall 不触顶，护栏放行。
        g_off = guard.Guard({"max_total_steps": 0, "max_stall": 0})
        t5 = taskmod.new("护栏关闭")
        t5["guard"]["steps_total"] = 999
        t5["guard"]["stall_rounds"] = 99
        ok, _, kind = g_off.check(t5, now=now)
        check("阈值 0 不判步数 / stall", ok, (ok, kind, t5["guard"]))

        # 护栏脏阈值：非数字 / 负值回落默认或收口 ≥0，不抛穿、不误触顶
        dirty_g = guard.Guard({"max_seconds": "半分钟", "max_tokens": "",
                               "max_rework": -3, "max_stuck": None,
                               "max_empty": "两个"})
        dt = taskmod.new("脏阈值账")
        dt["rework"] = 0
        dt["guard"]["stuck_count"] = 0
        dt["guard"]["empty_rounds"] = 0
        ok, _, kind = dirty_g.check(dt, now=now)
        # 脏阈值收口后不抛穿；保守配置（max_rework=0）零容忍可触顶，kind 须是合法类别
        check("脏阈值不抛穿、判决类别合法",
              kind in ("", guard.REWORK, guard.STUCK, guard.EMPTY,
                       guard.TIMEOUT, guard.BUDGET, guard.STEPS, guard.STALL),
              (ok, kind, dt["guard"]))
        check("负阈值收口 0（不回落默认）",
              dirty_g._int(dirty_g.limits["max_rework"], 5) == 0,
              dirty_g.limits["max_rework"])
        check("非数字回落默认",
              dirty_g._int(dirty_g.limits["max_stuck"], 3) == 3
              and dirty_g._int(dirty_g.limits["max_empty"], 2) == 2,
              dirty_g.limits["max_stuck"])
        # max_tokens 空值回落 0，仍表示不判预算
        check("max_tokens 脏值回落 0",
              dirty_g._int(dirty_g.limits["max_tokens"], 0) == 0,
              dirty_g.limits["max_tokens"])

        # ── 3. 执行级验收 ──
        print("== 3. 验收器 ==")
        registry.WORK_DIR = tmp

        def runner_ok(cmd, cwd, timeout):
            return {"code": 0, "out": "1 passed", "cwd": cwd}

        def runner_fail(cmd, cwd, timeout):
            return {"code": 1, "out": "Traceback ...\nassert 1 == 2", "cwd": cwd}

        res = critic.evaluate([], runner=runner_ok)
        check("无可执行判据 → 不通过", not res["ok"] and res["bad"], res["bad"])

        res = critic.evaluate([{"kind": "exit_code", "cmd": "pytest"}], runner=runner_ok)
        check("退出码 0 → 通过", res["ok"], res)

        res = critic.evaluate([{"kind": "exit_code", "cmd": "pytest"}], runner=runner_fail)
        check("退出码非 0 → 不通过", not res["ok"] and res["results"][0]["bad"])

        res = critic.evaluate([{"kind": "tests", "cmd": "pytest"}], runner=runner_fail)
        check("tests 含 Traceback → 不通过", not res["ok"], res)

        res = critic.evaluate([{"kind": "tests", "cmd": "pytest",
                                "expect": "1 passed"}], runner=runner_ok)
        check("tests 含期望字样 → 通过", res["ok"], res)

        res = critic.evaluate([{"kind": "tests", "cmd": "pytest",
                                "expect": "2 failed"}], runner=runner_ok)
        check("tests 缺期望字样 → 不通过", not res["ok"], res)

        # 隔离目录回落：判据没写 cwd 时，命令执行目录落到本轮隔离目录，
        # 不回落到工作目录根，避免扫到历史旧测试。
        captured: dict = {}
        def runner_cap(cmd, cwd, timeout):
            captured["cwd"] = cwd
            return {"code": 0, "out": "1 passed", "cwd": cwd}
        res = critic.evaluate([{"kind": "tests", "cmd": "pytest"}],
                              runner=runner_cap, work_dir=str(tmp / "tid"))
        check("空 cwd 判据回落本轮隔离目录",
              res["ok"] and captured["cwd"] == str(tmp / "tid"), captured)

        captured2: dict = {}
        def runner_cap2(cmd, cwd, timeout):
            captured2["cwd"] = cwd
            return {"code": 0, "out": "1 passed", "cwd": cwd}
        res = critic.evaluate([{"kind": "tests", "cmd": "pytest", "cwd": "D:/explicit"}],
                              runner=runner_cap2, work_dir=str(tmp / "tid"))
        check("判据显式 cwd 优先于本轮目录", captured2["cwd"] == "D:/explicit", captured2)

        def runner_empty(cmd, cwd, timeout):
            return {"code": 0, "out": "collected 0 items\nno tests ran", "cwd": cwd}

        def runner_nomark(cmd, cwd, timeout):
            return {"code": 0, "out": "hello world", "cwd": cwd}

        def runner_unittest(cmd, cwd, timeout):
            return {"code": 0, "out": "Ran 5 tests in 0.01s\n\nOK", "cwd": cwd}

        res = critic.evaluate([{"kind": "tests", "cmd": "pytest"}], runner=runner_empty)
        check("tests 空收集 → 不通过", not res["ok"], res)

        res = critic.evaluate([{"kind": "tests", "cmd": "pytest"}], runner=runner_nomark)
        check("tests 无通过标记 → 不通过", not res["ok"], res)

        res = critic.evaluate([{"kind": "tests", "cmd": "unittest"}], runner=runner_unittest)
        check("unittest 末尾 OK 视为通过", res["ok"], res)

        # file 判据
        f = tmp / "sum.py"
        f.write_text("def add(a,b): return a+b\n", encoding="utf-8")
        res = critic.evaluate([{"kind": "file", "path": "sum.py"}], runner=runner_ok)
        check("文件存在非空 → 通过", res["ok"], res)

        res = critic.evaluate([{"kind": "file", "path": "nope.py"}], runner=runner_ok)
        check("文件不存在 → 不通过", not res["ok"], res)

        empty = tmp / "empty.py"
        empty.write_text("", encoding="utf-8")
        res = critic.evaluate([{"kind": "file", "path": "empty.py"}], runner=runner_ok)
        check("空文件 → 不通过", not res["ok"], res)

        # file 判据可选 contains 内容片段核对（5.2 内容级证据）
        c = tmp / "note.txt"
        c.write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
        res = critic.evaluate(
            [{"kind": "file", "path": "note.txt", "contains": "return a + b"}],
            runner=runner_ok)
        check("contains 命中片段 → 通过", res["ok"], res)

        res = critic.evaluate(
            [{"kind": "file", "path": "note.txt", "contains": "return a - b"}],
            runner=runner_ok)
        check("contains 缺片段 → 不通过", not res["ok"] and "未含片段" in res["bad"][0],
              res)

        res = critic.evaluate(
            [{"kind": "file", "path": "note.txt",
              "contains": ["def add", "return a + b"]}],
            runner=runner_ok)
        check("contains 列表全在 → 通过", res["ok"], res)

        res = critic.evaluate(
            [{"kind": "file", "path": "note.txt",
              "contains": ["def add", "missing token"]}],
            runner=runner_ok)
        check("contains 列表缺一项 → 不通过", not res["ok"], res)

        # 二进制后缀传 contains：不做文本核对，只核存在非空，不翻否。
        b = tmp / "pic.png"
        b.write_bytes(b"\x89PNG\r\n")
        res = critic.evaluate(
            [{"kind": "file", "path": "pic.png", "contains": "x"}],
            runner=runner_ok)
        check("二进制文件 contains 跳过内容核对", res["ok"], res)

        # build_exe 判据：产物存在非空；可选冒烟命令 + 期望字样
        exe = tmp / "demo.exe"
        exe.write_text("MZ fake", encoding="utf-8")
        res = critic.evaluate([{"kind": "build_exe", "path": "demo.exe"}], runner=runner_ok)
        check("build_exe 产物存在非空 → 通过", res["ok"], res)

        res = critic.evaluate([{"kind": "build_exe", "path": "nope.exe"}], runner=runner_ok)
        check("build_exe 产物不存在 → 不通过", not res["ok"], res)

        def runner_smoke_ok(cmd, cwd, timeout):
            return {"code": 0, "out": "hello 123", "cwd": cwd}

        res = critic.evaluate([{"kind": "build_exe", "path": "demo.exe",
                                "smoke": "demo.exe", "expect": "hello"}],
                               runner=runner_smoke_ok)
        check("build_exe 冒烟通过且含期望字样 → 通过", res["ok"], res)

        res = critic.evaluate([{"kind": "build_exe", "path": "demo.exe",
                                "smoke": "demo.exe"}], runner=runner_fail)
        check("build_exe 冒烟退出码非 0 → 不通过", not res["ok"], res)

        res = critic.evaluate([{"kind": "build_exe", "path": "demo.exe",
                                "smoke": "demo.exe", "expect": "missing"}],
                               runner=runner_smoke_ok)
        check("build_exe 冒烟缺期望字样 → 不通过", not res["ok"], res)

        # 多判据：一条挂整体挂
        res = critic.evaluate([
            {"kind": "exit_code", "cmd": "ok"},
            {"kind": "file", "path": "nope.py"},
        ], runner=runner_ok)
        check("一条挂整体挂", not res["ok"] and len(res["bad"]) == 1, res["bad"])

        # ── 3.0a 文件/exe 判据挂钩本轮产物清单（5.2/5.4，先提示不翻否）──
        print("== 3.0a 判据产物挂钩 ==")
        hook = tmp / "hooked.py"
        hook.write_text("x = 1\n", encoding="utf-8")
        stale = tmp / "stale.py"
        stale.write_text("x = 2\n", encoding="utf-8")

        # 判据路径在本轮产物集合 → 无脱钩提示。
        res_h = critic.evaluate(
            [{"kind": "file", "path": "hooked.py"}],
            runner=runner_ok, artifacts=[{"path": "hooked.py", "name": "hooked.py"}])
        check("产物内文件判据通过", res_h["ok"], res_h)
        ev_h = res_h["evidence"][0]["evidence"]
        check("产物内无脱钩提示", "未列入本轮产物清单" not in ev_h, ev_h)

        # 路径不在产物集合 → 证据带脱钩提示，但判据仍按存在性判定（不翻否）。
        res_s = critic.evaluate(
            [{"kind": "file", "path": "stale.py"}],
            runner=runner_ok, artifacts=[{"path": "hooked.py", "name": "hooked.py"}])
        check("旧文件存在仍按存在性判过（不翻否）", res_s["ok"], res_s)
        ev_s = res_s["evidence"][0]["evidence"]
        check("旧文件证据带脱钩提示", "未列入本轮产物清单" in ev_s, ev_s)

        # 不存在文件 + 不在产物集合：未过，坏项补脱钩提示。
        res_m = critic.evaluate(
            [{"kind": "file", "path": "ghost.py"}],
            runner=runner_ok, artifacts=[{"path": "hooked.py"}])
        check("不存在文件判未过", not res_m["ok"], res_m)
        check("未过坏项带脱钩提示",
              any("未列入本轮产物清单" in b for b in res_m["bad"]), res_m["bad"])

        # artifacts=None：旧用例行为不变，无脱钩提示。
        res_n = critic.evaluate(
            [{"kind": "file", "path": "stale.py"}], runner=runner_ok)
        check("不传 artifacts 行为不变", res_n["ok"], res_n)
        check("不传 artifacts 无脱钩提示",
              "未列入本轮产物清单" not in res_n["evidence"][0]["evidence"],
              res_n["evidence"][0]["evidence"])

        # 命令类判据不挂钩。
        res_c = critic.evaluate(
            [{"kind": "tests", "cmd": "pytest"}], runner=runner_ok,
            artifacts=[{"path": "hooked.py"}])
        check("命令类判据不挂钩提示", res_c["ok"], res_c)

        # ── 3.0b 回炉失败类别归类（5.3）──
        print("== 3.0b 失败归类 ==")
        check("file 缺文件 → 产物缺失",
              critic.classify_fail("file", "文件不存在：x.py") == critic.CAT_MISSING)
        check("file 空文件 → 产物缺失",
              critic.classify_fail("file", "文件为空：x.py") == critic.CAT_MISSING)
        check("tests 断言失败 → 测试失败",
              critic.classify_fail("tests", "输出含失败标记：failed",
                                   "assertionerror") == critic.CAT_TEST_FAIL)
        check("exit_code 非 0 → 命令报错",
              critic.classify_fail("exit_code", "退出码 1") == critic.CAT_CMD_ERR)
        check("build_exe 缺文件 → 产物缺失",
              critic.classify_fail("build_exe", "文件不存在：x.exe") == critic.CAT_MISSING)
        check("build_exe 冒烟非 0 → exe 起不来",
              critic.classify_fail("build_exe", "exe 冒烟退出码 1") == critic.CAT_EXE_FAIL)
        check("认不出 → 其他",
              critic.classify_fail("weird", "奇怪的错") == critic.CAT_OTHER)

        # ── 3.1 判据事前体检（5.1）──
        print("== 3.1 验收标准校验 ==")
        v = critic.validate([
            {"kind": "tests", "cmd": "pytest -q"},
            {"kind": "file", "path": "sum.py"},
            {"kind": "exit_code", "cmd": "make"},
            {"kind": "build_exe", "path": "demo.exe"},
        ])
        check("合法判据全过", v["valid"] and v["issues"] == [], v)

        v = critic.validate([])
        check("空判据体检通过（交给验收兜底判完成）", v["valid"] and v["issues"] == [], v)

        v = critic.validate([
            {"kind": "weird", "cmd": "x"},
            {"kind": "tests"},                       # 缺 cmd
            {"kind": "file"},                        # 缺 path
            {"kind": "build_exe", "path": "e.exe", "timeout": 0},
            {"kind": "exit_code", "cmd": "x", "timeout": "abc"},
        ])
        check("五类问题都被点出", not v["valid"] and len(v["issues"]) == 5, v["issues"])
        kinds = [i["kind"] for i in v["issues"]]
        check("未知类型被识别", "weird" in kinds, kinds)

        # file 判据 contains 类型体检：非字符串/非列表、列表混非字符串都被点出。
        v = critic.validate([
            {"kind": "file", "path": "note.txt", "contains": 123},
            {"kind": "file", "path": "note.txt", "contains": ["ok", 45]},
        ])
        check("contains 类型非法被点出",
              not v["valid"] and len(v["issues"]) == 2, v["issues"])
        v = critic.validate([
            {"kind": "file", "path": "note.txt", "contains": ["a", "b"]},
        ])
        check("contains 字符串列表体检通过", v["valid"] and v["issues"] == [], v)

        # ── 3.0c 判据异常兜底 / 条目脏值 / 超时脏值（5.2/5.1 第二轮）──
        print("== 3.0c 异常兜底与脏值收口 ==")

        # runner 抛异常：该条记未过 + 可见证据，同批另一条仍按真实结果判定。
        def runner_boom(cmd, cwd, timeout):
            raise RuntimeError("文件系统抖动")

        res = critic.evaluate([
            {"kind": "exit_code", "cmd": "boom"},
            {"kind": "exit_code", "cmd": "ok"},
        ], runner=runner_boom)
        check("执行异常不打断整轮", len(res["results"]) == 2, res["results"])
        check("异常条记未过", not res["results"][0]["ok"], res["results"][0])
        check("异常条证据可见", "验收执行异常" in res["results"][0]["evidence"],
              res["results"][0]["evidence"])
        check("异常条带归类标签", "【" in res["results"][0]["bad"], res["results"][0]["bad"])
        check("另一条仍真跑", res["results"][1]["ok"] is False, res["results"][1])

        # runner 返回非 dict：兜底不抛 AttributeError，记未过。
        def runner_nondict(cmd, cwd, timeout):
            return "not-a-dict"

        res = critic.evaluate([{"kind": "exit_code", "cmd": "x"}], runner=runner_nondict)
        check("执行器返回非 dict 记未过", not res["ok"] and "结构异常" in res["results"][0]["bad"],
              res["results"][0])

        # code 脏字符串：int 转不成兜底 -1，记未过，不抛 ValueError。
        def runner_badcode(cmd, cwd, timeout):
            return {"code": "spam", "out": "x"}

        res = critic.evaluate([{"kind": "exit_code", "cmd": "x"}], runner=runner_badcode)
        check("code 脏值兜底 -1 记未过", not res["ok"] and "exit=-1" in res["results"][0]["evidence"],
              res["results"][0])

        # 非 dict 验收条目：validate 记格式非法 issue；evaluate 跳过且坏项可见，不抛穿。
        v = critic.validate(["一条字符串", None, 7, ["list"], {"kind": "exit_code", "cmd": "x"}])
        check("非 dict 条目出格式非法 issue",
              not v["valid"] and sum("格式非法" in i["msg"] for i in v["issues"]) == 4,
              v["issues"])

        res = critic.evaluate([
            "字符串条目", None,
            {"kind": "exit_code", "cmd": "ok"},
        ], runner=runner_ok)
        check("非 dict 条目跳过可见", len(res["results"]) == 3, res["results"])
        check("非 dict 条记未过可见",
              res["results"][0]["ok"] is False and "格式非法" in res["results"][0]["evidence"],
              res["results"][0])
        check("合法条照常判定", res["results"][2]["ok"], res["results"][2])

        # timeout 脏值：None / 非数字 / 负数回落默认或收口 0，不抛穿。
        check("timeout None 回落 120",
              critic._int(None, 120) == 120, None)
        check("timeout 非数字回落默认",
              critic._int("两个", 120) == 120, "两个")
        check("timeout 负数收口 0",
              critic._int(-5, 60) == 0, -5)
        res = critic.evaluate([
            {"kind": "exit_code", "cmd": "x", "timeout": "abc"},
            {"kind": "build_exe", "path": "demo.exe", "smoke": "x", "timeout": -3},
        ], runner=runner_ok)
        check("timeout 脏值整轮不抛穿", len(res["results"]) == 2, res["results"])

        # ── 4. Runtime 状态机（假 Agent）──
        print("== 4. 运行时状态机 ==")
        limits = {"max_seconds": 9999, "max_tokens": 0, "max_rework": 5,
                  "max_stuck": 3, "max_empty": 2, "round_pause": 0}

        # 4.1 顺利通过：planning → awaiting → running → checking → done
        evs = []
        fake = FakeAgent(artifacts=[
            {"path": "sum.py", "name": "sum.py", "tool": "write_file"},
            {"path": "sum.py", "name": "sum.py", "tool": "edit_file"},
        ])
        rt = Runtime(fake, emit=lambda e: evs.append(e), limits=limits)
        check("Runtime 兜底置自治会话模式", fake.session.mode == "autonomous", fake.session.mode)
        # 调用方先前误置普通聊天，Runtime 接管后也应覆盖成自治（ask_user 短路才命中）
        fake.session.mode = "chat"
        Runtime(fake, emit=lambda e: None, limits=limits)
        check("覆盖误置的普通聊天模式", fake.session.mode == "autonomous", fake.session.mode)
        rt.start("写一个求和脚本", "s1")
        check("启动后规划中", rt.task["state"] == taskmod.PLANNING, rt.task["state"])
        check("本轮隔离目录已建", Path(rt.task_dir).is_dir(), rt.task_dir)
        check("账 workdir 指向本轮目录", rt.task["workdir"] == rt.task_dir, rt.task["workdir"])
        check("本轮目录在工作目录之下", Path(rt.task_dir).parent == Path(rt.work_dir), rt.task_dir)

        rt.advance()
        check("规划结束等确认", rt.task["state"] == taskmod.AWAITING, rt.task["state"])
        check("规划轮跑了一次 Agent", fake.run_calls == 1, fake.run_calls)
        plan_ev = next((e for e in evs if e["type"] == events.TASK_PLAN), None)
        check("规划事件带结构化步骤", plan_ev and plan_ev["steps"] == rt.task["plan"],
              [e["type"] for e in evs])
        check("步骤条目带 text/state",
              bool(plan_ev) and plan_ev["steps"][0].get("state") == "todo",
              plan_ev["steps"] if plan_ev else None)
        # 规划轮标志位必须在收尾复位：残留到执行轮会让执行轮跳过产物自检（假账漏网）。
        check("规划轮标志位收尾复位", fake._plan_turn is False, fake._plan_turn)

        rt.confirm_acceptance([{"kind": "file", "path": "sum.py"}])
        check("判据补本轮目录 cwd",
              rt.task["acceptance"][0]["cwd"] == rt.task_dir, rt.task["acceptance"])
        check("确认后进执行", rt.task["state"] == taskmod.RUNNING, rt.task["state"])
        check("验收标准已确认", rt.task["accepted"] and rt.task["acceptance"])

        rt.advance()
        check("执行完进验收", rt.task["state"] == taskmod.CHECKING, rt.task["state"])
        rt.advance()
        check("验收通过 → done", rt.task["state"] == taskmod.DONE, rt.task["state"])
        check("结果记 ok", rt.task["result"]["ok"], rt.task["result"])
        check("产物落账", any(a["path"] == "sum.py" for a in rt.task["artifacts"]))
        check("重复产物按路径去重", len(rt.task["artifacts"]) == 1, rt.task["artifacts"])
        check("抛了 done 事件", any(e["type"] == "task_done" for e in evs),
              [e["type"] for e in evs])

        # 归档旧测试：根平铺历史 test 挪进 _archived_tests，本轮子目录专属测试不动。
        old_test = Path(rt.work_dir) / "test_old.py"
        old_test.write_text("x", encoding="utf-8")
        round_test = Path(rt.task_dir) / "test_round.py"
        round_test.write_text("y", encoding="utf-8")
        rt._archive_legacy_tests()
        check("根旧测试被归档到 _archived_tests",
              not old_test.exists() and
              (Path(rt.work_dir) / "_archived_tests" / "test_old.py").exists(),
              "归档")
        check("本轮子目录专属测试不被挪动", round_test.exists(), round_test)

        # 收尾清理：pytest 缓存与 __pycache__ 字节码缓存一并清掉，源码不被误删。
        cache1 = Path(rt.task_dir) / "__pycache__"
        cache1.mkdir(exist_ok=True)
        (cache1 / "round.pyc").write_text("z", encoding="utf-8")
        cache2 = Path(rt.work_dir) / "__pycache__"
        cache2.mkdir(exist_ok=True)
        (cache2 / "root.pyc").write_text("z", encoding="utf-8")
        rt._cleanup_tmp()
        check("收尾清掉本轮目录 __pycache__", not cache1.exists(), cache1)
        check("收尾清掉工作目录 __pycache__", not cache2.exists(), cache2)
        check("清理不误删本轮源码", round_test.exists(), round_test)

        card = projects.match_for(rt.work_dir)
        check("验收通过回写项目卡最近改动",
              card and "做完了" in card["fields"].get("last_change", ""), card)
        check("项目卡记产物项数",
              card and "产物 1 项" in card["fields"].get("last_change", ""), card)

        # 4.1b 产物跨轮不被清空：Agent.run() 每轮会清空自身缓冲，执行轮只读
        # 无新产物时，上一轮已落盘的产物不能被覆盖成空。
        evs1b = []
        fake1b = FakeAgent(artifacts=[
            {"path": "sum.py", "name": "sum.py", "tool": "write_file"},
        ])
        rt1b = Runtime(fake1b, emit=lambda e: evs1b.append(e), limits=limits)
        rt1b.start("写一个求和脚本", "s1b")
        rt1b.advance()  # planning → awaiting，规划轮登记 sum.py
        check("规划轮产物落账", any(a["path"] == "sum.py" for a in rt1b.task["artifacts"]),
              rt1b.task["artifacts"])

        # 模拟执行轮 run() 开头清空缓冲，本轮只读、没新产物。
        fake1b._artifacts = []
        rt1b._collect_artifacts()
        check("只读轮不冲掉上一轮产物",
              any(a["path"] == "sum.py" for a in rt1b.task["artifacts"]),
              rt1b.task["artifacts"])

        # 执行轮追加新产物，合并并按 path 去重（重复的 sum.py 不重复记）。
        fake1b._artifacts = [
            {"path": "new.py", "name": "new.py", "tool": "write_file"},
            {"path": "sum.py", "name": "sum.py", "tool": "edit_file"},
        ]
        rt1b._collect_artifacts()
        paths = [a["path"] for a in rt1b.task["artifacts"]]
        check("追加新产物并去重", paths == ["sum.py", "new.py"], paths)

        # 4.2 回炉到上限 → blocked
        evs2 = []
        fake2 = FakeAgent()
        rt2 = Runtime(fake2, emit=lambda e: evs2.append(e),
                      limits={**limits, "max_rework": 1})
        rt2.start("修一个不存在的文件", "s2")
        rt2.advance()                                  # planning → awaiting
        rt2.confirm_acceptance([{"kind": "file", "path": "nope.py"}])
        rt2.advance()                                  # running → checking
        rt2.advance()                                  # checking → rework
        check("首轮未过 → rework", rt2.task["state"] == taskmod.REWORK, rt2.task["state"])
        rt2.advance()                                  # rework → running
        rt2.advance()                                 # running → checking
        rt2.advance()                                  # checking → blocked
        check("回炉触顶 → blocked", rt2.task["state"] == taskmod.BLOCKED,
              rt2.task["state"])
        check("回炉记到 1", rt2.task["rework"] == 1, rt2.task["rework"])

        # 4.2c 执行轮记账刀步骤状态回写任务账：恢复旧任务时计划栏能看到真实
        # 完成 / 在做，而不是规划期全 todo；本轮没记账刀则沿用规划期计划。
        evs3 = []
        fake3 = FakeAgent()
        fake3._plan_steps = [
            {"text": "摸底", "state": "done"},
            {"text": "动手", "state": "doing"},
        ]
        rt3 = Runtime(fake3, emit=lambda e: evs3.append(e), limits=limits)
        rt3.start("回写计划测试", "s3")
        rt3.advance()                                  # planning → awaiting
        rt3.confirm_acceptance([{"kind": "file", "path": "x.py"}])
        rt3.advance()                                  # running → checking
        check("执行轮 _plan_steps 回写任务账",
              rt3.task["plan"] == fake3._plan_steps, rt3.task["plan"])

        # 4.2b STUCK 死循环护栏接线：同一动作 + 同一报错连续 N 次 → 触顶 blocked。
        print("== 4.2b STUCK 护栏接线 ==")
        limits_stuck = {**limits, "max_rework": 99, "max_stuck": 3, "max_empty": 99}

        def stuck_trace():
            return [{"name": "run_shell", "ok": False, "kind": "runtime",
                     "brief": "AssertionError: expected 1 got 2 at /tmp/a.py:42",
                     "paths": [], "ts": 0.0}]

        # 连续三轮相同工具 + 相同归一化报错 → stuck_count 累加，触顶判 STUCK。
        evs_s = []
        fake_s = FakeAgent()
        fake_s._trace = stuck_trace()
        rt_s = Runtime(fake_s, emit=lambda e: evs_s.append(e), limits=limits_stuck)
        rt_s.start("反复修一个报错", "sstuck")
        rt_s.advance()                                  # planning → awaiting
        rt_s.confirm_acceptance([{"kind": "file", "path": "x.py"}])

        rt_s.advance()                                  # running → checking（轮1）
        check("首轮记一次 stuck", rt_s.task["guard"]["stuck_count"] == 1,
              rt_s.task["guard"])
        # 回炉：checking 未过 → rework → running，再喂相同指纹。
        rt_s.advance()                                  # checking → rework
        rt_s.advance()                                  # rework → running
        rt_s.advance()                                  # running → checking（轮2）
        check("次轮相同指纹累加", rt_s.task["guard"]["stuck_count"] == 2,
              rt_s.task["guard"])
        rt_s.advance()                                  # checking → rework
        rt_s.advance()                                  # rework → running
        rt_s.advance()                                  # running → checking（轮3）
        check("三轮相同指纹累加到 3", rt_s.task["guard"]["stuck_count"] == 3,
              rt_s.task["guard"])
        rt_s.advance()                                  # checking 再过护栏 → blocked
        check("触顶后 blocked", rt_s.task["state"] == taskmod.BLOCKED,
              rt_s.task["state"])
        stuck_ev = [e for e in evs_s if e["type"] == "guard"]
        check("抛了 STUCK 护栏事件",
              any(e["kind"] == "stuck" for e in stuck_ev),
              [e.get("kind") for e in stuck_ev])

        # 换动作 / 换报错 → 计数归零，不触顶。
        evs_x = []
        fake_x = FakeAgent()
        fake_x._trace = [{"name": "read_file", "ok": True, "kind": "runtime",
                          "brief": "", "paths": [], "ts": 0.0}]
        rt_x = Runtime(fake_x, emit=lambda e: evs_x.append(e), limits=limits_stuck)
        rt_x.start("换路子", "sx")
        rt_x.advance()
        rt_x.confirm_acceptance([{"kind": "file", "path": "x.py"}])
        rt_x.advance()                                  # running → checking
        check("成功动作不涨 stuck", rt_x.task["guard"]["stuck_count"] == 0,
              rt_x.task["guard"])

        # 本轮无工具调用、无失败条目 → 空指纹，不臆造死循环，计数不涨。
        evs_e = []
        fake_e = FakeAgent()
        fake_e._trace = []
        rt_e = Runtime(fake_e, emit=lambda e: evs_e.append(e), limits=limits_stuck)
        rt_e.start("空转", "se")
        rt_e.advance()
        rt_e.confirm_acceptance([{"kind": "file", "path": "x.py"}])
        rt_e.advance()                                  # running → checking
        check("空指纹计数保持 0", rt_e.task["guard"]["stuck_count"] == 0,
              rt_e.task["guard"])

        # 归一化：路径 / 数字不同但报错关键词相同，应判同一指纹。
        from core.autonomous.runtime import _stuck_key, _norm_brief
        k1 = _stuck_key([{"name": "run_shell", "ok": False,
                          "brief": "Error: cannot open /tmp/a.py line 12"}])
        k2 = _stuck_key([{"name": "run_shell", "ok": False,
                          "brief": "Error: cannot open /tmp/b.py line 99"}])
        check("路径/数字归一后同指纹", k1 == k2, (k1, k2))
        k3 = _stuck_key([{"name": "run_shell", "ok": False,
                          "brief": "Error: permission denied"}])
        check("换报错关键词判不同指纹", k1 != k3, (k1, k3))
        check("归一化去路径数字",
              _norm_brief("Error: cannot open /tmp/a.py line 12") ==
              "error: cannot open line", _norm_brief("Error: cannot open /tmp/a.py line 12"))
        check("空指纹", _stuck_key([]) == "" and _stuck_key(None) == "")

        # 4.2c agent.run 抛异常 → 兜底 FAILED 不抛穿；终止原因落摘要，发收口事件。
        evs_fail = []

        class _Boom(FakeAgent):
            def run(self):
                raise ConnectionError("远端断连")

        rt_fail = Runtime(_Boom(), emit=lambda e: evs_fail.append(e), limits=limits_stuck)
        rt_fail.start("断连任务", "sf")
        rt_fail.advance()
        rt_fail.confirm_acceptance([{"kind": "file", "path": "x.py"}])
        rt_fail.advance()
        check("异常兜底 FAILED", rt_fail.task["state"] == taskmod.FAILED, rt_fail.task["state"])
        check("异常原因落摘要", "断连" in rt_fail.task["result"]["summary"],
              rt_fail.task["result"]["summary"])
        check("异常终态发收口事件",
              any(e["type"] == events.TASK_DONE for e in evs_fail),
              [e["type"] for e in evs_fail])

        # 4.3 终态不再推进
        before = rt2.task["state"]
        rt2.advance()
        check("终态不动", rt2.task["state"] == before, rt2.task["state"])

        # 4.3b 确认验收标准时跑体检：不可执行判据的问题落账可见（5.1）
        rt_v = Runtime(FakeAgent(), emit=None, limits=limits)
        rt_v.start("体检任务", "sv")
        rt_v.advance()                                  # planning → awaiting
        rt_v.confirm_acceptance([{"kind": "file"}])     # 缺 path
        check("不可执行判据问题落账",
              bool(rt_v.task["acceptance_issues"])
              and "path" in rt_v.task["acceptance_issues"][0]["msg"],
              rt_v.task["acceptance_issues"])

        # 4.4 恢复存盘账（4.1）：装回状态与产物核对，不自动重发目标
        print("== 4.4 存盘账恢复 ==")
        rec = taskmod.new("中途关掉的活", "srec")
        rec["state"] = taskmod.RUNNING
        rec["round"] = 2
        rec["artifacts"] = [{"path": "good.py", "name": "good.py"},
                            {"path": "ghost.py", "name": "ghost.py"}]
        taskmod.save(rec)

        fake_rec = FakeAgent()
        fake_rec.session.mode = "chat"
        rt_rec = Runtime(fake_rec, emit=lambda e: None, limits=limits,
                         work_dir=str(tmp))
        loaded = rt_rec.load(rec["id"])
        check("恢复后状态保留", loaded["state"] == taskmod.RUNNING
              and loaded["round"] == 2, loaded["state"])
        check("恢复后置自治会话模式", fake_rec.session.mode == "autonomous",
              fake_rec.session.mode)
        check("恢复不自动跑 Agent", fake_rec.run_calls == 0, fake_rec.run_calls)
        check("恢复核对出产物",
              len(rt_rec.resume_check["present"]) == 1
              and len(rt_rec.resume_check["missing"]) == 1,
              rt_rec.resume_check)

        # 终态账不接
        done_rec = taskmod.new("收尾的活", "sdone")
        done_rec["state"] = taskmod.DONE
        taskmod.save(done_rec)
        raised = False
        try:
            Runtime(FakeAgent(), emit=None, limits=limits).load(done_rec["id"])
        except ValueError:
            raised = True
        check("终态账拒绝恢复", raised)

        # 计时现状观察（§8 待拍板）：恢复后 guard.started 沿用账内首次启动时间，
        # 本轮不重置；跨会话隔段时间恢复可能立即撞 max_seconds，留待真机观察后定。
        rec_started = loaded["guard"]["started"]
        check("恢复后 started 沿用首次启动时间（现状不重置）",
              rec_started == rt_rec.task["guard"]["started"] and rec_started > 0,
              rec_started)

        taskmod.delete(rec["id"])
        taskmod.delete(done_rec["id"])

        # 4.5 续跑提示带已落产物与验收证据（防重复副作用操作）
        print("== 4.5 续跑产物/证据可见性 ==")

        def last_user(agent) -> str:
            for m in reversed(agent.session.messages):
                if m.get("role") == "user":
                    return m.get("content", "")
            return ""

        # 构造一条已有产物 + 未过证据的账，恢复后首次执行轮消息应带前缀。
        h = taskmod.new("接着上次做", "shint")
        h["state"] = taskmod.RUNNING
        h["round"] = 1
        h["artifacts"] = [
            {"path": "src/main.py", "name": "main.py", "tool": "write_file"},
            {"path": "tests/test_main.py", "name": "test_main.py", "tool": "write_file"},
        ]
        h["evidence"] = [
            {"index": 0, "kind": "tests", "ok": False, "evidence": "1 failed", "bad": "断言 1 == 2 不成立"},
            {"index": 1, "kind": "file", "ok": True, "evidence": "文件存在", "bad": ""},
        ]
        taskmod.save(h)

        fake_h = FakeAgent()
        rt_h = Runtime(fake_h, emit=lambda e: None, limits=limits, work_dir=str(tmp))
        rt_h.load(h["id"])
        rt_h.advance()                                   # running → checking
        msg_h = last_user(fake_h)
        check("续跑消息含已落产物路径", "src/main.py" in msg_h and "tests/test_main.py" in msg_h,
              msg_h)
        check("续跑消息带未过项摘要", "断言 1 == 2 不成立" in msg_h, msg_h)
        check("续跑消息带已通过项", "已通过项" in msg_h, msg_h)
        # 回炉坏项主体仍由 _rework_message 给出，前缀不吞掉它
        check("回炉坏项主体保留", "上一轮验收没通过" in msg_h, msg_h)

        # 无产物、无证据 → 不带产物段 / 证据段，消息回落到主体。
        h2 = taskmod.new("全新接着做", "shint2")
        h2["state"] = taskmod.RUNNING
        h2["round"] = 1
        taskmod.save(h2)
        fake_h2 = FakeAgent()
        rt_h2 = Runtime(fake_h2, emit=lambda e: None, limits=limits, work_dir=str(tmp))
        rt_h2.load(h2["id"])
        rt_h2.advance()
        msg_h2 = last_user(fake_h2)
        check("无产物不带产物段", "已落产物" not in msg_h2, msg_h2)
        check("无证据不带证据段", "最近验收" not in msg_h2, msg_h2)
        check("空 hint 不加多余空行", not msg_h2.startswith("\n"), msg_h2)

        # 产物超 10 条只列前 10 并提示其余略过。
        h3 = taskmod.new("多产物", "shint3")
        h3["state"] = taskmod.RUNNING
        h3["round"] = 1
        h3["artifacts"] = [{"path": f"f{i}.py", "name": f"f{i}.py"} for i in range(12)]
        taskmod.save(h3)
        fake_h3 = FakeAgent()
        rt_h3 = Runtime(fake_h3, emit=lambda e: None, limits=limits, work_dir=str(tmp))
        rt_h3.load(h3["id"])
        rt_h3.advance()
        msg_h3 = last_user(fake_h3)
        check("产物列前 10", "f0.py" in msg_h3 and "f9.py" in msg_h3, msg_h3)
        check("超出部分提示略过", "其余 2 项略" in msg_h3, msg_h3)

        taskmod.delete(h["id"])
        taskmod.delete(h2["id"])
        taskmod.delete(h3["id"])

        # 4.6 回炉未过项带失败类别标签，证据原文紧随不改写
        print("== 4.6 回炉类别标签 ==")
        rw = taskmod.new("归类回炉", "srw")
        rw["state"] = taskmod.REWORK
        rw["evidence"] = [
            {"index": 0, "kind": "tests", "ok": False,
             "evidence": "exit=1\nAssertionError: 1 == 2", "bad": "输出含失败标记：failed"},
            {"index": 1, "kind": "file", "ok": False,
             "evidence": "文件不存在：miss.py", "bad": "文件不存在：miss.py"},
        ]
        taskmod.save(rw)
        fake_rw = FakeAgent()
        rt_rw = Runtime(fake_rw, emit=lambda e: None, limits=limits, work_dir=str(tmp))
        rt_rw.load(rw["id"])
        msg_rw = rt_rw._rework_message()
        check("测试失败标签进回炉消息", "【测试失败】" in msg_rw, msg_rw)
        check("产物缺失标签进回炉消息", "【产物缺失】" in msg_rw, msg_rw)
        check("证据原文保留", "AssertionError: 1 == 2" in msg_rw, msg_rw)
        check("回炉主体引导句保留", "上一轮验收没通过" in msg_rw, msg_rw)
        taskmod.delete(rw["id"])

        # 坏账条目（非 dict）遍历不抛穿：产物收集 / 清理目录 / 回炉消息 / 续跑提示。
        bad = taskmod.new("坏账遍历", "sbad")
        bad["state"] = taskmod.RUNNING
        (tmp / "good_bad.py").write_text("x = 1\n", encoding="utf-8")
        bad["artifacts"] = [{"path": "good_bad.py", "name": "good_bad.py"}, "字符串", None, 9]
        bad["evidence"] = [{"index": 0, "kind": "file", "ok": False,
                            "evidence": "e", "bad": "b"}, "串", None]
        taskmod.save(bad)
        fake_bad = FakeAgent()
        rt_bad = Runtime(fake_bad, emit=lambda e: None, limits=limits, work_dir=str(tmp))
        rt_bad.load(bad["id"])
        raised = False
        try:
            rt_bad._collect_artifacts()
            rt_bad._cleanup_tmp()
            rt_bad._rework_message()
            rt_bad._resume_hint()
        except Exception as e:
            raised = True
            print("  坏账遍历抛穿：", e)
        check("坏账产物/证据条目遍历不抛穿", not raised, "")
        check("坏账产物条目被跳过、正常条目保留",
              len(rt_bad.task["artifacts"]) == 1
              and rt_bad.task["artifacts"][0]["path"] == "good_bad.py",
              rt_bad.task["artifacts"])
        taskmod.delete(bad["id"])

        # 4.7 终态交付摘要汇总落账（5.5）
        print("== 4.7 终态交付摘要 ==")
        rep = taskmod.new("收尾任务", "srep")
        rep["state"] = taskmod.RUNNING
        (tmp / "src").mkdir(exist_ok=True)
        (tmp / "src" / "a.py").write_text("x = 1\n", encoding="utf-8")
        rep["artifacts"] = [{"path": "src/a.py", "name": "a.py"},
                            {"path": "tests/test_a.py", "name": "test_a.py"}]
        (tmp / "tests").mkdir(exist_ok=True)
        (tmp / "tests" / "test_a.py").write_text("def test_x(): assert 1\n", encoding="utf-8")
        rep["evidence"] = [
            {"index": 0, "kind": "file", "ok": True, "evidence": "存在且非空"},
        ]
        rep["result"]["bad"] = []
        # 模型收尾漏刷计划：残留 doing / todo，收口兜底应收成 done；skip 保留。
        rep["plan"] = [
            {"text": "摸底", "state": "doing"},
            {"text": "动手", "state": "todo"},
            {"text": "跳过项", "state": "skip"},
        ]
        taskmod.save(rep)
        evs_rep = []
        fake_rep = FakeAgent()
        fake_rep._plan_steps = [dict(s) for s in rep["plan"]]
        rt_rep = Runtime(fake_rep, emit=lambda e: evs_rep.append(e),
                         limits=limits, work_dir=str(tmp))
        rt_rep.load(rep["id"])
        rt_rep.confirm_acceptance([{"kind": "file", "path": "src/a.py"}])
        rt_rep.task["acceptance"] = [{"kind": "file", "path": "src/a.py"}]
        rt_rep.advance()                               # running → checking
        rt_rep.advance()                               # checking → done
        check("终态账落交付摘要", bool(rt_rep.task["result"].get("report")),
              rt_rep.task["result"])
        rep_text = rt_rep.task["result"]["report"]
        check("摘要含产物路径", "src/a.py" in rep_text and "tests/test_a.py" in rep_text,
              rep_text)
        check("摘要记全部通过", "全部通过" in rep_text, rep_text)
        check("终态兜底：开放步骤收成 done",
              rt_rep.task["plan"][0]["state"] == "done"
              and rt_rep.task["plan"][1]["state"] == "done",
              rt_rep.task["plan"])
        check("终态兜底：skip 跳过项原样保留",
              rt_rep.task["plan"][2]["state"] == "skip", rt_rep.task["plan"])
        check("终态兜底：agent 留存同步为收口态",
              rt_rep.agent._plan_steps == rt_rep.task["plan"],
              rt_rep.agent._plan_steps)
        plan_ev = next((e for e in evs_rep if e["type"] == events.PLAN), None)
        check("终态兜底：回灌 PLAN 刷新界面计划树",
              bool(plan_ev) and plan_ev["steps"][0]["state"] == "done"
              and plan_ev["steps"][1]["state"] == "done"
              and plan_ev["steps"][2]["state"] == "skip",
              plan_ev)

        # 4.7b 执行概览：步数 / 工具耗时 / 失败步骤 / 触碰文件进摘要。
        rt_rep.agent._trace = [
            {"name": "write_file", "ok": True, "kind": "runtime",
             "brief": "已写入", "paths": ["src/a.py"], "elapsed": 0.42, "ts": 0.0},
            {"name": "run_shell", "ok": False, "kind": "tests",
             "brief": "AssertionError: x", "paths": [], "elapsed": 1.2, "ts": 0.0},
        ]
        rep_ov = rt_rep._build_report()
        check("概览记步数与耗时",
              "执行概览：2 步，工具耗时 1.62s" in rep_ov, rep_ov)
        check("概览列失败步骤（工具名 + 归类）",
              "失败步骤" in rep_ov and "run_shell" in rep_ov and "tests" in rep_ov,
              rep_ov)
        check("概览列触碰文件",
              "本轮触碰文件" in rep_ov and "src/a.py" in rep_ov, rep_ov)

        # 非终态（REWORK）：摘要不提前落，等进终态再汇总。
        rep2 = taskmod.new("未过收尾", "srep2")
        rep2["state"] = taskmod.REWORK
        rep2["artifacts"] = [{"path": "src/b.py", "name": "b.py"}]
        rep2["evidence"] = [
            {"index": 0, "kind": "tests", "ok": False, "evidence": "exit=1",
             "bad": "输出含失败标记：failed"},
        ]
        rep2["result"]["bad"] = ["#1 [tests] 输出含失败标记：failed"]
        taskmod.save(rep2)
        fake_rep2 = FakeAgent()
        rt_rep2 = Runtime(fake_rep2, emit=lambda e: None, limits=limits, work_dir=str(tmp))
        rt_rep2.load(rep2["id"])
        check("非终态摘要不提前落",
              not rt_rep2.task["result"].get("report"), rt_rep2.task["result"])

        # 无产物、无证据的终态：摘要不出现产物段 / 证据段。
        rep3 = taskmod.new("空收尾", "srep3")
        rep3["state"] = taskmod.RUNNING
        taskmod.save(rep3)
        fake_rep3 = FakeAgent()
        evs_rep3 = []
        rt_rep3 = Runtime(fake_rep3, emit=lambda e: evs_rep3.append(e),
                           limits=limits, work_dir=str(tmp))
        rt_rep3.load(rep3["id"])
        rt_rep3.stop()                                 # stopped 终态
        rep3_text = rt_rep3.task["result"].get("report", "")
        check("无产物终态摘要无产物段", "交付产物" not in rep3_text, rep3_text)
        check("无证据终态摘要无判据段", "验收判据" not in rep3_text, rep3_text)
        # 停止路径与其他终态同口径：发 TASK_DONE 终态事件（观察窗翻收口态、
        # 前端收结束信号），不再只靠 worker finally 兜底。
        check("停止路径发终态 TASK_DONE",
              any(e["type"] == events.TASK_DONE and e["state"] == taskmod.STOPPED
                  for e in evs_rep3), [e.get("type") for e in evs_rep3])
        rt_rep3.stop()                                 # 已终态重复停不重发
        check("终态重复停止不重复发事件",
              sum(e["type"] == events.TASK_DONE for e in evs_rep3) == 1,
              [e.get("type") for e in evs_rep3])

        taskmod.delete(rep["id"])
        taskmod.delete(rep2["id"])
        taskmod.delete(rep3["id"])

    finally:
        taskmod._OVERRIDE_DIR = saved_dir
        registry.WORK_DIR = saved_work
        projects.PATH = saved_proj
        pending.PATH = saved_pending
        config.load = saved_config_load
        for f in tmp.rglob("*"):
            if f.is_file():
                f.unlink()
        for d in sorted(tmp.rglob("*"), reverse=True):
            try:
                d.rmdir()
            except OSError:
                pass

    print(f"\n{passed} 通过 / {failed} 失败")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
