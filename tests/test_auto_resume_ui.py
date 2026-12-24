"""4.1 自治任务恢复入口的无头核对：开机扫描只提示不续跑；恢复交人确认。

不弹真模态框：QMessageBox.question 打桩成「取消」，验证不会自行起线程。
跑法：venv\\Scripts\\python.exe tests\\test_auto_resume_ui.py
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core import config, tools  # noqa: E402
from core.autonomous import task as taskmod  # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

cfg = config.load()
tools.configure(cfg)
tools.load_all()

from ui.main_window import MainWindow  # noqa: E402
from ui.panels.autonomous import AutonomousPanel  # noqa: E402

PASS = FAIL = 0


def ok(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ok   {name}")
    else:
        FAIL += 1
        print(f"  FAIL {name}  {detail}")


def main():
    app = QApplication.instance() or QApplication([])

    tmp = Path(tempfile.mkdtemp(prefix="auto-resume-ui-"))
    saved_dir = taskmod._OVERRIDE_DIR
    taskmod._OVERRIDE_DIR = tmp

    w = MainWindow()
    try:
        # 空账：开机扫描不该提示有未完成任务
        w._pickup_autonomous()
        ok("空账不提示", "未完成" not in w.status.text(), w.status.text())

        # 造一条 RUNNING 账 + 一条终态账：扫描只认未完成
        ta = taskmod.new("中途关掉的活", "sess-missing")
        ta["state"] = taskmod.RUNNING
        ta["artifacts"] = [{"path": "ghost.py", "name": "ghost.py"}]
        taskmod.save(ta)
        td = taskmod.new("做完的活", "sess-done")
        td["state"] = taskmod.DONE
        taskmod.save(td)

        w._pickup_autonomous()
        ok("扫到未完成任务并提示", "未完成自治任务" in w.status.text(),
           w.status.text())

        # 恢复：弹窗打桩成「否」，只装账 + 核对，不起后台线程
        with mock.patch("ui.window.runner.QMessageBox.question",
                        return_value=QMessageBox.No):
            w._resume_autonomous(ta["id"])
        ok("取消恢复后不起自治线程",
           w.auto_worker is None or not w.auto_worker.isRunning())
        ok("任务账已落位面板", w.ctl.runtime_task() is not None
           and w.ctl.runtime_task()["id"] == ta["id"])
        ok("状态栏记挂起", "挂起" in w.status.text(), w.status.text())
        ok("现场核对出缺失产物",
           w.ctl.runtime.resume_check is not None
           and len(w.ctl.runtime.resume_check["missing"]) == 1,
           w.ctl.runtime.resume_check)

        # 终态账走恢复入口：controller 层二次装账拒绝，兜底友好回落，不起线程、不挂半成品 Runtime
        with mock.patch("ui.window.runner.QMessageBox.question",
                        return_value=QMessageBox.No):
            w._resume_autonomous(td["id"])
        ok("终态恢复失败不起自治线程",
           w.auto_worker is None or not w.auto_worker.isRunning())
        ok("终态恢复失败不挂半成品 Runtime", w.ctl.runtime_task() is None
           or w.ctl.runtime_task()["id"] != td["id"])
        ok("状态栏记恢复失败", "恢复失败" in w.status.text(), w.status.text())

        # 「恢复 / 删除」三选：Yes=恢复、No=删除、Cancel=取消
        with mock.patch("ui.window.runner.QMessageBox.question",
                        return_value=QMessageBox.No):
            ok("选 No 判为删除", w._confirm_resume_or_delete(ta["id"]) == "delete")
        with mock.patch("ui.window.runner.QMessageBox.question",
                        return_value=QMessageBox.Yes):
            ok("选 Yes 判为恢复", w._confirm_resume_or_delete(ta["id"]) == "resume")
        with mock.patch("ui.window.runner.QMessageBox.question",
                        return_value=QMessageBox.Cancel):
            ok("选 Cancel 判为取消", w._confirm_resume_or_delete(ta["id"]) == "cancel")

        # 面板「停止并删除」：信号触发后账文件消失、门面 runtime 清空
        with mock.patch("ui.window.runner.QMessageBox.question",
                        return_value=QMessageBox.No):
            w._resume_autonomous(ta["id"])
        w._render_plan([{"text": "第一步：核对目录", "state": "doing"}],
                        "1/1", "规划步骤")
        w._on_panel_delete_auto()
        ok("面板删除后账文件消失", not (tmp / f"{ta['id']}.json").exists())
        ok("面板删除后门面 runtime 清空", w.ctl.runtime_task() is None)
        ok("删除后面板按钮禁用", not w.auto_panel._del_btn.isEnabled())
        ok("删除后计划步骤清空", w.plan.progress_text() == ""
           and len(w.plan._rows) == 0)
        ok("删除后进度徽标清空", w.progress_panel.badge.text() == "")

        # 终态交付摘要：面板只在终态显示 report 一行短摘，非终态清空。
        panel = AutonomousPanel()
        done_task = taskmod.new("做完的活", "panel-done")
        done_task["state"] = taskmod.DONE
        done_task["artifacts"] = [{"path": "src/a.py", "name": "a.py"}]
        done_task["result"]["report"] = "交付产物 1 项：\n- src/a.py\n验收判据全部通过（1 项）。"
        panel.update_task(done_task)
        ok("终态面板显示交付摘要", "交付产物 1 项" in panel._report.text(),
           panel._report.text())

        run_task = taskmod.new("还在跑", "panel-run")
        run_task["state"] = taskmod.RUNNING
        run_task["result"]["report"] = "不该出现的摘要"
        panel.update_task(run_task)
        ok("非终态面板清空摘要", panel._report.text() == "", panel._report.text())

        # 坏账条目：issues/arts/bad 混入非 dict / 非 str，面板遍历不穿层、不崩。
        dirty_task = taskmod.new("坏账面板", "panel-dirty")
        dirty_task["state"] = taskmod.DONE
        dirty_task["acceptance_issues"] = ["字符串问题", None, 7, {"msg": "合法问题"}]
        dirty_task["artifacts"] = [123, "裸路径", {"path": "src/b.py"}]
        dirty_task["result"]["bad"] = [42, {"x": 1}, "字符串未过项"]
        dirty_task["result"]["report"] = "摘要"
        raised = False
        try:
            panel.update_task(dirty_task)
        except Exception as e:  # noqa: BLE001
            raised = True
            panel_err = repr(e)
        ok("面板坏账条目不崩", not raised, locals().get("panel_err", ""))
        ok("面板跳过非 dict issues", "合法问题" in panel._arts.text(), panel._arts.text())
        ok("面板 bad 非 str 字符串化", "42" in panel._bad.text(), panel._bad.text())
        panel.close()
    finally:
        taskmod._OVERRIDE_DIR = saved_dir
        w.close()

    print(f"\n自治恢复入口测试 {PASS + FAIL}/{PASS + FAIL}，"
          f"通过 {PASS}，失败 {FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
