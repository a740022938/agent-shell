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

from core import jobs                                   # noqa: E402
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
        out = jtools.job_flow("轻流程")
        check("没给时间要提醒", "没说什么时候跑" in out, out[:80])
        out = jtools.job_flow("轻流程", at="09:00", every_minutes=5)
        check("给了两个时间要拦", "只能给一个" in out, out[:80])
        out = jtools.job_flow("轻流程", every_minutes=30, title="半小时一次")
        check("建成功并说第一次何时", "已排上" in out and "j1" in out, out[:100])
        out = jtools.job_list()
        check("列表带状态和描述", "j1" in out and "流程" in out, out[:120])
        out = jtools.job_watch("记事本", mode="乱写")
        check("watch 模式乱写被拦", "change 或 settle" in out, out[:60])
        out = jtools.job_remove("j1")
        check("删掉报成功", "已删掉" in out, out)
        check("删完列表空了", "没有后台任务" in jtools.job_list())

    finally:
        jobs.FILE = saved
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
