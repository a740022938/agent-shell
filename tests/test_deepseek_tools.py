"""DeepSeek 真实工具调用回合：读文件 → 写文件，验证 tool_calls 全链路。

需要 API Key。会在 D:\\agent-work 里生成 总结.txt。
"""
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import config, events, tools  # noqa: E402
from core.agent import Agent  # noqa: E402


def main():
    cfg = config.load()
    cfg["provider"] = "deepseek"
    cfg["max_steps"] = 5
    tools.configure(cfg)
    tools.load_all()

    got = []
    agent = Agent(cfg, got.append)
    agent.add_user(
        "工作目录里有个 测试清单.txt。先读它，数清有几条内容；"
        "然后在工作目录新建 总结.txt，正文只写一行：共 N 条（N 换成实际条数）。"
    )

    t0 = time.time()
    agent.run()

    for ev in got:
        t = ev["type"]
        if t == events.DELTA:
            print(f"[文本] {ev['text']}")
        elif t == events.TOOL_CALL:
            print(f"[调用] {ev['name']} {ev['args']}")
        elif t == events.TOOL_RESULT:
            print(f"[结果] ok={ev['ok']} {ev['elapsed']:.2f}s -> {ev['output'][:120]!r}")
        elif t == events.STEP:
            print(f"[步] {ev['index']}/{ev['of']}")
        elif t == events.ERROR:
            print(f"[错误] {ev.get('message')}")
        elif t == events.DONE:
            print("[完成]")

    print(f"\n总耗时 {time.time() - t0:.1f}s")

    calls = [e for e in got if e["type"] == events.TOOL_CALL]
    oks = [e for e in got if e["type"] == events.TOOL_RESULT and e["ok"]]
    done = any(e["type"] == events.DONE for e in got)
    out_file = Path(tools.WORK_DIR) / "总结.txt"
    wrote = out_file.exists()
    body = out_file.read_text(encoding="utf-8").strip() if wrote else ""

    print(f"工具调用 {len(calls)} 次，成功 {len(oks)} 次，收尾 {done}，产出文件 {wrote}")
    if wrote:
        print(f"总结.txt 内容：{body}")

    all_ok = done and len(oks) >= 2 and wrote
    print("\n真实工具回合:", "通过" if all_ok else "失败")
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
