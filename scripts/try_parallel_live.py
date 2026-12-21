"""真机验证：模型肯不肯「一次发多个只读调用」。

并发执行那一层单测已经验过了（tests\\test_parallel.py）。这里验的是另一半——
**模型侧**：一句「分别读这三个文件」，它是一条消息里发三个 read_file，
还是老老实实分三轮发。分三轮发，并发层再快也没用（省的是步数，不是单步）。

判据只有两条硬的：
  1. 至少有一批（同一条消息）里 ≥2 个只读调用；
  2. 三份文件里的假事实全都答对（只能在真读到的内容里出现，编不出来）。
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

    # 三份样本：内容互不相干，名字也不像（免得它按规律编）
    sample = wd / "_并发样本"
    sample.mkdir(parents=True, exist_ok=True)
    facts = {
        "甲.txt": "这批马铃薯亩产 3.7 吨。",
        "乙.txt": "仓库东墙的裂缝宽 4 毫米。",
        "丙.txt": "第三号泵的保养日期是 9 月 12 日。",
    }
    for name, text in facts.items():
        (sample / name).write_text(text + "\n", encoding="utf-8")
    print(f"样本：{sample}（三个文件）")

    # 抓「这一批里有几个调用」——这是模型侧肯不肯并发的唯一证据
    batches = []
    orig = Agent._run_group

    def spy(self, group, messages):
        batches.append([c["function"]["name"] for c in group])
        return orig(self, group, messages)

    Agent._run_group = spy

    calls, answer = [], []

    def emit(ev):
        t = ev.get("type")
        if t == events.TOOL_CALL:
            calls.append(ev.get("name"))
        elif t == events.DELTA:
            answer.append(ev.get("text") or "")
        elif t == events.ERROR:
            print("  模型报错:", ev.get("message"))

    task = (f"分别读一下 {sample} 里的甲.txt、乙.txt、丙.txt 这三个文件，"
            "每个文件各告诉我一句里面写的事（三件事都要说）。")
    sess = Session()
    sess.messages.append({"role": "user", "content": task})

    print("\n— 交给真实模型 —")
    t0 = time.time()
    try:
        Agent(cfg, emit, sess).run()
    finally:
        Agent._run_group = orig
    cost = time.time() - t0
    text = "".join(answer)
    print(f"  用时 {cost:.1f}s，工具 {len(calls)} 次，切了 {len(batches)} 批：{batches}")
    print("— 它说 —")
    for ln in text.strip().splitlines()[:8]:
        print("  " + ln)

    widest = max((len(b) for b in batches), default=0)
    chk("同一条消息里发了 ≥2 个调用", widest >= 2, f"最宽 {widest}，批次 {batches}")
    chk("步数比调用数少（真的并发了）", len(batches) < len(calls),
        f"{len(calls)} 次调用 / {len(batches)} 批")
    chk("三件事都答对", all(v.split("。")[0][-6:] in text or v in text
                            for v in facts.values()),
        [v for v in facts.values() if v not in text])

    print(f"\n真机并发 {sum(checks)}/{len(checks)}:",
          "通过" if all(checks) else "失败")

    try:
        for p in sample.iterdir():
            p.unlink()
        sample.rmdir()
    except OSError:
        pass
    return 0 if all(checks) else 1


if __name__ == "__main__":
    sys.exit(main())
