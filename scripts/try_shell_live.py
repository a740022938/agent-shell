"""真机验证：让真实模型自己去用 run_shell，看它能不能意识到「目录是留着的」。

这一条是常驻会话的意义所在——如果模型每次都得自己 cd 一遍，那和一条命令一个进程
没区别。这里给的题是「先切到上级，再告诉我现在在哪」，第二步故意不带目录，
只有会话真的记住了，它才答得对。

跑完不留东西（不写配置、不动工作目录，最后 reset 回主目录）。
"""
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import config, events, tools  # noqa: E402
from core.agent import Agent  # noqa: E402
from core.session import Session  # noqa: E402

checks = []


def chk(name, ok, detail=""):
    checks.append(bool(ok))
    print(("  ok  " if ok else "  NG  ") + name + (f"   [{detail}]" if detail else ""))


def main():
    cfg = config.load()
    if not cfg.get("enable_shell"):
        print("enable_shell 是关的，这题没法考。先打开再跑。")
        return 1
    tools.configure(cfg)
    tools.load_builtin()

    wd = str(cfg.get("work_dir") or "")
    parent = str(Path(wd).parent)
    print(f"工作目录 {wd}  →  上级 {parent}")

    calls, results, answer = [], [], []

    def emit(ev):
        t = ev.get("type")
        if t == events.TOOL_CALL:
            calls.append(ev.get("name"))
        elif t == events.TOOL_RESULT:
            results.append(str(ev.get("result") or ev.get("text") or ""))
        elif t == events.DELTA:
            answer.append(ev.get("text") or "")
        elif t == events.ERROR:
            print("  模型报错:", ev.get("message"))

    task = (f"先用 run_shell 把当前目录切到 {parent}，"
            "然后**不要再切**，直接告诉我你现在在哪个目录。"
            "两步都用 run_shell，一步一条命令。")
    sess = Session()
    sess.messages.append({"role": "user", "content": task})

    print("\n— 交给真实模型 —")
    t0 = time.time()
    Agent(cfg, emit, sess).run()
    cost = time.time() - t0
    text = "".join(answer)
    print(f"  用时 {cost:.1f}s，{len(calls)} 次工具调用：{' / '.join(calls[:6])}")
    print("— 它说 —")
    for ln in text.strip().splitlines()[:8]:
        print("  " + ln)

    chk("真的调了 run_shell", "run_shell" in calls, f"{len(calls)} 次")
    chk("第二步认出了新目录",
        parent.rstrip("\\").lower() in text.lower(), parent)

    # 收尾：把会话切回主目录，别把用户的工作目录留歪了
    try:
        tools.call("run_shell", {"command": f"Set-Location '{wd}'", "reset": True})
    except Exception:                                  # noqa: BLE001
        pass

    print(f"\n真实模型跑 shell {sum(checks)}/{len(checks)}:",
          "通过" if all(checks) else "失败")
    return 0 if all(checks) else 1


if __name__ == "__main__":
    sys.exit(main())
