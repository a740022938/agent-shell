"""右栏「按内容呼吸」：空的不占地方，有内容的不切行。

第七十三刀改的就是这一件事：右栏两个面板原来各拿一半高度，
一个是空的（一行灰字摆在大黑框正中），另一个内容多到从底部硬切半行。
这里不靠眼睛，直接把三个数盯住：

- `Panel.set_fit(h)`：整块高度必须精确等于「标题 + h」，折叠/展开都守住
- `ToolPanel.body_height()`：空=一行，有卡按张数长，封顶 MAX_BODY_H
- 主窗口接线：加一张卡 → 流水面板变高；`reset()` → 回到一行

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
from ui.widgets.tool_panel import (EMPTY_BODY_H, MAX_BODY_H,   # noqa: E402
                                   ToolPanel)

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

print("\n[4] ToolPanel.body_height：空的一行，有卡按张数长")
tp = ToolPanel()
ok(tp.body_height() == EMPTY_BODY_H, f"空 → {tp.body_height()}（一行）")

seen: list = []
tp.content_changed.connect(seen.append)
tp.add_call("list_dir", {"path": "."}, "c1")
ok(seen == [True], f"加卡会喊一声「有内容了」，实际 {seen}")
one = tp.body_height()
ok(EMPTY_BODY_H < one <= MAX_BODY_H, f"一张卡 → {one}，介于一行和封顶之间")

for i in range(2, 22):
    tp.add_call(f"t{i}", {}, f"c{i}")
ok(tp.body_height() == MAX_BODY_H, f"二十一张卡封顶在 {MAX_BODY_H}，实际 {tp.body_height()}")

print("\n[5] 清空：回到一行，并且喊「没内容了」")
tp.reset()
ok(tp.body_height() == EMPTY_BODY_H, f"reset 后 → {tp.body_height()}")
ok(seen[-1] is False, f"最后一声是 False，实际 {seen[-1]}")

print("\n[6] 主窗口接线：流水面板真的跟着长 / 跟着收")
from ui.main_window import MainWindow                          # noqa: E402

w = MainWindow()
w.resize(1280, 900)
w.show()
app.processEvents()

empty_h = w.flow_panel.height()
ok(empty_h == HEADER_H + EMPTY_BODY_H, f"空的流水面板 = 标题 + 一行（{empty_h}）")

w.flow.add_call("read_file", {"path": "a.txt"}, "x1")
w.flow.finish("x1", True, "内容", 0.12)
app.processEvents()
grew = w.flow_panel.height()
ok(grew > empty_h, f"加一张卡后面板变高：{empty_h} → {grew}")
ok(grew <= HEADER_H + MAX_BODY_H, "不超过封顶")

print("\n[7] 进度拿剩下的高度：流水不让位，计划就会被挤")
ok(w.progress_panel.height() > grew, f"进度 {w.progress_panel.height()} 仍比流水 {grew} 高")

print("\n[8] 计划区收放：三步的计划不该留一屏空白")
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

w.flow.reset()
app.processEvents()
ok(w.flow_panel.height() == HEADER_H + EMPTY_BODY_H,
   f"清空后回到一行（{w.flow_panel.height()}）")

print(f"\n{'=' * 46}\n通过 {PASS} / 失败 {FAIL}\n{'=' * 46}")
sys.exit(1 if FAIL else 0)
