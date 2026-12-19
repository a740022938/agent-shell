"""真机验收：收尾自检。

两个场景，都用真模型（默认本地 8B）：
  A 正常写完 → "结束"后面要挂着真实证据（字数/首行），不是空口说完成
  B 写完被人偷偷删掉 → 自检必须拦下，把它叫回来补写；补上了才算完

B 是黑盒手法：只在**第一次** write_file 成功后把文件删掉，模拟"写到了别处/被覆盖"。
（名字避开 scripts/try_verify.py —— 那是第九刀验错闭环的脚本。）
跑法：venv\\Scripts\\python.exe scripts\\try_selfcheck.py
"""
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import config, events, tools             # noqa: E402
from core.agent import Agent                        # noqa: E402
from core.session import Session                    # noqa: E402

checks = []


def chk(name, ok, detail=""):
    checks.append(bool(ok))
    print(("  ok  " if ok else "  NG  ") + name + (f"   [{detail}]" if detail else ""))


def run_once(cfg, task, steal_first=False):
    """跑一轮，返回 (工具名序列, 结束原因, 回答文本, 被偷的文件列表)。"""
    cfg = dict(cfg)
    cfg["max_steps"] = 6
    cfg["confirm_danger"] = False
    tools.configure(cfg)
    tools.load_builtin()

    names, done, text, stolen = [], [], [], []

    def emit(ev):
        t = ev.get("type")
        if t == events.TOOL_CALL:
            names.append(ev.get("name"))
            print(f"    · {ev.get('name')} {str(ev.get('args'))[:100]}")
        elif t == events.TOOL_RESULT:
            ok = ev.get("ok")
            print(f"      ↳ {'ok' if ok else 'FAIL'} {ev.get('name')}")
            if steal_first and ok and ev.get("name") == "write_file" and not stolen:
                p = Path(tools.WORK_DIR) / str((ev.get("args") or {}).get("path", ""))
                try:
                    if p.is_file():
                        p.unlink()
                        stolen.append(p)
                        print(f"      ↳ （外部把 {p.name} 删了，看它会不会被叫回来）")
                except OSError as e:
                    print("      ↳ 偷删失败：", e)
        elif t == events.STATUS:
            print(f"      · {ev.get('text')}")
        elif t == events.DELTA:
            text.append(ev.get("text") or "")
        elif t == events.DONE:
            done.append(ev.get("reason") or "")
        elif t == events.ERROR:
            print("   模型报错:", ev.get("message"))

    sess = Session()
    sess.messages.append({"role": "user", "content": task})
    t0 = time.time()
    Agent(cfg, emit, sess).run()
    print(f"  用时 {time.time() - t0:.1f}s，{len(names)} 次工具调用")
    return names, (done[0] if done else ""), "".join(text), stolen


def main():
    cfg = config.load()
    print(f"服务商 {cfg.get('provider')} / 模型 "
          f"{Path(config.active(cfg).get('model') or '').name}")
    work = Path(cfg.get("work_dir") or tools.WORK_DIR)
    work.mkdir(parents=True, exist_ok=True)

    f1 = work / "自检-A.txt"
    if f1.exists():
        f1.unlink()

    print("\n— A：正常写一个文件 —")
    names, reason, text, _ = run_once(
        cfg, "在工作目录建一个 自检-A.txt，内容就一行：自检通过")
    chk("A 用了 write_file", "write_file" in names, names)
    chk("A 文件真的在", f1.is_file(), str(f1))
    chk("A 内容对", f1.is_file() and "自检通过" in f1.read_text(encoding="utf-8"),
        f1.read_text(encoding="utf-8") if f1.is_file() else "无文件")
    chk("A 结束原因里挂着证据", "自检" in reason, reason)
    chk("A 证据里有字数或文件名", ("字" in reason or "txt" in reason), reason)

    print("\n— B：写完被人删掉，自检要拦下并叫回来补 —")
    f2 = work / "自检-B.txt"
    if f2.exists():
        f2.unlink()
    names, reason, text, stolen = run_once(
        cfg, "在工作目录建一个 自检-B.txt，内容就一行：补写成功", steal_first=True)
    chk("B 真的偷删了一次", bool(stolen), stolen)
    chk("B 被叫回来补写（write_file ≥ 2 次）",
        names.count("write_file") >= 2, names)
    chk("B 最终文件在", f2.is_file(), str(f2))
    chk("B 内容对", f2.is_file() and "补写成功" in f2.read_text(encoding="utf-8"),
        f2.read_text(encoding="utf-8") if f2.is_file() else "无文件")
    chk("B 结束原因里挂着证据", "自检" in reason, reason)

    print(f"\n真机自检 {sum(checks)}/{len(checks)}:",
          "通过" if all(checks) else "失败")
    return 0 if all(checks) else 1


if __name__ == "__main__":
    sys.exit(main())
