"""真实模型验证备份闭环：故意改坏文件，让模型自己用 restore_file 救回来。"""
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import config, events, tools  # noqa: E402
from core.agent import Agent  # noqa: E402
from core.tools import registry  # noqa: E402

ORIGINAL = "第一条：会读文件\n第二条：会写文件\n第三条：边界不出沙箱\n"


def main():
    cfg = config.load()
    # 不写死服务商：跟随当前配置（默认本地 8B，不烧云端 token）。
    # 原来这里硬编码 "deepseek"，等于每跑一次都在花线上余额。
    cfg["max_steps"] = 8
    tools.configure(cfg)
    tools.load_all()

    target = Path(tools.WORK_DIR) / "测试清单.txt"
    target.write_text(ORIGINAL, encoding="utf-8")

    # 模拟"手滑覆盖"：这一步会产生备份
    print("预置破坏：", registry.call(
        "write_file", {"path": "测试清单.txt", "content": "全删了\n"}))
    print("当前内容：", repr(target.read_text(encoding="utf-8")))

    got = []
    agent = Agent(cfg, got.append)
    agent.add_user(
        "我刚才手滑把工作目录里的 测试清单.txt 覆盖成只剩一行了，内容全丢了。"
        "请把它恢复成之前完整的三个条目。"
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
            print(f"[结果] ok={ev['ok']} {ev['elapsed']:.2f}s -> {ev['output'][:100]!r}")
        elif t == events.ERROR:
            print(f"[错误] {ev.get('message')}")

    print(f"\n总耗时 {time.time() - t0:.1f}s")
    now = target.read_text(encoding="utf-8")
    print(f"恢复后内容：{now!r}")

    used_restore = any(e["type"] == events.TOOL_CALL and e["name"] == "restore_file"
                       for e in got)
    ok = used_restore and now.strip() == ORIGINAL.strip()
    print("真实回退:", "通过" if ok else f"失败（用了 restore={used_restore}）")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
