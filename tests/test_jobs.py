"""后台任务（定时跑流程 / 盯窗口）的回归测试。

画面比较用合成图，不依赖真实截屏——要测的是「变了没有」这个判断，
而不是系统截图的稳定性（那个 test_desktop 已经测过）。

跑法：venv\\Scripts\\python.exe tests\\test_jobs.py
"""
from __future__ import annotations

import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core import jobs, probes                              # noqa: E402
from core.tools.builtin import jobs as jtools           # noqa: E402


def pic(kind: str):
    """两张布局明显不同的图，用来模拟「窗口画面变了」。"""
    from PIL import Image, ImageDraw

    im = Image.new("L", (240, 140), 20)
    d = ImageDraw.Draw(im)
    if kind == "a":
        d.rectangle([10, 10, 110, 130], fill=235)
        d.rectangle([130, 20, 230, 60], fill=120)
    else:
        d.rectangle([10, 10, 60, 130], fill=235)
        for y in range(20, 130, 16):
            d.rectangle([80, y, 230, y + 8], fill=200)
    return im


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

    tmp = Path(tempfile.mkdtemp(prefix="jobs-test-"))
    saved = jobs.FILE
    saved_pending = jobs.PENDING_FILE
    jobs.FILE = tmp / "jobs.json"

    real_grab = jobs.grab_window
    state = {"img": pic("a"), "why": None}

    def fake_grab(title):
        if state["why"]:
            raise LookupError(state["why"])
        return state["img"], title

    try:
        def tick_now(sc):
            """把任务的下次时间清零再 tick——测试里不真等那 5 秒。"""
            items = jobs.load()
            for it in items:
                it["next_ts"] = 0
            jobs.save_all(items)
            sc.tick()

        print("== 1. 时间计算 ==")
        now = time.time()
        e = jobs.next_time({"type": "every", "seconds": 60}, now)
        check("every 60 秒", abs(e - (now + 60)) < 1, e - now)
        check("every 太快被抬到 5 秒", abs(jobs.next_time({"type": "every", "seconds": 1}, now)
                                           - (now + jobs.MIN_GAP)) < 1)
        d = jobs.next_time({"type": "daily", "at": "09:00"}, now)
        check("daily 落在未来且是整点", d > now and time.strftime("%H:%M",
              time.localtime(d)) == "09:00", time.strftime("%m-%d %H:%M", time.localtime(d)))
        o = jobs.next_time({"type": "once", "ts": now + 300}, now)
        check("once 原样返回", abs(o - (now + 300)) < 1)
        check("乱写的类型返回 0", jobs.next_time({"type": "???"}, now) == 0)

        print("== 2. 增删改 ==")
        j = jobs.add("flow", flow="假流程", when={"type": "every", "seconds": 60}, title="试一下")
        check("加任务拿到 id", j["id"] == "j1", j)
        check("存到文件了", len(jobs.load()) == 1)
        check("描述带流程名", "假流程" in jobs.describe(j), jobs.describe(j))
        j2 = jobs.add("watch", window="记事本", mode="settle", interval=5)
        check("第二个任务 id 排到 j2", j2["id"] == "j2", j2)
        check("watch 描述说清模式", "不变就叫" in jobs.describe(j2), jobs.describe(j2))
        check("停用", jobs.set_enabled("j1", False) and not jobs.load()[0]["enabled"])
        check("删掉", jobs.remove("j2") and len(jobs.load()) == 1)
        check("删不存在的返回 False", jobs.remove("j99") is False)
        try:
            jobs.add("flow", flow="")
            check("没给流程名要报错", False, "没抛")
        except ValueError as e:
            check("没给流程名要报错", "flow" in str(e), str(e))

        print("== 3. 画面比较 ==")
        a1, a2, b = pic("a"), pic("a"), pic("b")
        s1, s2, sb = jobs.signature(a1), jobs.signature(a2), jobs.signature(b)
        check("同一张图判没变", jobs.changed_ratio(s1, s2) < jobs.SAME_RATIO,
              jobs.changed_ratio(s1, s2))
        r = jobs.changed_ratio(s1, sb)
        check("不同布局判变了", r >= jobs.SAME_RATIO, r)
        check("指纹是 128×128", len(s1) == jobs.SIG * jobs.SIG, len(s1))

        # 只多一小块内容——这正是实测踩过的坑：dHash 看不见，逐像素比看得见
        from PIL import ImageDraw
        small = a1.copy()
        ImageDraw.Draw(small).rectangle([130, 80, 230, 110], fill=235)
        r2 = jobs.changed_ratio(s1, jobs.signature(small))
        check("只多一小块内容也能判变", r2 >= jobs.SAME_RATIO, r2)

        print("== 4. 盯屏：变了就叫（change）==")
        jobs.save_all([])
        jobs.grab_window = fake_grab
        sched = jobs.Scheduler()
        jid = jobs.add("watch", window="假窗口", mode="change", interval=5)["id"]

        state["img"] = pic("a")
        tick_now(sched)                       # 第一次：只记住底图
        check("第一次只看不报", len(jobs.load()[0].get("last") or {}) == 0)
        tick_now(sched)                       # 第二张一样：不该报
        check("没变化不报", jobs.load()[0]["enabled"] is True)
        state["img"] = pic("b")
        got = []
        sched._cb = lambda kind, title, text: got.append((kind, title, text))
        tick_now(sched)                       # 变了：报，并自动停
        check("变了就报", bool(got) and "变了" in got[0][2], got)
        check("报完自动停用", jobs.load()[0]["enabled"] is False)

        print("== 5. 盯屏：安静下来才报（settle）==")
        jobs.save_all([])
        state["img"] = pic("a")
        sched = jobs.Scheduler()
        jobs.add("watch", window="假窗口", mode="settle", settle=3, interval=5)
        got = []
        sched._cb = lambda kind, title, text: got.append(text)
        for _ in range(2):
            tick_now(sched)
        check("还没安静够不报", not got, got)
        for _ in range(2):
            tick_now(sched)
        check("连续不变后报到", bool(got) and "跑完了" in got[0], got)

        print("== 6. 盯屏：窗口不见了 ==")
        jobs.save_all([])
        state["why"] = "找不到窗口「假窗口」"
        sched = jobs.Scheduler()
        jobs.add("watch", window="假窗口", mode="change", interval=5)
        got = []
        sched._cb = lambda kind, title, text: got.append(text)
        for _ in range(3):
            tick_now(sched)
        check("连续三次找不到才说，不吵", bool(got) and "不在了" in got[0], got)
        state["why"] = None

        print("== 7. 定时跑流程（once 跑完自动停）==")
        jobs.save_all([])
        jobs.FILE = tmp / "flows.json"
        from core import flows

        saved_flows = flows.DIR
        flows.DIR = tmp / "flows"
        flows.save("轻流程", [{"do": "note"}, {"do": "wait", "seconds": 0.05}])
        job = jobs.add("flow", flow="轻流程", when={"type": "once", "ts": time.time() - 1},
                       title="试跑")
        got = []
        sched = jobs.Scheduler(lambda k, t, x: got.append((k, t, x)))
        sched.tick()
        check("跑了一次", bool(got), got)
        check("结果说跑完了", "跑完" in got[0][2], got[0][2] if got else "")
        check("once 跑完自动停", jobs.load()[0]["enabled"] is False)
        check("上次结果记下来了", bool(jobs.load()[0].get("last")),
              jobs.load()[0].get("last"))
        flows.DIR = saved_flows
        jobs.FILE = tmp / "jobs.json"

        print("== 8. 工具层 ==")
        jobs.save_all([])
        out = jtools.job_flow(flow="轻流程")
        check("没给时间要提醒", "没说什么时候跑" in out, out[:80])
        out = jtools.job_flow(flow="轻流程", at="09:00", every_minutes=5)
        check("给了两个时间要拦", "只能给一个" in out, out[:80])
        out = jtools.job_flow(flow="轻流程", every_minutes=30, title="半小时一次")
        check("建成功并说第一次何时", "已排上" in out and "j1" in out, out[:100])
        out = jtools.job_list()
        check("列表带状态和描述", "j1" in out and "流程" in out, out[:120])

        print("== 8b. 定时跑命令（action_kind=run）==")
        jobs.save_all([])
        out = jtools.job_flow(action_kind="run", every_minutes=30)
        check("run 没给 cmd 要拦", "cmd" in out, out[:80])
        out = jtools.job_flow(action_kind="flow", every_minutes=30)
        check("flow 没给流程名要拦", "flow" in out, out[:80])
        out = jtools.job_flow(action_kind="run", cmd="echo hi", every_minutes=30, title="定时整理")
        check("定时命令建成功", "已排上" in out and "j1" in out, out[:120])
        r = jobs.load()[0]
        check("落账成 run 任务且带调度", r["kind"] == "run" and r.get("when", {}).get("type") == "every", r)
        check("描述说清每 30 分钟", "30 分钟" in jobs.describe(r), jobs.describe(r))
        out = jtools.job_flow(action_kind="run", cmd="echo hi", at="09:00")
        check("daily 定时命令也建得上", "已排上" in out, out[:120])
        for extra in jobs.load()[1:]:  # 清掉 daily 用例残留，只留 j1 给后面删除核对
            jobs.remove(extra["id"])
        out = jtools.job_watch("记事本", mode="乱写")
        check("watch 模式乱写被拦", "change 或 settle" in out, out[:60])
        out = jtools.job_remove("j1")
        check("删掉报成功", "已删掉" in out, out)
        check("删完列表空了", "没有后台任务" in jtools.job_list())

        out = jtools.job_watch(signal="proc_gone", target="zzz_nope")
        check("非画面 watch 建账", "j" in out and "盯" in out, out)
        out = jtools.job_wait(signal="port_closed", action_kind="run", port=59999,
                              cmd="echo hi")
        check("wait 事件触发建账", "j" in out and "等" in out, out)
        out = jtools.job_wait(signal="file_exists", action_kind="")
        check("wait 动作类型乱写被拦", "flow 或 run" in out, out)
        jtools.job_run("echo hi", retries=2, retry_delay=10, next="j9")
        r = jobs.load()[-1]
        check("run 重试次数与接力落账", r["retries"] == 2 and r["next"] == "j9", r)

        print("== 9. 探测器：非画面信号 ==")
        import socket
        # 文件出现 / 改动
        f = tmp / "probe.txt"
        hit, detail, _ = probes.evaluate({"type": "file_exists", "target": str(f)}, None)
        check("文件还没出现 → 不命中", not hit, detail)
        f.write_text("hello", encoding="utf-8")
        hit, _, _ = probes.evaluate({"type": "file_exists", "target": str(f)}, None)
        check("文件出现 → 命中", hit, detail)
        hit, _, base = probes.evaluate({"type": "file_changed", "target": str(f)}, None)
        check("file_changed 第一轮只记基线", not hit and base, (hit, base))
        f.write_text("hello-world-longer", encoding="utf-8")
        hit, detail, _ = probes.evaluate({"type": "file_changed", "target": str(f)}, base)
        check("文件改动 → 命中", hit, detail)

        # 目录不再增长（下载/拷贝完）
        d = tmp / "probe_dir"
        d.mkdir(exist_ok=True)
        hit, _, base = probes.evaluate({"type": "dir_idle", "target": str(d)}, None)
        check("dir_idle 第一轮只记基线", not hit and base, (hit, base))
        hit, _, _ = probes.evaluate({"type": "dir_idle", "target": str(d)}, base)
        check("没再涨 → 安静下来命中", hit, "")
        (d / "new.bin").write_bytes(b"x" * 10)
        hit, _, base2 = probes.evaluate({"type": "dir_idle", "target": str(d)}, base)
        check("还在涨 → 不命中", not hit, "")
        hit, _, _ = probes.evaluate({"type": "dir_idle", "target": str(d)}, base2)
        check("新一轮不再涨 → 命中", hit, "")

        # 端口：起一个临时监听口测 open；closed 用一个保证空闲的端口
        ls = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        ls.bind(("127.0.0.1", 0))
        ls.listen(1)
        port = ls.getsockname()[1]
        hit, _, _ = probes.evaluate({"type": "port_open", "port": port}, None)
        check("监听端口 open 命中", hit, "")
        ls.close()
        hit, _, _ = probes.evaluate({"type": "port_closed", "port": 59999}, None)
        check("空闲端口 closed 命中", hit, "")
        hit, _, _ = probes.evaluate({"type": "port_open", "port": 59999}, None)
        check("空闲端口 open 不命中", not hit, "")

        # 进程：一个肯定不存在的名字
        hit, _, _ = probes.evaluate({"type": "proc_gone", "target": "zzz_no_such_proc_xyz"}, None)
        check("不存在的进程 gone 命中", hit, "")
        hit, _, _ = probes.evaluate({"type": "proc_present", "target": "zzz_no_such_proc_xyz"}, None)
        check("不存在的进程 present 不命中", not hit, "")

        # 窗口探测走 desktop.find_window，打桩不依赖真实桌面
        real_find = probes.desktop.find_window
        probes.desktop.find_window = lambda needle, exact=False: None
        hit, _, _ = probes.evaluate({"type": "window_present", "target": "记事本"}, None)
        check("窗口找不到 present 不命中", not hit, "")
        hit, _, _ = probes.evaluate({"type": "window_gone", "target": "记事本"}, None)
        check("窗口找不到 gone 命中", hit, "")
        probes.desktop.find_window = real_find

        hit, detail, _ = probes.evaluate({"type": "???"}, None)
        check("未知类型不命中且不炸", not hit and "不认识" in detail, detail)

        print("== 10. 失败重试判定 ==")
        sc = jobs.Scheduler()
        j = {"id": "jx", "retries": 2, "attempt": 0, "retry_delay": 30, "last": {}}
        again = sc._retry_or_stop(j, time.time(), False, "崩了")
        check("还有额度 → 待重试", again and j["attempt"] == 1 and j["enabled"], j)
        again = sc._retry_or_stop(j, time.time(), False, "崩了")
        check("第二次仍有待重试", again and j["attempt"] == 2, j)
        again = sc._retry_or_stop(j, time.time(), False, "崩了")
        check("到上限不再重试", not again, j)
        again = sc._retry_or_stop(j, time.time(), True, "成了")
        check("成功清零重试次数", again is False and j["attempt"] == 0, j)

        print("== 11. 任务接力：成了拉起下一条 ==")
        saved_flows2 = flows.DIR
        flows.DIR = tmp / "flows2"
        flows.save("接力流程", [{"do": "note"}])
        b = jobs.add("flow", flow="接力流程", when={"type": "once"}, enabled=False, title="乙")
        a = jobs.add("flow", flow="接力流程", when={"type": "once"}, next=b["id"], title="甲")
        ev = []
        sc2 = jobs.Scheduler(lambda k, t, x: ev.append((k, t, x)))
        pending = jobs.load()
        for it in pending:
            it["next_ts"] = 0
        jobs.save_all(pending)
        sc2.tick()
        b2 = next(x for x in jobs.load() if x["id"] == b["id"])
        check("甲成功后乙被启用", b2["enabled"] is True, b2)
        check("乙排到马上起跑", b2["next_ts"] <= time.time() + jobs.MIN_GAP + 1, b2)
        flows.DIR = saved_flows2

        print("== 12. wait 事件触发 / 非画面 watch ==")
        jobs.save_all([])
        act = {"kind": "flow", "flow": "接力流程", "vars": {}}
        jobs.add("wait", cond={"type": "proc_gone", "target": "zzz_nope"},
                 action=act, interval=5)
        ev = []
        sc3 = jobs.Scheduler(lambda k, t, x: ev.append((k, t, x)))
        pending = jobs.load()
        for it in pending:
            it["next_ts"] = 0
        jobs.save_all(pending)
        sc3.tick()
        check("wait 命中后停用", not jobs.load()[0]["enabled"], jobs.load()[0])
        check("wait 发了通知事件", any(e[0] == "watch" for e in ev), ev)

        jobs.save_all([])
        jobs.add("watch", cond={"type": "proc_gone", "target": "zzz_nope"}, interval=5)
        ev = []
        sc4 = jobs.Scheduler(lambda k, t, x: ev.append((k, t, x)))
        pending = jobs.load()
        for it in pending:
            it["next_ts"] = 0
        jobs.save_all(pending)
        sc4.tick()
        check("非画面 watch 命中停用", not jobs.load()[0]["enabled"], jobs.load()[0])
        check("非画面 watch 发了事件", any(e[0] == "watch" for e in ev), ev)

        print("== 13. 旧账目兼容（无新字段）==")
        jobs.save_all([{"id": "j9", "kind": "run", "title": "老任务",
                        "cmd": "echo hi", "state": "done"}])
        legacy = jobs.load()[0]
        d = jobs.describe(legacy)
        check("老账目 describe 不炸且带名字", "老任务" in d, d)
        check("老账目缺省不重试", int(legacy.get("retries", 0)) == 0, legacy)

        print("== 14. 跑完的活给模型留一份（待播报）==")
        jobs.PENDING_FILE = tmp / "jobs_pending.json"
        jobs.take_pending()                       # 先清干净
        jobs.push_pending("run", "压 4K", "退出码 0\n完成", jid="j1")
        jobs.push_pending("watch", "盯窗口", "变了", jid="j2")
        got = jobs.take_pending()
        check("watch 不进待播报", len(got) == 1, got)
        check("run 的 id 与标题都在",
              bool(got) and got[0]["id"] == "j1" and got[0]["title"] == "压 4K", got)
        check("取走即清，不重复喂", jobs.take_pending() == [], "又拿回来了")

        sch = jobs.Scheduler(None)
        sch._emit("fail", "装 A", "错误 1603：致命错误", jid="j9")
        sch._emit("watch", "盯记事本", "画面变了")
        got = jobs.take_pending()
        check("调度器 emit 时自动记一条", len(got) == 1 and got[0]["kind"] == "fail", got)
        check("失败也带上了 id", bool(got) and got[0]["id"] == "j9", got)

        # 父路径是个文件 → 目录建不出来，落盘必失败；这一刻不能把任务带下水
        jobs.PENDING_FILE = tmp / "jobs.json" / "p.json"
        jobs.push_pending("run", "写不进", "x", jid="j3")
        check("落盘失败也不炸，取回是空表", jobs.take_pending() == [], "炸了")

    finally:
        jobs.FILE = saved
        jobs.PENDING_FILE = saved_pending
        jobs.grab_window = real_grab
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
