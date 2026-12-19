"""真机验证：让真实模型自己用 find_files / read_file / run_python 干一件真活。

考的是三件事串起来：找得到、读得懂、算得出。答案里必须有 Word 里的一级标题
和 Python 算出来的数——它编不出来，只能真调工具。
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
    tools.configure(cfg)
    tools.load_builtin()
    wd = Path(cfg.get("work_dir") or ".")

    # 现造样本：一个 Word（带一级标题）和一个纯文本干扰项
    import docx
    sample_dir = wd / "_真机样本"
    sample_dir.mkdir(parents=True, exist_ok=True)
    d = docx.Document()
    d.add_heading("啤酒花采收记录", level=1)
    d.add_paragraph("这是正文，跟标题不是一回事。")
    doc = sample_dir / "采收记录.docx"
    d.save(doc)
    (sample_dir / "说明.txt").write_text("干扰项，不是 Word。", encoding="utf-8")
    print(f"样本：{doc}")

    calls, answer = [], []

    def emit(ev):
        t = ev.get("type")
        if t == events.TOOL_CALL:
            calls.append((ev.get("name"), ev.get("args")))
        elif t == events.DELTA:
            answer.append(ev.get("text") or "")
        elif t == events.ERROR:
            print("  模型报错:", ev.get("message"))

    task = (f"在 {sample_dir} 目录里找出所有 .docx 文件，用 read_file 打开其中一个，"
            "告诉我它的一级标题是什么。然后用 run_python 算一下 1 到 100 的和，"
            "把结果一起说一下。")
    sess = Session()
    sess.messages.append({"role": "user", "content": task})

    print("\n— 交给真实模型 —")
    t0 = time.time()
    Agent(cfg, emit, sess).run()
    cost = time.time() - t0
    text = "".join(answer)
    print(f"  用时 {cost:.1f}s，{len(calls)} 次工具调用")
    for name, args in calls[:8]:
        brief = str(args)[:70]
        print(f"    · {name} {brief}")
    print("— 它说 —")
    for ln in text.strip().splitlines()[:10]:
        print("  " + ln)

    names = [c[0] for c in calls]
    chk("用了 find_files 找", "find_files" in names, names[:3])
    chk("真的读了 Word", "read_file" in names)
    chk("用了 run_python 算", "run_python" in names)
    chk("标题答对（只能从 Word 里读到）", "啤酒花采收记录" in text,
        "啤酒花采收记录")
    chk("算对了 5050", "5050" in text)

    print(f"\n真实模型读文件 {sum(checks)}/{len(checks)}:",
          "通过" if all(checks) else "失败")

    # 收尾：把自己造的样本清掉，别在用户的工作目录里留东西
    try:
        for p in sample_dir.iterdir():
            p.unlink()
        sample_dir.rmdir()
    except OSError:
        pass
    return 0 if all(checks) else 1


if __name__ == "__main__":
    sys.exit(main())
