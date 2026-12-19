"""DeepSeek 真实连通测试：验证鉴权、接口地址、SSE 流式解析。

需要 API Key，二选一：写进 config.json 的 providers.deepseek.api_key，
或设置环境变量 DEEPSEEK_API_KEY。
"""
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import config  # noqa: E402
from core.client import LLMClient, ModelError  # noqa: E402


def main():
    cfg = config.load()
    cfg["provider"] = "deepseek"
    p = config.active(cfg)

    if not p["api_key"]:
        print("缺 API Key。二选一：")
        print("  1) 界面 → 设置 → 服务商选 DeepSeek → 填 API Key → 保存")
        print("  2) setx DEEPSEEK_API_KEY sk-xxxx   然后重开终端")
        return 2

    print(f"目标：{p['base_url']}")
    print(f"模型：{p['model']}")
    print("提问：用一句话介绍你自己\n")
    print("回答：", end="", flush=True)

    t0 = time.time()
    try:
        text, calls = LLMClient(cfg).stream(
            [{"role": "user", "content": "用一句话介绍你自己，不要用 Markdown。"}],
            [],
            on_delta=lambda s: (sys.stdout.write(s), sys.stdout.flush()),
        )
    except ModelError as e:
        print(f"\n\n失败：{e}")
        return 1

    print(f"\n\n耗时 {time.time() - t0:.1f}s，{len(text)} 字，工具调用 {len(calls)} 个"
          f" → 流式链路正常")
    return 0


if __name__ == "__main__":
    sys.exit(main())
