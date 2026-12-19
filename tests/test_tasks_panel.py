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

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core import flows, jobs                                # noqa: E402

TMP_FLOW = "测试用临时流程"
STEPS = [{"do": "note", "text": "面板测试用"}]


def run() -> int:
    from PySide6.QtWidgets import QApplication, QCheckBox, QLabel, QPushButton

    from ui.panels.jobs import JobsPanel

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

        # ① 空表：该给提示，不该是空白
        ok("还没有任务" in texts(panel), "空表时提示「还没有任务」")
        ok("0 个开着" in panel.summary.text(), f"摘要是 0 开：{panel.summary.text()}")
        ok(btn(panel, "run", TMP_FLOW) is not None, "流程行有「跑一次」")
        ok(btn(panel, "del", TMP_FLOW) is not None, "流程行有「删」")

        # ② 建一条定时任务 → 面板立刻认得
        jobs.add("flow", flow=TMP_FLOW, when={"type": "daily", "at": "09:00"},
                 title="每天九点跑测试流程")
        panel.reload()
        cbs = panel.findChildren(QCheckBox)
        ok(len(cbs) == 1, f"多出一行任务（{len(cbs)} 行）")
        ok(bool(cbs) and cbs[0].isChecked(), "新任务是勾上的")
        ok("1 个开着" in panel.summary.text(), f"摘要变 1 开：{panel.summary.text()}")
        ok("下次" in texts(panel) and "09:00" in texts(panel),
           "行里写清了下次几点（下次 09:00）")

        # ③ 取消勾选 = 停用
        cbs[0].setChecked(False)
        got = jobs.load()
        ok(bool(got) and got[0]["enabled"] is False, "取消勾选后文件里是停用")
        ok("0 个开着" in panel.summary.text(), f"摘要变 0 开：{panel.summary.text()}")
        ok("已停" in texts(panel), "停用行显示「已停」")

        # ④ 跑一次：不在界面线程里干等，只排一条 1 秒后的一次性任务
        before = len(jobs.load())
        btn(panel, "run", TMP_FLOW).click()
        after = jobs.load()
        once = [j for j in after if (j.get("when") or {}).get("type") == "once"]
        ok(len(after) == before + 1, f"多排了一条任务（{before} → {len(after)}）")
        ok(bool(once) and once[0]["flow"] == TMP_FLOW, "排的正是那份流程")
        ok(bool(once) and once[0]["next_ts"] - time.time() < 5, "一秒左右就该跑")

        # ⑤ 删任务：精确删掉刚排的那条
        ok(bool(once), "有可删的那条")
        jid = once[0]["id"]
        btn(panel, "del", jid).click()
        left = jobs.load()
        ok(all(j.get("id") != jid for j in left), f"按 id 删掉了 {jid}")
        ok(len(left) == len(after) - 1, f"任务少一个（{len(after)} → {len(left)}）")
        ok(btn(panel, "del", jid) is None, "删完那行就没了")

        # ⑥ 删流程：只删它自己，别人不动
        btn(panel, "del", TMP_FLOW).click()
        ok(not flows.load(TMP_FLOW), "流程文件没了")
        ok(all(f["name"] != TMP_FLOW for f in flows.list_flows()), "列表里也没有了")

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
