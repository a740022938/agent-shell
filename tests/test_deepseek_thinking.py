"""真实接口的思考模式验证：确认 thinking 参数被接受、推理内容能流回来。

会花一点钱（一次极短请求）。设置里没填 key 时会自己跳过。
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import config  # noqa: E402
from core.client import LLMClient  # noqa: E402


def call(cfg, thinking: bool):
    c = LLMClient(cfg)
    reasons, texts = [], []
    text, calls = c.stream(
        [{"role": "user", "content": "9.11 和 9.9 哪个大？只回答一个词。"}],
        [],
        on_delta=texts.append,
        on_reasoning=reasons.append,
        thinking=thinking,
    )
    return "".join(reasons), text or "".join(texts), calls


def main():
    cfg = config.load()
    cfg["provider"] = "deepseek"
    p = config.active(cfg)
    if not p.get("api_key"):
        print("思考模式测试: 跳过（没填 DeepSeek key）")
        return 0

    on_r, on_t, _ = call(cfg, True)
    off_r, off_t, _ = call(cfg, False)

    checks = [
        ("开思考时收到推理内容", len(on_r) > 20),
        ("开思考时答案非空", bool(on_t.strip())),
        ("关思考时没有推理内容", len(off_r) == 0),
        ("关思考时答案非空", bool(off_t.strip())),
    ]
    bad = [n for n, ok in checks if not ok]
    print(f"思考模式测试 {len(checks) - len(bad)}/{len(checks)}: "
          + ("通过" if not bad else f"失败 → {bad}"))
    print(f"  开：推理 {len(on_r)} 字 → {on_t.strip()[:40]}")
    print(f"  关：推理 {len(off_r)} 字 → {off_t.strip()[:40]}")
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())
