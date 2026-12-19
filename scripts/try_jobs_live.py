"""真机验证：后台任务真的会自己动。

两件事一次验完：
  1. 盯屏——记事本开着，我改一下画面，后台应该自己发现并报「变了」
  2. 定时——排一个几分钟后跑的流程，到点它自己跑完并报结果

不等真实到点：flow 任务直接排 4 秒后，watch 的间隔用最小值 5 秒。
"""
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import desktop, jobs  # noqa: E402

checks = []
EVENTS = []


def chk(name, ok, detail=""):
    checks.append(bool(ok))
    print(("  ok  " if ok else "  NG  ") + name + (f"   [{detail}]" if detail else ""))


def on_event(kind, title, text):
    EVENTS.append((kind, title, text))
    head = text.strip().splitlines()[0] if text.strip() else ""
    print(f"    ← 后台报：{kind} / {title} / {head[:70]}")


def main():
    # 从干净的表开始，别把调试残留带进来
    for j in jobs.load():
        jobs.remove(j["id"])

    subprocess.run(["taskkill", "/F", "/IM", "notepad.exe"],
                   capture_output=True, timeout=10)
    time.sleep(0.4)

    sched = jobs.Scheduler(on_event)
    sched.start()

    print("\n— 1. 开记事本 —")
    subprocess.Popen(["notepad.exe"])
    time.sleep(2.6)
    d = desktop.find_window("记事本")
    chk("记事本开着", bool(d), d)
    if not d:
        return 1

    print("\n— 2. 排一个盯屏任务（变了就叫）—")
    w = jobs.add("watch", window="记事本", mode="change", interval=5,
                 title="盯记事本")
    print(f"    {jobs.describe(w)}，下一次 {time.strftime('%H:%M:%S', time.localtime(w['next_ts']))}")
    print("    等它先取一次底图…")
    time.sleep(6.5)

    print("\n— 3. 改画面（打一句字进去）—")
    desktop.focus(d["hwnd"])
    time.sleep(0.5)
    desktop.type_text("画面变了没有")
    time.sleep(7)

    watch_events = [e for e in EVENTS if e[0] == "watch"]
    chk("后台自己报了「变了」",
        any("变了" in e[2] for e in watch_events), watch_events)
    chk("报完自动停用", not any(j["enabled"] for j in jobs.load()
                                if j["kind"] == "watch"))

    print("\n— 4. 排一个 4 秒后跑的流程任务 —")
    f = jobs.add("flow", flow="记事本写一句",
                 when={"type": "once", "ts": time.time() + 4},
                 vars={"内容": "定时跑通了"}, title="试跑流程")
    print(f"    {jobs.describe(f)}")
    time.sleep(14)

    flow_events = [e for e in EVENTS if e[0] == "flow"]
    chk("到点自己跑完了", bool(flow_events), flow_events)
    chk("报告说 7 步全成",
        bool(flow_events) and "跑完了" in flow_events[0][2], flow_events)
    try:
        clip = desktop.clipboard_get()
    except Exception as e:                          # noqa: BLE001
        clip = f"(读不了 {e})"
    chk("剪贴板里真是流程打的那句", "定时跑通了" in clip.replace(" ", ""), repr(clip[:40]))

    jobs_after = jobs.load()
    chk("once 跑完自己停了",
        all(not j["enabled"] for j in jobs_after if j["kind"] == "flow"), jobs_after)
    chk("结果记在表里了",
        any((j.get("last") or {}).get("ok") for j in jobs_after), jobs_after)

    print("\n— 5. 收尾 —")
    sched.stop()
    d = desktop.find_window("记事本")
    if d:
        desktop.focus(d["hwnd"])
        time.sleep(0.3)
        desktop.press("ctrl+w")
        time.sleep(0.5)
    subprocess.run(["taskkill", "/F", "/IM", "notepad.exe"],
                   capture_output=True, timeout=10)
    for j in jobs.load():
        jobs.remove(j["id"])
    print("    任务表已清空")

    print(f"\n真机后台任务 {sum(checks)}/{len(checks)}:",
          "通过" if all(checks) else "失败")
    return 0 if all(checks) else 1


if __name__ == "__main__":
    sys.exit(main())
