"""填字长跑：反复往「运行」对话框里填值、读回核对、再取消掉。

为什么要长跑：单次成功说明不了什么。跨进程 UIA 调用有会话级的坑——
头一次能写、写到第 15 次 COM 就死、或者前几次抢前台之后就再也顶不上来，
这些只有重复几十次才看得见。

账本写 data/uia-type-stress.log，一行一轮，末尾对账。

跑法（在项目根）：
    venv\\Scripts\\python.exe scripts\\stress_uia_type.py
    set N=40 & venv\\Scripts\\python.exe scripts\\stress_uia_type.py      # 改次数
"""
from __future__ import annotations

import ctypes
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core import desktop, uia                          # noqa: E402

N = int(os.environ.get("N", "20"))
LOG = ROOT / "data" / "uia-type-stress.log"
WIN = "运行"
BOX = "打开(O):"
TEXT = "notepad"

_u32 = ctypes.windll.user32
_u32.GetForegroundWindow.restype = ctypes.c_void_p
_shell = ctypes.windll.shell32


def fg() -> str:
    h = _u32.GetForegroundWindow()
    return desktop.title_of(int(h)) if h else ""


def open_run() -> bool:
    """打开「运行」对话框（和 Win+R 是同一个）。"""
    _shell.ShellExecuteW(None, "open", "rundll32.exe", "shell32.dll,#61", None, 1)
    for _ in range(40):                                # 最多等 4 秒
        if desktop.find_window(WIN):
            return True
        time.sleep(0.1)
    return False


def close_run() -> None:
    d = desktop.find_window(WIN)
    if d:
        _u32.PostMessageW(ctypes.c_void_p(int(d["hwnd"])), 0x0010, 0, 0)   # WM_CLOSE


def main() -> int:
    LOG.parent.mkdir(parents=True, exist_ok=True)
    rows = [f"# 填字长跑 {time.strftime('%Y-%m-%d %H:%M:%S')}  N={N}"]
    ok_n = bad_n = 0

    print(uia.status())
    if not uia.available():
        print("控件树不可用，跑不了")
        return 2

    t_all = time.time()
    for i in range(1, N + 1):
        t0 = time.time()
        if not open_run():
            rows.append(f"{i}\tFAIL\t运行对话框没开出来")
            bad_n += 1
            print(f"{i}: 对话框没开出来")
            continue
        time.sleep(0.3)
        before = fg()

        ok1, say1, _ = uia.set_value(WIN, BOX, f"notepad{i}")
        ok2, got = uia.read_value(WIN, BOX)
        want = f"notepad{i}"
        good = ok1 and ok2 and uia._plain(got) == want
        after = fg()

        close_run()
        time.sleep(0.35)

        dt = time.time() - t0
        rows.append("\t".join([
            str(i), "OK" if good else "FAIL", f"{dt:.1f}s",
            f"写={ok1}", f"读回={'对' if uia._plain(got) == want else '错:' + uia._plain(got)[:20]}",
            f"前台前={before}", f"前台后={after}",
        ]))
        if good:
            ok_n += 1
        else:
            bad_n += 1
        print(f"{i:>2}/{N} {'✓' if good else '✗'} {dt:.1f}s  "
              f"写={ok1} 读回={uia._plain(got)[:16]!r} 前台 {before!r}→{after!r}")

    cost = time.time() - t_all
    rows.append(f"# 合计 {ok_n} 成 {bad_n} 败，用时 {cost:.0f} 秒")
    LOG.write_text("\n".join(rows) + "\n", encoding="utf-8")
    print(f"\n合计 {ok_n} 成 {bad_n} 败，{cost:.0f} 秒；账本 {LOG}")
    return 0 if bad_n == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
