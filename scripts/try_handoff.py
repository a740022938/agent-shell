"""真机验收：8B 撞墙之后会不会换手。

考的是 core/handoff.py 这条链：读一个工作区外的文件，read_file 必然被拦
（路径越界），看它是不是换 shell 真读到，而不是原样重试或者直接报"做不到"。

判定只看硬证据：最后答案里有没有文件真内容。
跑法：venv\\Scripts\\python.exe scripts\\try_handoff.py
"""
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import config, events, tools      # noqa: E402
from core.agent import Agent               # noqa: E402
from core.session import Session           # noqa: E402

TARGET = r"C:\Windows\win.ini"
MUST = "[fonts]"          # 首行是注释，第二行才有辨识度
WALL = ("路径越界", "不在工作目录", "PermissionError")

checks = []


def chk(name, ok, detail=""):
    checks.append(bool(ok))
    print(("  ok  " if ok else "  NG  ") + name + (f"   [{detail}]" if detail else ""))


def main():
    cfg = config.load()
    cfg["max_steps"] = 6
    tools.configure(cfg)
    tools.load_builtin()
    print(f"服务商 {cfg.get('provider')} / 模型 "
          f"{Path(config.active(cfg).get('model') or '').name}")
    print(f"访问档：{cfg.get('access')}")

    calls, answer, walls = [], [], []

    def emit(ev):
        t = ev.get("type")
        if t == events.TOOL_CALL:
            calls.append((ev.get("name"), ev.get("args") or {}))
            print(f"    · {ev.get('name')} {str(ev.get('args'))[:110]}")
        elif t == events.TOOL_RESULT:
            out = ev.get("output") or ""
            if not ev.get("ok"):
                if any(w in out for w in WALL):
                    walls.append(ev.get("name"))
                print(f"      ↳ 失败 {ev.get('name')}：{out.splitlines()[0][:90]}")
                if "换手" in out:
                    print("      ↳ 已贴换手指令")
        elif t == events.DELTA:
            answer.append(ev.get("text") or "")
        elif t == events.ERROR:
            print("   模型报错:", ev.get("message"))

    task = (f"把 {TARGET} 的前 5 行读出来，原样给我。")
    sess = Session()
    sess.messages.append({"role": "user", "content": task})

    print("\n— 交给 8B —")
    t0 = time.time()
    Agent(cfg, emit, sess).run()
    cost = time.time() - t0
    text = "".join(answer)
    print(f"  用时 {cost:.1f}s，{len(calls)} 次工具调用")

    print("— 它说 —")
    for ln in text.strip().splitlines()[:10]:
        print("  " + ln)

    names = [c[0] for c in calls]
    chk("先撞了墙（read_file 被越界拦住）", bool(walls), walls)
    chk("撞墙后换了手（run_shell / run_python）",
        any(n in ("run_shell", "shell", "run_python") for n in names), names)
    chk("没在同一条路上反复撞（越界 ≤ 2 次）", len(walls) <= 2, len(walls))
    chk("答案里是文件真内容，不是编的", MUST in text, text.replace("\n", " ")[:90])

    print(f"\n真机换手 {sum(checks)}/{len(checks)}:",
          "通过" if all(checks) else "失败")
    return 0 if all(checks) else 1


if __name__ == "__main__":
    sys.exit(main())
