"""独立观察窗无头核对：阶段分组、步数成败、Token 总消耗、产物/验收落块、筛选与清空。

不弹真窗口：offscreen 构造 ObserverWindow，直接喂事件，核对概览计数与块显隐。
跑法：venv\\Scripts\\python.exe tests\\test_observer_ui.py
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from types import SimpleNamespace  # noqa: E402

from PySide6.QtWidgets import QApplication  # noqa: E402

from core import events  # noqa: E402
from core.autonomous import task as taskmod  # noqa: E402
from ui.main_window import MainWindow  # noqa: E402
import ui.widgets.observer as obsmod  # noqa: E402
from ui.widgets.observer import ObserverWindow  # noqa: E402

PASS = FAIL = 0


def ok(cond, what: str) -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ok   {what}")
    else:
        FAIL += 1
        print(f"  FAIL {what}")


def main():
    app = QApplication.instance() or QApplication([])
    w = ObserverWindow()

    # 阶段事件：开第一个块，概览记轮次 / 回炉
    w.feed({"type": events.TASK_PHASE, "state": taskmod.RUNNING,
            "round": 1, "rework": 0, "note": "开始执行"})
    ok(len(w._blocks) == 1, "阶段事件开出一个块")
    from PySide6.QtWidgets import QLabel
    ok(isinstance(w._cur.head, QLabel), "块头是 QLabel（能渲染富文本，不裸露 HTML）")
    ok(w._metrics["round"].text() == "1", "概览轮次记为 1")
    ok(w._metrics["rework"].text() == "0", "概览回炉记为 0")

    # 工具步：一成一败
    w.feed({"type": events.TOOL_CALL, "name": "read_file",
            "args": {"path": "a.py"}, "call_id": "c1"})
    w.feed({"type": events.TOOL_RESULT, "call_id": "c1", "ok": True,
            "elapsed": 0.8, "output": "ok"})
    w.feed({"type": events.TOOL_CALL, "name": "run_shell",
            "args": {"cmd": "x"}, "call_id": "c2"})
    w.feed({"type": events.TOOL_RESULT, "call_id": "c2", "ok": False,
            "elapsed": 1.2, "output": "boom"})
    ok(w._step_ok == 1 and w._step_fail == 1, "步数记 1 成 / 1 败")
    ok(w._metrics["steps"].text() == "2（成1败1）", "概览步数口径落位（总（成x败y））")

    # 思考 / 正文 / 产物 / 验收
    w.feed({"type": events.REASONING, "text": "先看目录结构"})
    w.feed({"type": events.DELTA, "text": "已读完三个文件。"})
    w.feed({"type": events.ARTIFACT, "path": "out/a.py", "name": "a.py",
            "size": 128, "kind": "code"})
    w.feed({"type": events.IMAGE, "images": ["deadbeef01234567"]})
    w.feed({"type": events.ACCEPTANCE, "ok": False, "bad": ["#1 未过"],
            "evidence": [{"ok": False, "bad": "缺测试"}]})
    block = w._cur
    ok(block.reason._used, "思考内容落进当前块")
    ok("已读完三个文件" in block.text._md, "正文落进当前块")
    ok(block.has_artifact(), "产物卡标记当前块")
    thumbs = [block.arts.itemAt(i).widget()
              for i in range(block.arts.count())]
    ok(any(isinstance(t, obsmod._ObsThumb) for t in thumbs),
       "回传图缩略图落进当前块")
    ok(block.has_fail(), "验收未过标记当前块为失败")
    ok("缺测试" in block.accept.text(), "验收行铺开证据摘要")

    # Token 总消耗：取 totals.total；差值归到当前块
    w.feed({"type": events.USAGE, "usage": {},
            "totals": {"prompt": 100, "completion": 50, "total": 150}})
    ok("150" in w._metrics["token"].text(), "Token 总消耗记为 150")
    ok(block._tok == 150, "块层 Token 计数记为 150")
    ok(block._step_n == 2, "块层步数记为 2")
    head_text = block.head.text()
    ok("步" in head_text and "tok" in head_text and ":" in head_text,
       "块头时间戳 / 步数 / Token 统计落位")
    ok(f"{block._step_n}步" in head_text, "块头步数随工具步刷新落位")
    ok(head_text.count(block._start_str) == 1, "块头开始时间只出现一次")

    # 任务名回填
    w.set_title("整理季度报销单据")
    ok(w.task_title.text() == "整理季度报销单据", "观察窗任务名落位")

    # 计划步骤渲染
    w.feed({"type": events.TASK_PLAN, "steps": [
        {"text": "摸底", "state": "doing"},
        {"text": "动手", "state": "todo"}]})
    ok(w._plan_box.count() == 2, "计划步骤渲染两行")
    ok(w._plan_count.text() == "2 步", "计划标题右侧步数计数落位")

    # 执行轮 update_plan 记账刀推 PLAN 事件：计划树状态跟随刷新
    w.feed({"type": events.PLAN, "steps": [
        {"text": "摸底", "state": "done"},
        {"text": "动手", "state": "doing"}]})
    ok(w._plan_box.count() == 2, "PLAN 事件刷新计划树仍两行")
    rows = [w._plan_box.itemAt(i).widget()
            for i in range(w._plan_box.count())]
    names = [r.text.objectName() for r in rows]
    ok("planDone" in names and "planDoing" in names,
       "PLAN 事件落位 done / doing 步骤样式")
    states = [r.state_lb.text() for r in rows]
    ok(states == ["已完成", "执行中"], "计划行右侧状态文案落位")
    ok(rows[1].dot.text() == "2", "doing 行圆点内填步骤序号")

    # 终态全 done：再刷一版，计划树两行都落完成样式与 ● 标记，不留 ○
    w.feed({"type": events.PLAN, "steps": [
        {"text": "摸底", "state": "done"},
        {"text": "动手", "state": "done"}]})
    final_rows = [w._plan_box.itemAt(i).widget()
                  for i in range(w._plan_box.count())]
    final_names = [r.text.objectName() for r in final_rows]
    final_text = [r.text.text() for r in final_rows]
    ok(final_names == ["planDone", "planDone"],
       "终态全 done 两步都落完成样式")
    ok(all(r.state_lb.text() == "已完成" for r in final_rows),
       "终态全 done 两行状态文案都是已完成")

    # 恢复旧任务：不走事件，直接从任务账 set_plan 回填计划树
    w.set_plan([
        {"text": "旧账摸底", "state": "done"},
        {"text": "旧账动手", "state": "todo"}])
    ok(w._plan_box.count() == 2, "set_plan 回填两行")
    rb_rows = [w._plan_box.itemAt(i).widget()
               for i in range(w._plan_box.count())]
    rb_names = [r.text.objectName() for r in rb_rows]
    rb_text = [r.text.text() for r in rb_rows]
    ok(rb_names == ["planDone", "planItem"], "set_plan 回填落位 done/todo 样式")
    ok(rb_text == ["旧账摸底", "旧账动手"], "set_plan 回填步骤文字落位")
    ok([r.state_lb.text() for r in rb_rows] == ["已完成", "待执行"],
       "set_plan 回填状态文案落位")

    # 中转 / 终态（等待确认 / 验收 / 通过）不另开碎块，过程仍归当前块
    for st in (taskmod.AWAITING, taskmod.CHECKING, taskmod.DONE):
        w.feed({"type": events.TASK_PHASE, "state": st,
                "round": 1, "rework": 0, "note": "中转"})
    ok(len(w._blocks) == 1, "中转/终态不新增碎块")

    # 回炉后新一轮执行才再开一块
    w.feed({"type": events.TASK_PHASE, "state": taskmod.RUNNING,
            "round": 2, "rework": 1, "note": "回炉修复"})
    ok(len(w._blocks) == 2, "新一轮执行再开一块")

    # 筛选：仅失败 → 只留有失败的块；仅产物 → 只留有产物的块
    # 未 show 的 offscreen 窗口里 isVisible() 恒 False，用 isHidden() 读手动显隐。
    w.filter_box.setCurrentIndex(w.filter_box.findData("fail"))
    ok(w._blocks[1].isHidden() and not w._blocks[0].isHidden(),
       "仅失败：通过块隐藏、失败块留着")
    w.filter_box.setCurrentIndex(w.filter_box.findData("artifact"))
    ok(not w._blocks[0].isHidden() and w._blocks[1].isHidden(),
       "仅产物：无产物的通过块隐藏")
    w.filter_box.setCurrentIndex(w.filter_box.findData("all"))
    ok(not any(b.isHidden() for b in w._blocks), "全部：两块都显示")

    # 清空：清画面不清账，计数归零、块拆掉
    w.clear_view()
    ok(len(w._blocks) == 0 and w._cur is None, "清空后块拆掉")

    # 完整一轮真实相位序列：规划开块、等待确认不开块、执行开块、验收/终态不开
    w2 = ObserverWindow()
    for st in (taskmod.PLANNING, taskmod.AWAITING, taskmod.RUNNING,
               taskmod.CHECKING, taskmod.DONE):
        w2.feed({"type": events.TASK_PHASE, "state": st,
                 "round": 1, "rework": 0, "note": ""})
    ok(len(w2._blocks) == 2, "规划块 + 执行块，等待/验收/终态不拆碎块")

    # TASK_DONE 长 summary（含表格 Markdown）不得塞进状态徽章：
    # 徽章只显状态，不含裸管道符与正文，避免裸源码横向溢出。
    w3 = ObserverWindow()
    w3.feed({"type": events.TASK_PHASE, "state": taskmod.RUNNING,
             "round": 1, "rework": 0, "note": "开始执行"})
    long_summary = ("| 项 | 结论 |\n|---|---|\n"
                    "| 答案 | 技术路线 = 纯 PowerShell 自研面板 |")
    w3.feed({"type": events.TASK_DONE, "state": taskmod.DONE,
             "summary": long_summary, "artifacts": []})
    badge = w3.state_badge.text()
    ok("| 项" not in badge and "---|" not in badge
       and "技术路线" not in badge,
       "TASK_DONE 长 summary 不进状态徽章（无裸表格源码）")
    done_block = w3._cur
    ok(done_block is not None and "验收通过" in done_block.head.text()
       and "执行中" not in done_block.head.text(),
       "终态块头状态翻成验收通过，不再停在执行中")
    w3.close()
    w2.close()
    ok(w._step_ok == 0 and w._step_fail == 0 and w._token_total == 0,
       "清空后步数 / Token 计数归零")

    # 换会话复位：上一条的流水 / 计划 / 概览 / 徽章标题一并清掉，不串场
    w.feed({"type": events.TASK_PHASE, "state": taskmod.RUNNING,
            "round": 3, "rework": 2, "note": "旧任务在跑"})
    w.feed({"type": events.TOOL_CALL, "name": "read_file",
            "args": {"path": "x.py"}, "call_id": "r1"})
    w.feed({"type": events.TOOL_RESULT, "call_id": "r1", "ok": True,
            "elapsed": 0.5, "output": "ok"})
    w.set_title("旧任务标题")
    w.set_plan([{"text": "旧步骤", "state": "doing"}])
    w.reset_session()
    ok(len(w._blocks) == 0, "换会话复位后流水块清空")
    ok(w._step_ok == 0 and w._step_fail == 0 and w._token_total == 0,
       "换会话复位后步数 / Token 计数归零")
    ok(w._plan_box.count() == 0, "换会话复位后计划树清空")
    ok(w.state_badge.text() == "" and w.task_title.text() == "",
       "换会话复位后徽章 / 标题清空")
    ok(w._metrics["round"].text() == "—" and w._metrics["rework"].text() == "—",
       "换会话复位后概览轮次 / 回炉归位")

    # 转发口径：只喂自治会话，普通聊天会话不喂
    class _Holder:
        def __init__(self, mode):
            self.observer = ObserverWindow()
            self.agent = SimpleNamespace(session=SimpleNamespace(mode=mode))

    ha = _Holder("autonomous")
    MainWindow._feed_observer(ha, {"type": events.TASK_PHASE, "state": taskmod.RUNNING,
                                   "round": 1, "rework": 0, "note": "x"})
    ok(len(ha.observer._blocks) == 1, "自治会话事件喂进观察窗")

    hc = _Holder("chat")
    MainWindow._feed_observer(hc, {"type": events.TASK_PHASE, "state": taskmod.RUNNING,
                                   "round": 1, "rework": 0, "note": "x"})
    ok(len(hc.observer._blocks) == 0, "普通聊天会话不喂观察窗")

    w.close()
    print(f"\n观察窗测试 {PASS + FAIL}/{PASS + FAIL}，"
          f"通过 {PASS}，失败 {FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
