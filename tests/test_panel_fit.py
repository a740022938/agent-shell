"""右栏「按内容呼吸」+ 时间线「一步能点开」：空的不占地方，有内容的不切行。

第七十三刀改的是右栏：两个面板原来各拿一半高度，一个是空的（一行灰字摆在
大黑框正中），另一个内容多到从底部硬切半行。
第七十四刀把「工具流水」整块并进对话里的时间线，右栏只剩「进度」一块。

这里不靠眼睛，直接把数字和控件状态盯住：

- `Panel.set_fit(h)`：整块高度必须精确等于「标题 + h」，折叠/展开都守住
- `StepLine`：默认一行，点开才出详情；失败那一步收工就自动摊开
- 主窗口：右栏只剩「进度」；工具调用进的是对话里的时间线，不是右边的面板

跑法：venv\\Scripts\\python.exe tests\\test_panel_fit.py
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")      # 不弹窗

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtWidgets import (QApplication, QLabel, QSizePolicy,   # noqa: E402
                               QWidget)

from ui.widgets.panel import HEADER_H, Panel                  # noqa: E402
from ui.widgets.timeline import Timeline                      # noqa: E402

app = QApplication.instance() or QApplication([])

PASS = FAIL = 0


def ok(cond, what: str) -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ok   {what}")
    else:
        FAIL += 1
        print(f"  FAIL {what}")


print("\n[1] Panel.set_fit：高度精确等于「标题 + 身体」")
body = QLabel("内容")
p = Panel("测试", body, expanded=True)
p.set_fit(40)
ok(p.height() == HEADER_H + 40, f"fit(40) → 高 {p.height()}，应为 {HEADER_H + 40}")
ok(p.minimumHeight() == p.maximumHeight() == HEADER_H + 40, "上下界都钉死，谁也拉不动它")
ok(not p.body.isHidden(), "身体还在（不是被藏起来凑出来的高度）")

print("\n[2] 折叠 / 展开都得守住这个高度")
p.set_expanded(False)
ok(p.height() == HEADER_H, f"收起 → 只剩标题条（{p.height()}）")
p.set_expanded(True)
ok(p.height() == HEADER_H + 40, f"展开 → 回到 {HEADER_H + 40}，实为 {p.height()}")

print("\n[3] set_fit(0) 交回「抢剩余空间」")
p.set_fit(0)
ok(p.sizePolicy().verticalPolicy() == QSizePolicy.Expanding, "重新允许纵向拉伸")
ok(p.maximumHeight() > HEADER_H + 1000, f"上限放开到 {p.maximumHeight()}")
ok(p.minimumHeight() == HEADER_H + 110, f"下限回到 {HEADER_H + 110}")

print("\n[4] 时间线一步：默认一行，点开才出详情")
tl = Timeline()
tl.add_call("read_file", {"path": "a.txt"}, "c1")
step = tl._lines["c1"]
ok(step.height() > 0 and not step._open, "刚起步是收起的")
ok(step.detail.isHidden(), "详情默认不摊开（正文不该被一串小字顶下去）")
step.set_open(True)
ok(not step.detail.isHidden(), "点一下就摊开")
step.set_open(False)
ok(step.detail.isHidden(), "再点一下收起")

print("\n[5] 收工：成功不自动摊开，失败自动摊开并把回执带进去")
tl.add_call("write_file", {"path": "b.txt"}, "c2")
tl.finish("c2", True, 0.3, "已写入 b.txt")
ok(tl._lines["c2"].detail.isHidden(), "成功的那步保持收起")
ok(tl._lines["c2"].detail._state[1] == "已写入 b.txt", "回执真的存在详情里，不是只留个「成了」")

tl.add_call("read_file", {"path": "没有这个文件"}, "c3")
tl.finish("c3", False, 0.2, "找不到这个文件")
ok(not tl._lines["c3"].detail.isHidden(), "失败那步自动摊开——出事了原因不该等人去点")
ok("找不到" in (tl._lines["c3"].detail.body.text() or ""), "摊开的是真实原因")

print("\n[6] 历史回放：只存了「调了什么」，详情老实说返回没存")
tl2 = Timeline()
tl2.restore([{"name": "read_file", "args": {"path": "x"}, "ok": True, "secs": 0.4}],
            span=0.4)
h = tl2._lines["h0"]
ok(h.detail.isHidden(), "历史一律收起，不自己摊开")
h.set_open(True)
ok("旧会话" in (h.detail.body.text() or ""), "摊开只说「只存了调了什么」，不假装无输出")

print("\n[7] 主窗口接线：右栏只剩「进度」，工具调用进对话")
from ui.main_window import MainWindow                          # noqa: E402

w = MainWindow()
w.resize(1280, 900)
w.show()
app.processEvents()

ok(not hasattr(w, "flow_panel"), "「工具流水」面板已经不在了")
ok(not hasattr(w, "flow"), "连它的数据对象一起撤了，没留半截")
# 窗口里没被显式藏起来的 Panel 只该有一个：进度（运行信息那个是 hide() 的）
shown = [p for p in w.findChildren(Panel) if not p.isHidden()]
ok(len(shown) == 1 and shown[0] is w.progress_panel,
   f"右栏只剩「进度」一块（实为 {[p.title.text() for p in shown]}）")

w.chat.append_step("read_file", {"path": "a.txt"}, "x1")
w.chat.finish_step("x1", True, 0.12, "内容")
app.processEvents()
row = w.chat._bot
ok(row is not None and row.timeline._order == ["x1"], "这一步落在对话里的时间线，不在别处")
ok(row.timeline._lines["x1"].detail._state[1] == "内容", "回执跟着到了那一步")

print("\n[8] 计划区收放：三步的计划不该留一屏空白")
# 第七十六刀：开窗那一刻计划是空的，必须已经收成一行——原来的顺序是
# _reset_view 先清计划（那时 viewport 宽度还是 0，量身高直接 return），
# 于是它停在默认的 150px，空态那句话底下压着一大块空白（真机截图里就是这个）。
ok(w.plan_view.height() <= 40,
   f"刚开窗、还没计划时也不许留一大块空白（实为 {w.plan_view.height()}）")

w.plan.set_steps([{"text": "第一步", "state": "done"},
                  {"text": "第二步", "state": "todo"}], "1/2")
app.processEvents()
small = w.plan_view.height()

w.plan.set_steps([{"text": f"第 {i} 步" + "（这句长一点，逼它换行）" * 2,
                   "state": "todo"} for i in range(12)], "0/12")
app.processEvents()
big = w.plan_view.height()
ok(big > small, f"步骤变多，计划区变高：{small} → {big}")
ok(big <= 150, f"最多 150，多了自己滚（实际 {big}）")

print(f"\n{'=' * 46}\n通过 {PASS} / 失败 {FAIL}\n{'=' * 46}")
sys.exit(1 if FAIL else 0)
