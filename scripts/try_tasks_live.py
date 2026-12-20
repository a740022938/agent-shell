"""真机验证：排一条一次性流程任务，整个后台链是不是真跑起来了。

走的是正统路径——不开新线程、不在界面里干等：
  往任务表排一条 1 秒后的一次性任务 → Scheduler 线程到点跑流程
  → 结果经 job_done 信号插一条提示进对话

第七十五刀把面板上的「跑一次」按钮砍了（用户从没点过，要跑直接说话），
所以这里不再假装点按钮，改为直接排一条——验的是**后台链**，不是那个按钮。

会真的开记事本、打字、按 Ctrl+A/C、读剪贴板，跑完把记事本关掉。

跑法：venv\\Scripts\\python.exe scripts\\try_tasks_live.py
"""
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel  # noqa: E402

from core import desktop, jobs  # noqa: E402
from ui import theme  # noqa: E402
from ui.main_window import MainWindow  # noqa: E402

WORD = "面板验证"
FLOW = "记事本写一句"

bak = jobs.FILE.read_bytes() if jobs.FILE.exists() else None
jobs.save_all([])

app = QApplication([])
app.setStyle("Fusion")
theme.force("dark")
app.setStyleSheet(theme.qss())
w = MainWindow()
w.resize(1200, 800)
w.show()

from core.session import Session  # noqa: E402

w.agent.session = Session()
w.chat.render_history([])

state = {}


def kick():
    # 直接排一条一次性任务：面板上那条「跑一次」第七十五刀已经砍掉
    jobs.add("flow", flow=FLOW, vars={"内容": WORD}, temp=True,
             when={"type": "once", "ts": time.time() + 1},
             title=f"手动跑「{FLOW}」")
    w.task_list.reload()
    w._poll_tasks()
    rows = [j for j in jobs.load() if j.get("temp")]
    print(f"已排进任务表（temp 任务 {len(rows)} 条），等它自己跑…", flush=True)


def check():
    state["notice"] = [lb.text() for lb in w.chat.findChildren(QLabel)
                       if lb.objectName() in ("notice", "noticeOk")]
    state["clip"] = desktop.clipboard_get()
    state["left"] = jobs.load()
    # 收尾：把记事本关掉，别留在桌面上
    d = desktop.find_window("记事本")
    if d:
        desktop.focus(d["hwnd"])
        time.sleep(0.2)
        desktop.press("alt+F4")
    app.quit()


def report() -> int:
    pass_n = 0
    total = 5

    def ok(cond, what):
        nonlocal pass_n
        print(("  ✓ " if cond else "  ✗ ") + what, flush=True)
        if cond:
            pass_n += 1

    notes = state.get("notice") or []
    line = " ".join(notes)
    ok(any("手动跑" in n for n in notes), f"对话里出现后台通知（{len(notes)} 条）")
    ok("跑完了" in line and "7 步全成" in line, "通知里写的是「7 步全成」")
    ok(state.get("clip") == WORD, f"剪贴板里正是那句话（{state.get('clip')!r}）")
    left = state.get("left") or []
    ok(not left, f"一次性的跑完就自己撤了（还剩 {len(left)} 条）")
    ok(bool(notes) and max(len(n.splitlines()) for n in notes) <= 6,
       "通知只给摘要，没把 7 步全文倒进对话")

    print(f"\n真机验证 {pass_n}/{total}")

    # 顺手拍一张：面板上能看到「上次成」
    try:
        w.progress_panel.set_expanded(True)
        w._poll_tasks()
        QTimer.singleShot(200, lambda: None)
        out = ROOT / "shot-tasks-live.png"
        w.grab().save(str(out))
        print("saved", out)
    except Exception as e:                             # noqa: BLE001
        print("截图失败", e)

    return 0 if pass_n == total else 1


QTimer.singleShot(900, kick)
QTimer.singleShot(22000, check)
app.exec()

code = report()

if bak is None:
    jobs.FILE.unlink(missing_ok=True)
else:
    jobs.FILE.write_bytes(bak)
sys.exit(code)
