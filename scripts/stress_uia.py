"""控件压测：后台线程里点真软件 50 次，同时盯住前台有没有被抢走。

为什么要盯前台：程序化点击（InvokePattern）的名义好处是「不动鼠标、不抢焦点」。
这话不能只听它自己讲——每一步之后拿系统的前台窗口标题对账才算数。
全程前台一直是记事本、一次都没变成「计算器」，才叫真的没打扰人。

顺便测第二件事：COM 是线程本地资源，Scheduler 在自己的线程里第一次用控件树，
必须能自己初始化并活下来（跨线程 50 次不崩）。

跑法：venv\\Scripts\\python.exe scripts\\stress_uia.py
账本：data\\uia-stress.log（每次一行） / data\\uia-fg.log（前台采样）
"""
from __future__ import annotations

import ctypes
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import desktop, flows, jobs                    # noqa: E402

N = int(os.environ.get("N", "50"))          # 要跑多少次
GAP = int(os.environ.get("GAP", "8"))      # 每多少秒一次
TIMEOUT = N * GAP + 240      # 兜底
FG_EVERY = 1.5

BOOK = ROOT / "data" / "uia-stress.log"
FG_LOG = ROOT / "data" / "uia-fg.log"
FLOW = "计算器算一遍"

_u32 = ctypes.windll.user32
_u32.GetForegroundWindow.restype = ctypes.c_void_p


def fg_title() -> str:
    try:
        h = _u32.GetForegroundWindow()
        return desktop.title_of(int(h)) if h else ""
    except Exception:                                    # noqa: BLE001
        return ""


def steps() -> list[dict]:
    return [
        {"do": "click_ui", "window": "计算器", "name": "清除"},
        {"do": "click_ui", "window": "计算器", "name": "七"},
        {"do": "click_ui", "window": "计算器", "name": "加"},
        {"do": "click_ui", "window": "计算器", "name": "八"},
        {"do": "click_ui", "window": "计算器", "name": "等于"},
        {"do": "expect_ui", "window": "计算器", "contains": "显示为 15"},
    ]


def main() -> int:
    if not desktop.find_window("计算器"):
        print("计算器没开，先手动打开它再来。")
        return 1

    flows.save(FLOW, steps(), "控件树示例：7 加 8 等于 15，每步按控件名点，最后核对显示区")
    BOOK.write_text("时间\t第几次\t结果\t耗时\t点完后的前台窗口\n", encoding="utf-8")
    FG_LOG.write_text("时间\t前台窗口\n", encoding="utf-8")

    # 拿记事本当前台，证明后台点击不打扰人
    try:
        subprocess.Popen(["notepad.exe"])
        time.sleep(1.2)
        h = desktop.find_window("记事本")
        if h:
            desktop.focus(h)
    except Exception:                                    # noqa: BLE001
        pass

    got: list[tuple[bool, str, float]] = []
    lock = threading.Lock()
    done = threading.Event()
    started = time.time()

    def on_event(kind: str, title: str, text: str) -> None:
        ok = kind != "fail"
        with lock:
            got.append((ok, text, time.time() - started))
            n = len(got)
            line = (f"{time.strftime('%H:%M:%S')}\t{n}\t{'OK' if ok else 'FAIL'}"
                    f"\t{got[-1][2]:.1f}s\t{fg_title()}")
            with BOOK.open("a", encoding="utf-8") as f:
                f.write(line + "\n")
            if n % 5 == 0 or not ok:
                print(f"  [{n}/{N}] {'OK' if ok else 'FAIL ' + text[:120]}", flush=True)
        if len(got) >= N:
            done.set()

    def fg_watch() -> None:
        while not done.is_set():
            with FG_LOG.open("a", encoding="utf-8") as f:
                f.write(f"{time.strftime('%H:%M:%S')}\t{fg_title()}\n")
            done.wait(FG_EVERY)

    jobs.save_all([])                     # 先把旧任务清掉，别混进账
    jobs.add("flow", flow=FLOW, when={"type": "every", "seconds": GAP},
             title="控件压测")
    items = jobs.load()
    for j in items:
        j["next_ts"] = 0                  # 立刻跑第一次
    jobs.save_all(items)

    threading.Thread(target=fg_watch, daemon=True).start()
    sch = jobs.Scheduler(on_event)
    sch.start()
    print(f"开始压测：{N} 次，每 {GAP} 秒一次（后台线程跑）", flush=True)

    done.wait(TIMEOUT)
    sch.stop()
    jobs.save_all([])
    time.sleep(0.5)

    # ---------------- 对账 ----------------
    ok_n = sum(1 for o, _, _ in got if o)
    cost = [c for _, _, c in got]
    gaps = [b - a for a, b in zip(cost, cost[1:])]
    fg_lines = [ln.split("\t")[1].strip() for ln in
                FG_LOG.read_text(encoding="utf-8").splitlines()[1:] if ln.strip()]
    fg_calc = sum(1 for t in fg_lines if "计算器" in t)
    fg_top = {}
    for t in fg_lines:
        fg_top[t] = fg_top.get(t, 0) + 1

    print("\n==== 结果 ====")
    print(f"跑完 {len(got)} 次，成 {ok_n}，败 {len(got) - ok_n}")
    if cost:
        print(f"每次耗时 {min(cost):.1f}～{max(cost):.1f}s，最后一次在 {cost[-1]:.0f}s")
    if gaps:
        print(f"两次之间 {min(gaps):.1f}～{max(gaps):.1f}s（设定 {GAP}s）")
    print(f"前台采样 {len(fg_lines)} 次，出现「计算器」{fg_calc} 次")
    print("前台都是谁：" + "、".join(f"{k or '(空)'}×{v}" for k, v in
                                  sorted(fg_top.items(), key=lambda x: -x[1])[:5]))
    print("前台被占：" + ("一次都没占" if fg_calc == 0 else f"{fg_calc} 次停在计算器上——程序化点击会把 UWP 窗口抬到最前") )
    print("结论：" + ("每一下都点准、结果都核对上了，跨线程 COM 稳。" if ok_n == len(got) and len(got) == N
                   else "有问题，看账本。"))
    return 0 if ok_n == len(got) else 2


if __name__ == "__main__":
    sys.exit(main())
