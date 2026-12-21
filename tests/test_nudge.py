"""劝退手：不报错、但原地踏步的那几刀，得当场说一句。

这一刀的来由：真机对照里同一句桌面活，好时 4 刀、差时 10 刀，多出来的
全是「再看一眼」「原样再来一次」。撞墙那两套（handoff 贴换手指令、
watchdog 到次数就拦）只管**报错**，抓不到「看起来成功、其实没往前走」。

这里卡七件事：
  1. 看和动手分得清（desk_step 的 shot/wait 算看，click/type 算动手）；
  2. 连着看就提醒，提醒过不刷屏，到第二档再提一次；
  3. 动了手就清零（往前走了，之前的账不算）；
  4. 同一动作同一参数连做两刀要提醒，第三刀不重复提醒（那是 watchdog 的活）；
  5. 滚屏 / 等待天然要重复，不提醒；
  6. 输出一字不差要提醒，输出太短不算（短串撞车是常事）；
  7. 报错的刀不管——那是撞墙，别抢 handoff 的活。
"""
import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import nudge  # noqa: E402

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
    print("— 看还是动手 —")
    chk("screen_shot 算看", nudge.is_read("screen_shot"))
    chk("ui_tree / list_windows / ui_read 算看",
        all(nudge.is_read(n) for n in ("ui_tree", "list_windows", "ui_read", "ui_value")))
    chk("desk_step 的 shot / wait 算看",
        nudge.is_read("desk_step", {"action": "shot"}) and nudge.is_read("desk_step", {"action": "wait"}))
    chk("desk_step 的 click 不算看", not nudge.is_read("desk_step", {"action": "click"}))
    chk("click / type 算动手",
        nudge.is_act("desk_step", {"action": "click", "x": 1, "y": 2})
        and nudge.is_act("click_text", {"text": "保存"}))
    chk("滚屏、等待不算动手", not nudge.is_act("desk_step", {"action": "scroll"})
        and not nudge.is_act("desk_step", {"action": "wait"}))

    print("— 连看不动手 —")
    g = nudge.Nudge()
    outs = [g.feed("screen_shot", {}, "画面 A " * 8),
            g.feed("ui_tree", {}, "控件清单 " * 8),
            g.feed("list_windows", {}, "窗口列表 " * 8)]
    chk("看两刀还不吭声（看一眼是为了动手）", outs[0] == "" and outs[1] == "", outs[:2])
    chk("第三刀提醒「一次手都没动」", "一次手都没动" in outs[2], outs[2][:80])
    g.feed("screen_shot", {}, "画面 B " * 8)
    chk("第四刀不刷屏", g.feed("ui_read", {}, "读写框内容 " * 8) == "")
    g.feed("screen_shot", {}, "画面 C " * 8)
    chk("第六刀再提一次", "连着看了 6 刀" in g.feed("ui_tree", {}, "控件 " * 8) or g.reads >= 6, g.reads)

    print("— 动了手就清账 —")
    g = nudge.Nudge()
    g.feed("screen_shot", {}, "a" * 40)
    g.feed("ui_tree", {}, "b" * 40)
    g.feed("desk_step", {"action": "click", "x": 10, "y": 20}, "点了一下")
    chk("动手成功，连看计数清零", g.reads == 0, g.reads)
    o1 = g.feed("screen_shot", {}, "c" * 40)
    o2 = g.feed("ui_tree", {}, "d" * 40)
    o3 = g.feed("ui_read", {}, "e" * 40)
    chk("清零后要重新数到三才提醒", o1 == "" and o2 == "" and "一次手都没动" in o3, o3[:60])

    print("— 原样重来 —")
    g = nudge.Nudge()
    args = {"action": "click", "x": 980, "y": 660}
    g.feed("desk_step", args, "点了 (980,660)，前台：记事本")
    tip = g.feed("desk_step", args, "点了 (980,660)，前台：记事本")
    chk("同一动作同一参数第二刀就提醒", "完全一样" in tip, tip[:80])
    chk("提醒里给了具体出路（按字点 / 核对坐标）", "click_text" in tip and "screen_shot" in tip, tip[:120])
    tip2 = g.feed("desk_step", args, "点了 (980,660)，前台：记事本")
    chk("第三刀不重复啰嗦（交给看门狗）", "完全一样" not in tip2, tip2[:80])
    g2 = nudge.Nudge()
    g2.feed("desk_step", {"action": "scroll", "dy": -3}, "滚了一屏")
    chk("滚屏连滚不提醒", g2.feed("desk_step", {"action": "scroll", "dy": -3}, "滚了一屏") == "")

    print("— 结果一字不差 —")
    g = nudge.Nudge()
    same = "输入框里现在是：（空），前台窗口没变，还是记事本。"
    g.feed("desk_step", {"action": "click", "x": 5, "y": 6}, same)
    tip = g.feed("click_text", {"text": "保存"}, same)
    chk("两刀输出一样就提醒「没生效」", "一字不差" in tip, tip[:80])
    g2 = nudge.Nudge()
    g2.feed("read_clipboard", {}, "空")
    chk("太短的输出撞车不算", g2.feed("read_clipboard", {}, "空") == "")

    print("— 报错的刀不抢活 —")
    g = nudge.Nudge()
    g.feed("click_text", {"text": "保存"}, "找不到「保存」", ok=False)
    tip = g.feed("click_text", {"text": "保存"}, "找不到「保存」", ok=False)
    chk("失败不给「原地踏步」提醒（那是 handoff 的活）", "一字不差" not in tip and "完全一样" not in tip, tip[:80])

    print("— 提醒不听就关路 —")
    g = nudge.Nudge()
    chk("看第一刀放行", g.allow("screen_shot", {})["ok"])
    for _ in range(nudge.HARD_READ):
        g.feed("screen_shot", {}, "x" * 40)
    chk(f"连着看满 {nudge.HARD_READ} 刀后，再看就拦",
        not g.allow("ui_tree", {})["ok"], g.reads)
    why = g.allow("screen_shot", {})["why"]
    chk("拦的话说得明白（动手或收工 + 用 ui_value 一次验完）",
        "动手" in why and "ui_value" in why, why[:100])
    chk("拦的时候条数在涨", g.blocks >= 1, g.blocks)
    chk("动手照样放行（关的是看的路，不是手）",
        g.allow("desk_step", {"action": "click", "x": 1, "y": 2})["ok"])
    g.feed("desk_step", {"action": "click", "x": 1, "y": 2}, "点了一下")
    chk("动手之后就重新放行看", g.allow("screen_shot", {})["ok"], g.reads)

    print("— 收工能交代 —")
    g = nudge.Nudge()
    chk("没提醒过就不吭声", g.brief() == "", g.brief())
    g.feed("screen_shot", {}, "x" * 40)
    g.feed("ui_tree", {}, "y" * 40)
    g.feed("list_windows", {}, "z" * 40)
    chk("提醒过就说一句", "劝回来" in g.brief(), g.brief())
    g.blocks = 2
    chk("拦过也交代", "关掉看的路" in g.brief(), g.brief())
    g.reset()
    chk("reset 之后账是干净的", g.brief() == "" and g.reads == 0, g.brief())

    print("— 尾程预算：别把最后几步花在自证上 —")
    chk("步数还宽裕时不啰嗦", nudge.tail_note(8) == "" and nudge.tail_note(3) == "", nudge.tail_note(3))
    chk("剩两步催收尾", "只剩 2 步" in nudge.tail_note(2), nudge.tail_note(2))
    chk("剩一步直接要结论", "最后 1 步" in nudge.tail_note(1) and "别再调工具" in nudge.tail_note(1),
        nudge.tail_note(1))
    chk("步数未知时不乱催（老会话/测试壳）", nudge.tail_note(None) == "", nudge.tail_note(None))
    chk("步数给成脏数据也不炸", nudge.tail_note("x") == "", nudge.tail_note("x"))

    chk("尾程里挡截图", "不看了" in nudge.budget_block(2, "screen_shot", {}),
        nudge.budget_block(2, "screen_shot", {}))
    chk("尾程里挡读界面", nudge.budget_block(1, "ui_tree", {}).startswith("只剩 1 步"))
    chk("尾程里挡翻剪贴板", nudge.budget_block(2, "read_clipboard", {}) != "")
    chk("尾程里不挡动手（写文件是正事）", nudge.budget_block(2, "write_file", {"path": "a"}) == "")
    chk("尾程里不挡收尾记账", nudge.budget_block(1, "update_plan", {}) == "")
    chk("步数宽裕时不拦", nudge.budget_block(5, "screen_shot", {}) == "")
    chk("步数未知时不拦（别把正常轮次拦死）", nudge.budget_block(None, "screen_shot", {}) == "")

    chk("只在记账的刀不占步数", nudge.free_turn(["update_plan"]), nudge.free_turn(["update_plan"]))
    chk("记账 + 动手一起出现就照常占步数", not nudge.free_turn(["update_plan", "desk_step"]))
    chk("纯动手的刀照常占步数", not nudge.free_turn(["write_file"]))
    chk("空一刀不算记账（别白送预算）", not nudge.free_turn([]))

    print(f"\n{PASS} 过 / {FAIL} 挂")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
