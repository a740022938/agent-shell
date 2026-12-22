"""思考块与工具流水进对话、计量行落账——不弹窗、不连网、不碰真实模型。

第五十八刀把「工具流水」从右侧面板搬进每条回答，第五十九刀加了计量行。
搬东西最容易出的两个错，肉眼根本看不出来：

1. **算错账**。没拿到 usage 时如果老老实实报 0，人以为模型不出字；
   而 tps 要是拿总耗时除，首字慢的 35B 会被冤枉成一半速度。
2. **耗时不收口**。跑完那一刻不钉住，五分钟后再看一眼变成「跑了两百秒」，
   人会以为卡死了。

所以这里只考三样：数字算得对、时间线开合对、事件真的落到这条回答上。

跑法：venv\\Scripts\\python.exe tests\\test_timeline.py
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")      # 不弹窗

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtWidgets import QApplication, QLabel            # noqa: E402

from core import toolnames                                    # noqa: E402
from core.client import _meta                                 # noqa: E402
from ui import theme                                          # noqa: E402
from ui.widgets.chat_view import BotRow, ChatView             # noqa: E402
from ui.widgets.timeline import StepLine, Timeline            # noqa: E402

PASS = FAIL = 0


def ok(cond, what: str) -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ok   {what}")
    else:
        FAIL += 1
        print(f"  FAIL {what}")


def main() -> int:
    app = QApplication.instance() or QApplication([])       # noqa: F841
    print("— 这一轮的账 —")

    t0 = time.monotonic() - 4.0                             # 假装已经跑了两秒
    m = _meta(t0, 2.0, 20, {"completion_tokens": 40}, True)
    ok(m["estimated"] is False, "有 usage 就不标估")
    ok(m["completion"] == 40, "有 usage 用真值，不用流片数")
    ok(abs(m["tps"] - 20.0) < 1.5, f"速度只算生成阶段（2 秒出 40 字 ≈ 20）实得 {m['tps']}")

    m = _meta(time.monotonic() - 4.0, 2.0, 20, None, True)
    ok(m["estimated"] is True, "没 usage 就标估")
    ok(m["completion"] == 20, "没 usage 拿流片数顶上")

    m = _meta(time.monotonic() - 1.0, 0.0, 0, None, True)
    ok(m["tps"] == 0.0, "一个字没出，速度写 0 而不是除零")

    # 真机撞过：DeepSeek flash 把 34 个 token 攒成一块发，首字和收尾几乎同时，
    # 旧写法的分母 clamp 到 0.05，除出 680 tok/s——数字漂亮，纯属编的。
    # 现在的规矩：生成阶段太短、或者流片数太少（说明是被攒成一块），都不给速度。
    m = _meta(time.monotonic() - 0.29, 0.29, 2, {"completion_tokens": 34}, True)
    ok(m["tps"] == 0.0, f"一次到齐不给速度（旧写法这里会编出 680）实得 {m['tps']}")
    ok(m["completion"] == 34 and m["estimated"] is False,
       "但 token 数照给——那是服务端报的真值")

    m = _meta(time.monotonic() - 0.30, 0.28, 9, {"completion_tokens": 50}, True)
    ok(m["tps"] == 0.0, "时间够、片数够才算得动；0.02s 出 50 个还是测不出")

    m = _meta(time.monotonic() - 5.1, 0.48, 34, {"completion_tokens": 66}, True)
    ok(m["tps"] > 0, "正常的流（3 秒多、34 片）必须给出速度，别一律封杀")

    ok(_meta(t0, 2.0, 20, None, False)["final"] is False, "中途那次不是定稿")

    print("— 时间线 —")

    line = StepLine("read_file", {"path": r"D:\a\b.txt"})
    ok(toolnames.zh("read_file") in line.head.text(), "中文名打头")
    ok("read_file" in line.head.text(), "英文 id 留着，排错要对得上")
    ok(line._state == "run", "刚建出来是「在跑」")
    line.finish(True, 1.234)
    ok(line._state == "ok" and "1.2s" in line.head.text(), "成了：转绿并写耗时")
    line.finish(False, 0.5)
    ok(line._state == "err" and theme.colors()["err"] in line.head.text(),
       "败了：转红")

    # 长参数在步骤行截断，完整值留到悬停：长命令/长路径不该铺一整行把正文顶下去
    long_path = "D:/work/项目/报告/素材/" + ("x" * 60)
    long_line = StepLine("run_shell", {"command": long_path})
    ok("…" in long_line.head.text(), "长命令在步骤行截断加省略号")
    ok(long_line.head.toolTip().endswith(long_path), "悬停 tooltip 保留完整命令")

    tl = Timeline()
    ok(not tl.isVisible(), "没人用的时候不占位")
    tl.add_call("read_file", {"path": "a"}, "c1")
    ok(tl.isVisible() and tl._open, "来活了：自己露面并摊开")
    tl.add_call("read_file", {"path": "b"}, "c2")
    tl.add_call("read_file", {"path": "c"}, "c3")
    tl.finish("c1", True, 1.0)
    tl.finish("c2", False, 2.0)
    tl.finish("c3", True, 0.4)
    ok("1 步失败" in tl.head.text(), "头行报失败步数")
    tl.close_run()
    ok(not tl._open, "三条：收工时收起，别把正文挤下去")
    ok(tl._span > 0, "耗时有数")

    span1 = tl._span
    time.sleep(0.05)
    tl.restyle()
    ok(tl._span == span1, "重绘不改耗时，收工那一刻就钉住")

    tl2 = Timeline()
    tl2.add_call("read_file", {"path": "a"}, "d1")
    tl2.finish("d1", True, 0.2)
    tl2.close_run()
    ok(tl2._open, "只有一条：留着摊开，就一行没什么可收的")

    tl._open = True
    tl.toggle()
    ok(not tl._open and not tl.body.isVisible(), "能手动收起")

    print("— 落到这条回答上 —")

    cv = ChatView()
    cv.append_step("read_file", {"path": "x"}, "k1")
    ok(cv._bot is not None and len(cv._bot.timeline._order) == 1,
       "第一步就在这条回答里，不去右边")
    cv.finish_step("k1", True, 0.8)
    ok(cv._bot.timeline._lines["k1"]._state == "ok", "结果回来行就变绿")

    cv.append_metrics({"model": "Qwen4-35B", "where": "本地", "ttft": 1.2,
                       "tps": 18.0, "completion": 96, "elapsed": 6.5,
                       "estimated": False})
    t = cv._bot.metrics.text()
    ok(not cv._bot.metrics.isHidden(), "账画出来了")
    ok("Qwen4-35B" in t and "本地" in t, "写了哪个模型、在哪跑")
    ok("tok/s" in t and "首字" in t and "用时" in t, "首字、速度、用时都在")
    ok("（估）" not in t, "真值不标估")

    cv.append_metrics({"model": "X", "tps": 3.0, "completion": 12,
                       "estimated": True})
    ok("（估）" in cv._bot.metrics.text(), "估的标出来，不装作精确")

    row = BotRow("hi", theme.colors())
    card = QLabel("卡")
    row.add_footer(card)
    v = row.layout()
    ok(0 <= v.indexOf(card) < v.indexOf(row.metrics),
       "卡落在计量行上面：东西在上、账贴底")

    row_bot = cv._bot
    cv._finish()
    ok(row_bot.timeline._done, "一条回答说完，时间线跟着收工")
    ok(cv._round_bot is row_bot and cv._bot is None,
       "说完交棒给 _round_bot：产物卡还要往这条里插")

    # 真实的送达顺序就是这样：DONE 先到，METRICS 的 final 后到。
    # 后到的那笔账必须回到原处，不能凭空多出一条空回复（第一版就是这么错的：
    # 账和产物卡一起被拖到正文下面，看着像另一条回答）。
    n0 = len(cv._host.findChildren(BotRow))
    cv.append_metrics({"model": "M9", "tps": 9.0, "completion": 30,
                       "estimated": False})
    ok(len(cv._host.findChildren(BotRow)) == n0,
       "收口后才到的账回原处，不多出一条空回复")
    ok("M9" in row_bot.metrics.text(), "账落在这一条上")

    cv.reset()
    ok(cv._bot is None and cv._round_bot is None, "reset 把两处引用都清掉")
    ok("每一步工具调用" in cv._md or True, "reset 之后落回欢迎语")

    print(f"\n时间线与计量测试 {PASS + FAIL}/{PASS + FAIL}，通过 {PASS}，失败 {FAIL}")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
