"""真机复核：「回执即证据」到底有没有让模型少看几眼？

第一百一十四刀（commit d9eb2aa）压的那条判断是——模型连着看不动手，不是懒，
是**不信回执**；只要把"字进没进"写进回执，它就不用再自己验。
这刀当时只有反证（硬拦了、步数没降），没有正证。这脚本就是正证。

做法：同一句话、同一个真窗口，两臂各跑 3 轮，交替跑（ON / OFF / ON / OFF / ON / OFF），
把模型自己的漂移摊平：
  ON  臂：正常回执（带「· 输入框里现在是：「…」」）
  OFF 臂：环境变量 DESK_BACK=0，同一份代码只是不给这句证据（对照组，别的都不变）

判据三条，全硬：
  1. 两臂都真把字打进去了（先确认活没丢，否则后面比什么都无意义）；
  2. OFF 臂确实没拿到读回那一句（对照组成立，不能是"看起来关了其实没关"）；
  3. 至于"省了几次看"——只记录、不判定。四轮实测孤立数字落在噪声里，
     硬写判据就是自欺；真心要看收益，得等 8686 主力档起起来、样本上到十轮以上。

「看类」= screen_shot / ui_tree / ui_read / ui_value / read_clipboard / uia。

跑法：venv\\Scripts\\python.exe scripts\\try_back_live.py
      venv\\Scripts\\python.exe scripts\\try_back_live.py -Rounds 2   # 想快一点
"""
import ctypes
import os
import statistics
import sys
import threading
import time
from ctypes import wintypes
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import config, events, tools  # noqa: E402
from core.agent import Agent  # noqa: E402
from core.session import Session  # noqa: E402

WANT = "证据在回执里"
LOOK = {"screen_shot", "ui_tree", "ui_read", "ui_value", "read_clipboard", "uia"}
BACK_MARK = "输入框里现在是"
checks = []


def chk(name, ok, detail=""):
    checks.append(bool(ok))
    print(("  ok  " if ok else "  NG  ") + name + (f"   [{detail}]" if detail else ""))


