"""折叠阈值：贴了代码块就放宽，纯散文照旧折。

起因是模型按要求把 493 行代码完整贴出来，界面只给看 37 行，
剩下的变成「展开全部（还有 453 行）」——用户要的是能看全的代码。
"""
import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import markdown as md  # noqa: E402
from ui.widgets.chat_view import fold_head, fold_limit  # noqa: E402

PASS = 0
FAIL = 0


def chk(name: str, cond: bool, extra: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ok  {name}")
    else:
        FAIL += 1
        print(f"  !!  {name}   {extra}")


def main() -> int:
    print("— 阈值分档 —")
    chk("纯文字按 60 行折", fold_limit("a\nb") == 60, fold_limit("a\nb"))
    chk("含代码块放宽到 600 行", fold_limit("```\nx = 1\n```") == 600)
    chk("纯文字折起来露 40 行", fold_head("abc") == 40)
    chk("含代码块露 150 行", fold_head("```\nx\n```") == 150)

    print("— 真实场景 —")
    body = "\n".join(f"第 {i} 行" for i in range(380))
    reply = body + "\n```python\nprint(1)\n```\n| a | b |\n|---|---|\n| 1 | 2 |"
    n = len(reply.split("\n"))
    chk(f"{n} 行含代码的回复不折", n <= fold_limit(reply) or fold_limit(reply) == 600)

    h = md.render(reply, md.LIGHT, collapsed=False)
    chk("不折时不留展开链接", "展开全部" not in h, h[:120])

    print("— 负数兜底 —")
    long_txt = "\n".join(f"第 {i} 行" for i in range(100))
    h = md.render(long_txt, md.LIGHT, collapsed=True, max_lines=60, head_lines=150)
    chk("head 超过总行数时不冒出负数", "还有 -" not in h)
    chk("这种情况也不留展开链接", "展开全部" not in h)

    h = md.render(long_txt, md.LIGHT, collapsed=True, max_lines=60, head_lines=40)
    chk("正常折叠仍有展开链接", "展开全部（还有 60 行）" in h, h[-200:])

    print(f"\n折叠阈值：{PASS} 通过 / {FAIL} 失败")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
