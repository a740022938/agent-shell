"""控件树的回归测试：挑控件的规矩不能松，找不到就必须说找不到。

要钉死的错：**名字对不上却点了个别的，还报成功**。
真机上已经抓到过一次——说要「七十七」，它去点了「七」，报告「程序化点击成功」。
所以这里重点验反向匹配默认是关的。

不碰真窗口的部分全部用构造的清单测（任何机器都能跑）；
真窗口只在「应该老实报错」的方向上碰一下。

跑法：venv\\Scripts\\python.exe tests\\test_uia.py
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core import uia                                  # noqa: E402

PASS = FAIL = 0


def ok(cond, what: str) -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ✓ {what}")
    else:
        FAIL += 1
        print(f"  ✗ {what}")


def ctl(name: str, w: int = 80, h: int = 40, kind: str = "按钮") -> dict:
    return {"kind": kind, "name": name, "x": 0, "y": 0, "w": w, "h": h, "invoke": True}


def main() -> int:
    print("— 挑控件的规矩（纯函数，_pick）")

    pick = uia._pick

    ok(pick([], "清除") is None, "清单是空的 → 找不到")
    ok(pick([ctl("清除")], "  ") is None, "要找的名字是空白 → 找不到")
    ok(pick([ctl("清除")], "") is None, "要找的名字是空串 → 找不到")

    bank = [ctl("清除所有记忆"), ctl("清除"), ctl("清除历史")]
    got = pick(bank, "清除")
    ok(got is not None and got["name"] == "清除", "「清除」全等优先，不被「清除所有记忆」抢走")

    got = pick([ctl("清除所有记忆"), ctl("清除历史")], "清除")
    ok(got is not None and got["name"] == "清除历史", "只有包含匹配时，取名字最短的那个")

    ok(pick([ctl("七")], "七十七") is None,
       "反向默认关：「七十七」不该点到「七」（真机上踩过）")

    got = pick([ctl("七")], "七十七", reverse=True)
    ok(got is not None and got["name"] == "七", "显式要反向时，才允许拿「七」顶「七十七」")

    ok(pick([ctl("清除所有记忆")], "清除", exact=True) is None,
       "exact=True 时只认全等，不认包含")

    got = pick([ctl("保存", 30, 20), ctl("保存", 200, 120)], "保存", exact=True)
    ok(got is not None and got["w"] == 30, "全等命中多个时，取清单里第一个（先到先得，不瞎挑）")

    same = [ctl("确定", 60, 30)]
    ok(pick(same, "确定") is same[0], "命中时返回的是清单里那个对象本身，不是副本")

    longname = ctl("打开历史记录浮出控件", kind="按钮")
    ok(pick([longname], "历史")["name"] == longname["name"], "要找的字在长名字里 → 能命中长名字")

    print("— 控件类型说人话（_KIND）")
    ok(uia._KIND.get(50000) == "按钮", "50000 → 按钮")
    ok(uia._KIND.get(50020) == "文字", "50020 → 文字")
    ok(uia._KIND.get(50004) == "输入框", "50004 → 输入框")
    ok(uia._KIND.get(59999, "控件59999") == "控件59999", "没登记的类型 → 控件编号，不报错")

    print("— 该往哪儿填字（_pick_input，纯函数）")

    def box(name: str, x: int, y: int, w: int = 200, h: int = 26,
            kind: str = "输入框") -> dict:
        return {"kind": kind, "name": name, "x": x, "y": y, "w": w, "h": h,
                "invoke": False, "named": bool(name)}

    pikin = uia._pick_input
    ok(pikin([], "任意") is None, "没有控件 → 找不到输入框")
    ok(pikin([box("确定", 0, 0, kind="按钮")], "") is None,
       "只有一个按钮、没有输入类控件 → 老实说找不到")
    ok(pikin([box("甲", 0, 0), box("乙", 0, 200)], "")["name"] == "甲",
       "不给名字 → 用第一个输入框")
    ok(pikin([box("打开(O):", 80, 0)], "打开(O):")["name"] == "打开(O):",
       "名字本身就是输入框的名字 → 直接命中")
    ok(pikin([box("", 80, 0)], "") is not None,
       "输入框没有名字、也没给名字 → 照样能用（第一个）")

    # 最常见的对话框布局：文字在左、输入框在右
    lab = box("复制字符(A):", 30, 100, w=140, h=20, kind="文字")
    right = box("", 180, 98, w=200, h=26)
    far = box("", 180, 300, w=200, h=26)
    got = pikin([lab, right, far], "复制字符(A):")
    ok(got is right, "标签在左 → 取右边同一水平带里的那个，不取下面那一行")

    # 上下两个输入框都在右边，挑对齐的那个
    up = box("", 180, 96, w=200, h=26)
    dn = box("", 180, 160, w=200, h=26)
    ok(pikin([lab, up, dn], "复制字符(A):") is up, "右边有两个时，取中心线对齐的那个")

    # 文字在上、输入框在下
    lab2 = box("名称:", 30, 100, w=60, h=20, kind="文字")
    under = box("", 30, 126, w=300, h=26)
    ok(pikin([lab2, under], "名称:") is under, "标签在上 → 取正下方最近的输入框")

    # 标签找不到，退到「输入框名字里含这个词」
    ok(pikin([box("搜索内容", 0, 0)], "内容")["name"] == "搜索内容",
       "标签找不到时，退到输入框名字含这个词")
    ok(pikin([box("甲", 0, 0)], "完全不相干") is None,
       "怎么都沾不上 → 返回 None，不硬塞一个")

    print("— 表单框 vs 列表格子（_form_boxes，纯函数）")
    # 另存为对话框的真实几何：文件列表 350,402 1024x495，文件名框在列表下面
    lst = {"kind": "列表", "name": "项目视图", "x": 350, "y": 402, "w": 1024, "h": 495,
           "invoke": False, "named": True}
    cell = box("名称", 386, 435, w=236, h=22)          # 列表里的一格，被报成「输入框」
    name_box = box("文件名:", 318, 911, w=1031, h=19)
    search = box("搜索框", 1166, 343, w=170, h=17)

    got = uia._form_boxes([lst, cell, name_box, search])
    ok(got == [name_box, search], "列表里的格子被剔掉，只剩表单框")
    ok(uia._pick_input([lst, cell, name_box, search], "") is name_box,
       "不给名字时取最宽的那个（文件名框），不去碰搜索框")
    ok(uia._pick_input([lst, cell], "") is None,
       "只有列表格子 → 找不到表单框，不往文件列表里写字")
    ok(uia._pick_input([lst, cell, name_box], "文件名:") is name_box,
       "给了名字照样能精确命中表单框")

    print("— 文本归一化（_plain）")
    ok(uia._plain("AB\r") == "AB", "Win32 输入框尾部的 \\r 要去掉，否则成功会判成失败")
    ok(uia._plain("a\r\nb") == "a\nb", "\\r\\n 归一成 \\n")
    ok(uia._plain("  空格  ") == "空格", "首尾空白去掉")

    print("— 用不了的时候要老实说（不崩、不瞎点）")
    a = uia.available()
    s = uia.status()
    ok(isinstance(a, bool), f"available() 返回真假（现在 {a}）")
    ok(isinstance(s, str) and s.strip() != "", f"status() 是一句人话：{s}")
    ok(("就绪" in s) == a, "就绪和可用状态一致")
    ok(uia.find("这个窗口根本不存在_测试用", "随便") is None,
       "窗口不存在 → find 返回 None，不抛异常")

    ok2, say, pt = uia.click("这个窗口根本不存在_测试用", "随便")
    ok(ok2 is False and "找不到窗口" in say and pt is None,
       f"窗口不存在 → 点失败并说明原因：{say[:30]}")

    ok3, say3, pt3 = uia.set_value("这个窗口根本不存在_测试用", "", "随便")
    ok(ok3 is False and "找不到窗口" in say3,
       f"窗口不存在 → 填字也失败并说明原因：{say3[:30]}")

    got_ok, why = uia.read_value("这个窗口根本不存在_测试用", "")
    ok(got_ok is False and "找不到窗口" in why,
       f"窗口不存在 → 读值老实说读不到：{why[:30]}")

    print(f"\n{'=' * 46}\n通过 {PASS}，失败 {FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
