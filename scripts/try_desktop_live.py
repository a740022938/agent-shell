"""真机验证：让真实模型自己动手操作桌面。

考的是「认界面」整条链路：开程序 → 找窗口 → 激活 → 打字 → 截图 → 复制内容核对。
记事本里那句话必须是模型自己敲进去的，不是我们先放好的。
"""
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import config, events, tools  # noqa: E402
from core.agent import Agent  # noqa: E402
from core.session import Session  # noqa: E402

checks = []
WANT = "桌面通了"


def chk(name, ok, detail=""):
    checks.append(bool(ok))
    print(("  ok  " if ok else "  NG  ") + name + (f"   [{detail}]" if detail else ""))


def main():
    cfg = config.load()
    cfg["max_steps"] = 18                    # 开窗→找窗→激活→打字→截图→核对→关窗，十来步打底，留点余量
    cfg["ask_timeout"] = 20                  # 脚本里没人回话，别让它挂十分钟等一个"要不要保存"
    tools.configure(cfg)
    tools.load_builtin()
    print(f"服务商 {cfg.get('provider')} / 模型 {config.active(cfg).get('model')}")

    calls, answer = [], []

    def emit(ev):
        t = ev.get("type")
        if t == events.TOOL_CALL:
            calls.append((ev.get("name"), ev.get("args")))
            print(f"    · {ev.get('name')} {str(ev.get('args'))[:90]}")
        elif t == events.DELTA:
            answer.append(ev.get("text") or "")
        elif t == events.ERROR:
            print("   模型报错:", ev.get("message"))

    task = (
        f"用桌面操作帮我在记事本里写一句话：{WANT}。"
        "步骤：先 run_shell 跑 notepad 把记事本打开，等两秒；"
        "再 list_windows 找到记事本窗口并用 focus_window 激活；"
        "然后用 key_input 的 type 动作把这句话打进去；"
        "接着 screen_shot 只截记事本这个窗口；"
        "最后按 ctrl+a、ctrl+c，用 read_clipboard 把内容读出来核对，告诉我剪贴板里是什么。"
        "做完把记事本关掉（ctrl+w）；如果它弹出「要不要保存」，直接点「不保存」，不用问我。"
        "别在核对上反复绕：剪贴板里是那句话就收工，用一句话把结果告诉我。"
    )
    sess = Session()
    sess.messages.append({"role": "user", "content": task})

    print("\n— 交给真实模型 —")
    t0 = time.time()
    try:
        Agent(cfg, emit, sess).run()
    finally:
        pass
    cost = time.time() - t0
    text = "".join(answer)
    print(f"  用时 {cost:.1f}s，{len(calls)} 次工具调用")
    print("— 它说 —")
    for ln in text.strip().splitlines()[:14]:
        print("  " + ln)

    names = [c[0] for c in calls]
    chk("自己开了记事本或切了窗口", "focus_window" in names or "list_windows" in names, names[:4])
    chk("用了 screen_shot", "screen_shot" in names)
    chk("用了 key_input 打字", "key_input" in names)
    chk("用了 read_clipboard 核对", "read_clipboard" in names)
    chk("答案里出现那句话", WANT in text.replace(" ", ""))

    # 真伪核验：不管模型嘴上怎么说，剪贴板里到底有没有那句话
    from core import desktop

    try:
        clip = desktop.clipboard_get()
    except Exception as e:                          # noqa: BLE001
        clip = f"(读不了: {e})"
    chk("剪贴板里真躺着那句话", WANT in clip.replace(" ", ""), repr(clip[:60]))

    # 收尾：不管成没成，别把记事本留在墙上
    desk = desktop.find_window("记事本")
    if desk:
        desktop.focus(desk["hwnd"])
        time.sleep(0.3)
        desktop.press("ctrl+w")
        time.sleep(0.5)
    subprocess.run(["taskkill", "/F", "/IM", "notepad.exe"],
                   capture_output=True, timeout=10)

    print(f"\n真机桌面 {sum(checks)}/{len(checks)}:",
          "通过" if all(checks) else "失败")
    return 0 if all(checks) else 1


if __name__ == "__main__":
    sys.exit(main())
