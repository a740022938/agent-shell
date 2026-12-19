"""真机验证：让真实模型自己把一套操作存成流程，再重放一遍。

考两件事：
  1. flow_save 的步骤表 schema 模型能不能照着写对（写错就存不进去）
  2. flow_run 跑起来是不是真把字打进记事本了（用剪贴板核对，不听它嘴上说）
"""
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import config, desktop, events, flows, tools  # noqa: E402
from core.agent import Agent  # noqa: E402
from core.session import Session  # noqa: E402

checks = []
WANT = "流程跑通了"


def chk(name, ok, detail=""):
    checks.append(bool(ok))
    print(("  ok  " if ok else "  NG  ") + name + (f"   [{detail}]" if detail else ""))


def main():
    cfg = config.load()
    cfg["max_steps"] = 14
    tools.configure(cfg)
    tools.load_builtin()
    print(f"服务商 {cfg.get('provider')} / 模型 {config.active(cfg).get('model')}")

    # 从干净的捕获缓冲开始，免得把前面调试的动作混进来
    flows.clear_notes()
    subprocess.run(["taskkill", "/F", "/IM", "notepad.exe"],
                   capture_output=True, timeout=10)
    time.sleep(0.5)

    calls, answer = [], []

    def emit(ev):
        t = ev.get("type")
        if t == events.TOOL_CALL:
            calls.append((ev.get("name"), ev.get("args")))
            print(f"    · {ev.get('name')} {str(ev.get('args'))[:110]}")
        elif t == events.DELTA:
            answer.append(ev.get("text") or "")
        elif t == events.ERROR:
            print("   模型报错:", ev.get("message"))

    task = (
        "帮我把一套桌面操作存成流程再跑一遍。"
        "第一步：用 flow_save 存流程，名字「记事本写一句」，note 写「开记事本打一句话并核对」，"
        "steps 就照下面这个数组原样给（这是合法格式）：\n"
        '[{"do":"shell","command":"Start-Process notepad; Start-Sleep -Milliseconds 2400"},'
        '{"do":"focus","window":"记事本"},'
        '{"do":"click","window":"记事本","dx":320,"dy":220},'
        '{"do":"type","text":"{{内容}}"},'
        '{"do":"key","keys":"ctrl+a"},'
        '{"do":"key","keys":"ctrl+c"},'
        '{"do":"expect_clip","contains":"{{内容}}"}]'
        "\n第二步：用 flow_run 跑这个流程，vars 传 {\"内容\":\"" + WANT + "\"}，"
        "把每步的结果告诉我。"
    )
    sess = Session()
    sess.messages.append({"role": "user", "content": task})

    print("\n— 交给真实模型 —")
    t0 = time.time()
    Agent(cfg, emit, sess).run()
    cost = time.time() - t0
    text = "".join(answer)
    print(f"  用时 {cost:.1f}s，{len(calls)} 次工具调用")
    print("— 它说 —")
    for ln in text.strip().splitlines()[:12]:
        print("  " + ln)

    names = [c[0] for c in calls]
    chk("调了 flow_save", "flow_save" in names, names[:6])
    chk("调了 flow_run", "flow_run" in names, names[:8])

    f = flows.load("记事本写一句")
    chk("流程真的存下来了", bool(f), f)
    chk("步骤数对得上 7 步", bool(f) and len(f["steps"]) == 7,
        len(f["steps"]) if f else 0)
    if f:
        click = [s for s in f["steps"] if s["do"] == "click"]
        chk("点击是窗口锚定不是死坐标",
            bool(click) and "window" in click[0] and "dx" in click[0], click)

    # 真伪：不管它怎么说，剪贴板里得有那句话
    try:
        clip = desktop.clipboard_get()
    except Exception as e:                          # noqa: BLE001
        clip = f"(读不了: {e})"
    chk("剪贴板里真躺着那句话", WANT in clip.replace(" ", ""), repr(clip[:60]))

    # 收尾
    d = desktop.find_window("记事本")
    if d:
        desktop.focus(d["hwnd"])
        time.sleep(0.3)
        desktop.press("ctrl+w")
        time.sleep(0.5)
    subprocess.run(["taskkill", "/F", "/IM", "notepad.exe"],
                   capture_output=True, timeout=10)

    print(f"\n真机流程 {sum(checks)}/{len(checks)}:",
          "通过" if all(checks) else "失败")
    return 0 if all(checks) else 1


if __name__ == "__main__":
    sys.exit(main())
