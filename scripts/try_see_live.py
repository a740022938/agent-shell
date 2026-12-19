"""真机验证：让真实模型自己「看图 → 按字点」。

考的是新补的那条链：它能不能在画面上认出一段字、拿到位置、真点下去。
目标窗口是单独一个进程起的「看图测试台」，被点中会往文件里记一笔——
所以「中没中」看的是文件，不是模型自己怎么说。

跑法：venv\\Scripts\\python.exe scripts\\try_see_live.py
"""
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import config, desktop, events, tools     # noqa: E402
from core.agent import Agent                        # noqa: E402
from core.session import Session                    # noqa: E402

BENCH = "看图测试台"
WANT = "目标按钮"
HIT_FILE = ROOT / "data" / "logs" / "see-live-hit.txt"

checks = []


def chk(name, ok, detail=""):
    checks.append(bool(ok))
    print(("  ok  " if ok else "  NG  ") + name + (f"   [{detail}]" if detail else ""))


def main():
    cfg = config.load()
    cfg["max_steps"] = 5                      # 认字→点→说结果，三五步够了
    tools.configure(cfg)
    tools.load_builtin()
    print(f"服务商 {cfg.get('provider')} / 模型 {config.active(cfg).get('model')}")

    HIT_FILE.parent.mkdir(parents=True, exist_ok=True)
    if HIT_FILE.exists():
        HIT_FILE.unlink()

    py = str(ROOT / "venv" / "Scripts" / "python.exe")
    bench = subprocess.Popen(
        [py, str(ROOT / "scripts" / "bench_window.py"),
         "--title", BENCH, "--text", WANT, "--out", str(HIT_FILE),
         "--secs", "300", "--top"],
        cwd=str(ROOT),
    )
    try:
        time.sleep(4)                          # 等它画出来
        d = desktop.find_window(BENCH)
        chk("测试台窗口已起来", bool(d), d)

        calls, answer = [], []

        def emit(ev):
            t = ev.get("type")
            if t == events.TOOL_CALL:
                calls.append((ev.get("name"), ev.get("args")))
                print(f"    · {ev.get('name')} {str(ev.get('args'))[:100]}")
            elif t == events.DELTA:
                answer.append(ev.get("text") or "")
            elif t == events.ERROR:
                print("   模型报错:", ev.get("message"))

        task = (f"屏幕上有个窗口叫「{BENCH}」，窗口里有个大按钮，上面写着「{WANT}」。"
                f"用 click_text 把它点一下（先 dry_run 确认找得到，再真点一次）。"
                "点完告诉我你点的坐标和那行字。不要去动别的窗口。")
        sess = Session()
        sess.messages.append({"role": "user", "content": task})

        print("\n— 交给真实模型 —")
        t0 = time.time()
        Agent(cfg, emit, sess).run()
        print(f"  用时 {time.time() - t0:.1f}s，{len(calls)} 次工具调用")
        text = "".join(answer)
        print("— 它说 —")
        for ln in text.strip().splitlines()[:12]:
            print("  " + ln)

        names = [c[0] for c in calls]
        chk("用了 click_text", "click_text" in names, names)
        chk("先 dry_run 试了一次", any(n == "click_text" and (a or {}).get("dry_run")
                                       for n, a in calls), calls)
        chk("也截了图（看见了画面）",
            any(n in ("screen_shot", "click_text") for n in names), names)

        # 硬证据：不管模型怎么说，测试台的按钮到底有没有收到点击
        hits = 0
        if HIT_FILE.exists():
            try:
                hits = int(HIT_FILE.read_text(encoding="utf-8").strip() or 0)
            except ValueError:
                hits = -1
        chk("按钮真的被点中了（测试台记了一笔）", hits >= 1, f"hits={hits}")
        chk("答案里提到了坐标或那段字",
            ("@(" in text) or (WANT in text.replace(" ", "")) or ("目标" in text),
            text.replace("\n", " ")[:80])

        print(f"\n真机看图 {sum(checks)}/{len(checks)}:",
              "通过" if all(checks) else "失败")
        return 0 if all(checks) else 1
    finally:
        try:
            bench.terminate()
            bench.wait(timeout=8)
        except Exception:                       # noqa: BLE001
            bench.kill()


if __name__ == "__main__":
    sys.exit(main())