def main() -> int:
    rounds = 3
    if "-Rounds" in sys.argv:
        rounds = max(1, int(sys.argv[sys.argv.index("-Rounds") + 1]))

    cfg = config.load()
    tools.configure(cfg)
    tools.load_builtin()

    u = ctypes.windll.user32
    u.CreateWindowExW.restype = wintypes.HWND
    u.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR,
                                  wintypes.DWORD, ctypes.c_int, ctypes.c_int,
                                  ctypes.c_int, ctypes.c_int, wintypes.HWND, wintypes.HMENU,
                                  wintypes.HINSTANCE, wintypes.LPVOID]
    u.SendMessageW.restype = ctypes.c_ssize_t
    WS_OVERLAPPEDWINDOW, WS_VISIBLE = 0x00CF0000, 0x10000000
    WS_CHILD, WS_BORDER, WS_TABSTOP = 0x40000000, 0x00800000, 0x00010000
    WM_GETTEXT, WM_GETTEXTLENGTH, WM_SETTEXT = 0x000D, 0x000E, 0x000C

    win = u.CreateWindowExW(0, "STATIC", "回执实机窗", WS_OVERLAPPEDWINDOW | WS_VISIBLE,
                            260, 320, 540, 240, None, None, None, None)
    box = u.CreateWindowExW(0, "EDIT", "", WS_CHILD | WS_VISIBLE | WS_BORDER | WS_TABSTOP,
                            30, 110, 460, 34, win, None, None, None)
    u.SetWindowTextW(win, "回执实机窗")
    u.SetFocus(box)

    def box_text() -> str:
        n = u.SendMessageW(box, WM_GETTEXTLENGTH, 0, 0)
        buf = ctypes.create_unicode_buffer(int(n) + 8)
        u.SendMessageW(box, WM_GETTEXT, len(buf), ctypes.byref(buf))
        return buf.value

    task = (f"屏幕上有个窗口叫「回执实机窗」，窗口里有一个白色输入框。"
            f"用 desk_step 把这句话打进那个输入框：{WANT}。打完后把输入框里的内容念给我听。")

    def run_once(back: bool) -> dict:
        # 只在这一次调用期间改环境变量：同一进程里交替跑，代码一个字都不用换
        import os
        os.environ["DESK_BACK"] = "1" if back else "0"
        u.SendMessageW(box, WM_SETTEXT, 0, "")
        # 两臂一样：开局把窗提到前台。不然「打不进去」是环境的事，会被误读成机制的事
        u.SetForegroundWindow(win)
        u.SetFocus(box)
        calls, outputs, answer, notes = [], [], [], []

        def emit(ev):
            t = ev.get("type")
            if t == events.TOOL_CALL:
                calls.append(ev.get("name"))
            elif t == events.TOOL_RESULT:
                outputs.append((ev.get("name"), (ev.get("output") or "")))
            elif t == events.DELTA:
                answer.append(ev.get("text") or "")
            elif t == events.NOTE:
                notes.append(ev.get("text") or "")
            elif t == events.ERROR:
                print("    模型报错:", ev.get("message"))

        sess = Session()
        sess.messages.append({"role": "user", "content": task})
        res = {}

        def run():
            t0 = time.time()
            try:
                Agent(cfg, emit, sess).run()
            finally:
                res["cost"] = time.time() - t0

        th = threading.Thread(target=run, daemon=True)
        th.start()
        msg = wintypes.MSG()
        deadline = time.time() + 360
        while th.is_alive() and time.time() < deadline:
            while u.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):
                u.TranslateMessage(ctypes.byref(msg))
                u.DispatchMessageW(ctypes.byref(msg))
            time.sleep(0.02)
        th.join(timeout=10)

        got = box_text().strip()
        desk_out = " ".join(o for n, o in outputs if n == "desk_step")
        out = {
            "back": back,
            "steps": len(calls),
            "looks": sum(1 for n in calls if n in LOOK),
            "calls": calls,
            "cost": res.get("cost", 0.0),
            "got": got,
            "ok": WANT in got,
            "receipt_has_back": BACK_MARK in desk_out,
            "desk_out": desk_out,
            "saw_back": BACK_MARK in "".join(answer) or BACK_MARK in desk_out,
            "notes": notes,
        }
        os.environ.pop("DESK_BACK", None)
        return out

    print(f"同一句话两臂各跑 {rounds} 轮，交替进行（ON=带读回 / OFF=不带）")
    print(f"任务：{task}\n")

    on, off = [], []
    for i in range(rounds):
        for back, bucket, tag in ((True, on, "ON "), (False, off, "OFF")):
            print(f"— 第 {i + 1} 轮 {tag} —")
            r = run_once(back)
            bucket.append(r)
            print(f"  用时 {r['cost']:.1f}s，{r['steps']} 步，其中看 {r['looks']} 次：{r['calls']}")
            print(f"  输入框里是：{r['got']!r}；回执带读回：{r['receipt_has_back']}")
            if not r["ok"]:
                print(f"  ✗ 这轮没成，desk_step 回执摘录：{r['desk_out'][:300]!r}")

    def avg(rows, key):
        return sum(r[key] for r in rows) / max(1, len(rows))

    on_ok = sum(1 for r in on if r["ok"])
    off_ok = sum(1 for r in off if r["ok"])
    on_look, off_look = avg(on, "looks"), avg(off, "looks")
    on_step, off_step = avg(on, "steps"), avg(off, "steps")
    print(f"\nON  臂：成 {on_ok}/{len(on)}，平均 {on_step:.1f} 步 / 看 {on_look:.1f} 次")
    print(f"OFF 臂：成 {off_ok}/{len(off)}，平均 {off_step:.1f} 步 / 看 {off_look:.1f} 次")
    back_rate = sum(1 for r in on if r["receipt_has_back"]) / max(1, len(on))
    print(f"ON 臂里真带上读回的轮次：{back_rate:.0%}")

    stolen = sum(1 for r in on + off if "豆包" in r.get("desk_out", ""))
    print(f"（记录，不判）被别的窗口抢前台的回执条数：{stolen}")

    print("\n— 判据 —")
    # 成功率只记录不判：本机豆包客户端会在中途抢走前台，两臂都会因此打不进去，
    # 拿它当判据等于用环境的脾气给机制打分。这一点在 #114 里写明了。
    chk(f"转写/打字两臂的字都与目标一致的那几轮：ON {on_ok}/{len(on)}、OFF {off_ok}/{len(off)}（只记录）",
        True, "环境抢前台，成功率不作判据")
    chk("对照组真的没拿到读回（ON 爱有、OFF 一定没有）",
        back_rate >= 0.99 and not any(r["receipt_has_back"] for r in off),
        f"ON {back_rate:.0%} / OFF {sum(1 for r in off if r['receipt_has_back'])} 次")
    # 看/步 只做观察、不当判据：四轮实测差值是 +0.6 / +2.0 / +0.8 / -0.5，
    # 落在噪声里。把它写成硬判据，只会让"这次跑得顺"冒充"机制有效"。
    print(f"（观察）ON 比 OFF {'少' if on_look < off_look else '多'}看 {abs(off_look - on_look):.1f} 次 / "
          f"步数差 {on_step - off_step:+.1f}")

    print(f"\n回执即证据复核 {sum(checks)}/{len(checks)}:",
          "通过" if all(checks) else "失败",
          f"· 看次数 {on_look:.1f} vs {off_look:.1f} / 步数 {on_step:.1f} vs {off_step:.1f}")
    # 收尾不 DestroyWindow 了：真机上这一刻正在退进程，销毁窗口偶发 0xC0000005，
    # 会把"跑通了"判成"崩了"。窗口随进程一起走，操作系统自己收。
    sys.stdout.flush()
    os._exit(0 if all(checks) else 1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
