"""任务面板（右侧「任务」）的回归测试：无头跑、不弹窗、不碰真实任务表。

测的是面板自己的账：空表提示、开关、删任务、跑一次、流程列表与删流程。
真跑流程（动鼠标键盘）在 try_jobs_live.py 里，这里不碰桌面。

两条硬规矩（上一版踩过）：
  1. 按钮一律按「哪一行 + 干什么」取，**绝不按控件先后顺序**——
     流程是按文件名排的，中文排序不按部首，靠位置会点错行。
  2. 跑之前把 jobs.json 和整个 flows 目录备份下来，跑完原样写回。

跑法：venv\\Scripts\\python.exe tests\\test_tasks_panel.py
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path
import tempfile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core import flows, jobs                                # noqa: E402
from core import attach                                 # noqa: E402

# 截图 / 存图的测试要改道：不改的话每跑一次就往 data\attachments 落几张哈希命名的孤儿。
attach.DIR = tempfile.mkdtemp(prefix="attach-test-")   # 别往用户附件库里存图

TMP_FLOW = "测试用临时流程"
STEPS = [{"do": "note", "text": "面板测试用"}]


def run() -> int:
    from PySide6.QtWidgets import QApplication, QCheckBox, QLabel, QPushButton

    from ui.panels.jobs import JobsPanel
    from ui.dialogs.job_log import JobLogDialog

    app = QApplication.instance() or QApplication([])      # noqa: F841

    passed = failed = 0

    def ok(cond, what):
        nonlocal passed, failed
        if cond:
            passed += 1
            print(f"  ✓ {what}")
        else:
            failed += 1
            print(f"  ✗ {what}")

    def btn(panel, act, row_id):
        """按「哪行、干什么」取按钮，不按顺序。"""
        for b in panel.findChildren(QPushButton):
            if b.property("act") == act and b.property("row_id") == row_id:
                return b
        return None

    def texts(panel) -> str:
        return " ".join(lb.text() for lb in panel.findChildren(QLabel))

    def flow_head(panel):
        for b in panel.findChildren(QPushButton):
            if b.objectName() == "flowHead":
                return b
        return None

    # ---------- 备份现场 ----------
    had_file = jobs.FILE.exists()
    backup = jobs.FILE.read_text("utf-8") if had_file else None
    flow_backup = {}
    if flows.DIR.is_dir():
        flow_backup = {p.name: p.read_text("utf-8") for p in flows.DIR.glob("*.json")}
    jobs.save_all([])
    flows.save(TMP_FLOW, STEPS, note="面板测试")

    try:
        panel = JobsPanel()

        # ① 空表：该给提示，不该是空白；话得是人话
        ok("还没有定时任务" in texts(panel), "空表时提示「还没有定时任务」")
        ok(panel.summary.text() == "", "空表不再叠一句状态行（两处说同一件事）")
        ok(btn(panel, "run", TMP_FLOW) is None, "流程行不再有「跑一次」（第七十五刀砍的）")
        ok(btn(panel, "del", TMP_FLOW) is not None, "流程行还有「删」")
        head = flow_head(panel)
        # 条数按现场算，别写死：以前这里写「流程 9 条」，靠的是 data/flows 里恰好
        # 躺着 8 条开发期示例——那 8 条被归档之后，这条断言就替别人的数据背了锅。
        want = f"流程 {len(flows.list_flows())} 条"
        ok(head is not None and head.text().startswith(want),
           f"流程折成一行总账：{head.text() if head else None}（要 {want}）")
        ok(head is not None and "AI 自己会用" in head.text(), "总账上说清谁在用")
        ok(not any(r.isVisibleTo(panel) for r in panel._flow_rows), "明细默认收着")
        ok("步" not in texts(panel) or "跑一次" not in texts(panel),
           f"不再摆「N 步」这种内部账：{texts(panel)[:80]}")
        head.click()
        ok(all(r.isVisibleTo(panel) for r in panel._flow_rows), "点总账才露明细")
        ok("▾" in head.text(), "箭头跟着翻")
        head.click()
        ok(not any(r.isVisibleTo(panel) for r in panel._flow_rows), "再点收回去")

        # ② 建一条定时任务 → 面板立刻认得
        jobs.add("flow", flow=TMP_FLOW, when={"type": "daily", "at": "09:00"},
                 title="每天九点跑测试流程")
        panel.reload()
        cbs = panel.findChildren(QCheckBox)
        ok(len(cbs) == 1, f"多出一行任务（{len(cbs)} 行）")
        ok(bool(cbs) and cbs[0].isChecked(), "新任务是勾上的")
        ok("1 个任务开着" in panel.summary.text(), f"摘要说清了：{panel.summary.text()}")
        ok("下次" in texts(panel) and "09:00" in texts(panel),
           "行里写清了下次几点（下次 09:00）")

        # ③ 取消勾选 = 停用
        cbs[0].setChecked(False)
        got = jobs.load()
        ok(bool(got) and got[0]["enabled"] is False, "取消勾选后文件里是停用")
        ok("都停着" in panel.summary.text(), f"都停了就说都停了：{panel.summary.text()}")
        ok("已停" in texts(panel), "停用行显示「已停」")

        # ③b 后台命令（run）：面板得说「这一趟怎么样了」，不能一律「已停」
        jr = jobs.add("run", cmd="echo hi", timeout=60, title="并跑甲")
        jobs.patch(jr["id"], state="running")
        panel.reload()
        ok("在跑" in texts(panel), "跑着的行说「在跑」")
        jobs.patch(jr["id"], state="failed", code=1, seconds=1.2,
                   started=time.time() - 2, ended=time.time() - 1)
        panel.reload()
        ok("败 " in texts(panel), f"失败的行说「败 时:分」，不是「已停」：{texts(panel)[:120]}")
        jobs.patch(jr["id"], state="done", code=0, seconds=1.0)
        panel.reload()
        ok("成 " in texts(panel), "跑成的行说「成 时:分」")
        jobs.remove(jr["id"])
        panel.reload()

        # ④ 删要两下：第一下只是问一句，第二下才真删（误点太容易）
        jobs.save_all([])                       # 从干净的账本开始，账才对得上
        jobs.add("flow", flow=TMP_FLOW, when={"type": "daily", "at": "09:00"},
                 title="准备被删的那条")
        panel.reload()
        before = len(jobs.load())
        jid0 = jobs.load()[0]["id"]
        dbtn = btn(panel, "del", jid0)
        ok(dbtn is not None and before == 1, "任务行有「删」")
        dbtn.click()
        ok(len(jobs.load()) == before, "第一下不删")
        ok(dbtn.text() == "确定删?", f"第一下变成问句：{dbtn.text()}")
        dbtn.click()
        ok(len(jobs.load()) == before - 1, f"第二下才删（{before} → {len(jobs.load())}）")

        # ⑤ 三秒不管自己复原——真等三秒太慢，直接做那个复原回调做的事
        jobs.save_all([])                       # 只留下面这一条，账才对得上
        jobs.add("flow", flow=TMP_FLOW, when={"type": "daily", "at": "09:00"},
                 title="等着被问一句")
        panel.reload()
        dbtn = btn(panel, "del", jobs.load()[0]["id"])
        dbtn.click()
        ok(dbtn.text() == "确定删?", "又问了一句")
        # 三秒后那个回调做的事，这里直接做一遍
        dbtn.setProperty("armed", False)
        dbtn.setText(dbtn.property("plain"))
        ok(dbtn.text() == "删" and len(jobs.load()) == 1, "复原之后什么都没删")

        # ⑥ 删流程：点两下才真删，且只删它自己
        fbtn = btn(panel, "del", TMP_FLOW)
        fbtn.click()
        ok(bool(flows.load(TMP_FLOW)), "第一下不删流程，先问一句")
        ok(fbtn.text() == "确定删?", f"流程的删也得问：{fbtn.text()}")
        fbtn.click()
        ok(not flows.load(TMP_FLOW), "第二下流程文件才没了")
        ok(all(f["name"] != TMP_FLOW for f in flows.list_flows()), "列表里也没有了")

        # ⑦ 「看」：任务行点开一个日志窗，全程不经过模型
        jobs.add("flow", flow=TMP_FLOW, when={"type": "daily", "at": "09:00"},
                 title="看它跑到哪了")
        panel.reload()
        flow_job = next(j for j in jobs.load() if j.get("title") == "看它跑到哪了")
        look = btn(panel, "tail", flow_job["id"])
        ok(look is not None, "任务行有「看」")
        look.click()
        dlg = panel._tails.get(flow_job["id"])
        ok(dlg is not None and dlg.isVisible(), "点了就弹出窗口")
        ok(jobs.describe(flow_job).split("（")[0] in dlg.head.text()
           or "看它跑到哪了" in dlg.head.text(), f"窗口头写着是哪条：{dlg.head.text()}")
        ok("一次都没跑过" in dlg.body.toPlainText(),
           f"没跑过的说清楚：{dlg.body.toPlainText()[:40]}")
        ok(not dlg._timer.isActive(), "没在跑就不用定时刷")
        again = panel._tails.get(flow_job["id"])
        panel.open_tail(flow_job["id"])
        ok(panel._tails.get(flow_job["id"]) is again, "同一条再点不会开出第二个窗口")
        dlg.close()

        # ⑧ run 类：窗口正文与模型的 job_tail 是同一份话
        jr = jobs.add("run", cmd='"cmd.exe" /c echo 第一行', timeout=60, title="测试后台命令")
        jid_run = jr["id"]
        logp = jobs.LOG_DIR / f"{jid_run}.log"
        jobs.LOG_DIR.mkdir(parents=True, exist_ok=True)
        logp.write_text("$ echo 第一行\n第一行\n", "utf-8")
        jobs.patch(jid_run, state="done", code=0, seconds=0.4,
                   log=str(logp), started=time.time() - 1, ended=time.time())
        panel.reload()
        btn(panel, "tail", jid_run).click()
        d2 = panel._tails.get(jid_run)
        ok(d2 is not None, "run 类也能点开")
        from core.tools.builtin import jobs as jtools
        want = jtools.job_tail(jid_run, 60)
        want_body = "\n".join(want.splitlines()[1:])       # 第一行是头，窗口顶栏已说
        ok(d2.body.toPlainText() == want_body, "窗口里的话和模型看到的一致（只去掉重复的头一行）")
        ok(not d2.body.toPlainText().startswith("[j"), "不把「[j1 跑完了]」再说一遍")
        ok("正常结束" in d2.body.toPlainText(), "退出码翻译成「正常结束」而不是「装好了」")
        ok("第一行" in d2.body.toPlainText(), "日志尾巴真读到了")
        ok(d2.btn_ask.isHidden(), "跑成功的时候不露「让它查这个错」")
        d2.close()

        # ⑧b 失败时：多一个按钮，点了就把整理好的话交给模型（由人点，不自动发）
        asked = []
        panel.ask_model.connect(lambda t: asked.append(t))
        jobs.patch(jid_run, state="failed", code=1)
        logp.write_text(
            "$ python 坏脚本.py\n" + "\n".join([f"正常第 {i} 行" for i in range(1, 6)]) +
            "\nTraceback (most recent call last):\n"
            '  File "坏脚本.py", line 3, in <module>\n'
            "ModuleNotFoundError: No module named 'foo'\n", "utf-8")
        d4 = JobLogDialog(jid_run, panel, on_ask=panel.ask_model.emit)
        ok(not d4.btn_ask.isHidden(), "失败的时候露出「让它查这个错」")
        d4.btn_ask.click()
        ok(len(asked) == 1, f"点一下就把话交给模型（{len(asked)} 次）")
        said = asked[0] if asked else ""
        ok(f"后台任务 {jid_run}" in said, "带上任务 id 和名字：" + said.splitlines()[:1].__str__())
        ok("退出码 1" in said, "带上退出码")
        ok("ModuleNotFoundError" in said, "带上第一处错行")
        ok("日志最后" in said, "附带日志尾巴")
        ok("怎么修" in said, "说清了要它干嘛")
        ok("已经发过去了" in d4.btn_ask.text(), "发完按钮改成「已经发过去了」")
        ok(not d4.btn_ask.isEnabled(), "发完就锁住，不会重复发第二遍")
        d4.btn_ask.click()
        ok(len(asked) == 1, f"再点也不会再发一次（{len(asked)} 次）")

        # 没有 on_ask 的场合（比如别的调用方）不该露按钮，也不该崩
        d5 = JobLogDialog(jid_run, panel)
        ok(d5.btn_ask.isHidden(), "没给回调就不露按钮")
        d5.close()

        # ⑨ 任务被删了：窗口该说明白，而不是空白
        jobs.remove(jid_run)
        panel.reload()
        d3 = None
        d3 = JobLogDialog(jid_run, panel)
        ok("不在了" in d3.head.text(), f"删掉的说明白：{d3.head.text()}")
        d3.close()

    finally:
        # ---------- 还原现场：清空再照备份写回 ----------
        if flows.DIR.is_dir():
            for p in flows.DIR.glob("*.json"):
                try:
                    p.unlink()
                except OSError:
                    pass
            for name, body in flow_backup.items():
                (flows.DIR / name).write_text(body, "utf-8")
        if backup is None:
            jobs.save_all([])
        else:
            jobs.FILE.write_text(backup, "utf-8")

    # 还完账再确认一遍：原来的流程一个不少
    now = sorted(f["name"] for f in flows.list_flows())
    ok(len(now) == len(flow_backup),
       f"流程恢复到 {len(now)} 份（备份 {len(flow_backup)} 份）：{now}")

    print(f"\n{passed} 通过 / {failed} 失败")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(run())
