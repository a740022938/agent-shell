"""真实模型验证：三步任务会不会自己先列计划、途中更新进度。

会花一点钱。工作目录用临时目录，跑完删掉。
"""
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import config, events, tools  # noqa: E402
from core.agent import Agent  # noqa: E402

TASK = ("三步走：① 列一下工作目录里有哪些文件；② 统计每个 .txt 文件各多少行；"
        "③ 用一句话汇总。")


def main():
    cfg = config.load()
    cfg["provider"] = "deepseek"
    if not config.active(cfg).get("api_key"):
        print("计划真机测试: 跳过（没填 key）")
        return 0

    tmp = Path(tempfile.mkdtemp(prefix="agent-plan-"))
    (tmp / "a.txt").write_text("第一行\n第二行\n", encoding="utf-8")
    (tmp / "b.txt").write_text("x\n", encoding="utf-8")

    cfg["work_dir"] = str(tmp)
    cfg["access"] = "standard"
    cfg["max_steps"] = 8
    tools.configure(cfg)
    tools.load_all()

    got = []
    agent = Agent(cfg, got.append)
    agent.add_user(TASK)
    agent.run()

    plans = [e for e in got if e["type"] == events.PLAN]
    steps = plans[-1]["steps"] if plans else []
    done = sum(1 for s in steps if s["state"] in ("done", "skip"))
    calls = [e["name"] for e in got if e["type"] == events.TOOL_CALL]

    checks = [
        ("列了计划", len(plans) >= 1),
        ("计划在 2~8 步之间", 2 <= len(steps) <= 8),
        ("中途更新过进度", len(plans) >= 2),
        ("最后一步走完或接近走完", bool(steps) and done >= len(steps) - 1),
        ("真的读了文件", any(c in ("list_dir", "read_file", "count_lines") for c in calls)),
        ("轮次走完", any(e["type"] == events.DONE for e in got)),
    ]
    bad = [n for n, ok in checks if not ok]
    print(f"计划真机测试 {len(checks) - len(bad)}/{len(checks)}: "
          + ("通过" if not bad else f"失败 → {bad}"))
    print(f"  更新 {len(plans)} 次，工具调用：{calls}")
    for p in plans:
        print(f"  {p['progress']} | " + " / ".join(
            f"{s['state']}:{s['text']}" for s in p["steps"]))

    shutil.rmtree(tmp, ignore_errors=True)
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())
