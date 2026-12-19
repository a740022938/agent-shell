"""拍「任务」面板：需要有任务、有流程，还得有一行显示上次跑成了。

造两条像样的任务 + 一条上一次成功的记录，拍完把 jobs.json 原样还回去。
"""
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from core import jobs  # noqa: E402
from ui import theme  # noqa: E402
from ui.main_window import MainWindow  # noqa: E402

bak = jobs.FILE.read_bytes() if jobs.FILE.exists() else None
now = time.time()
jobs.save_all([
    {"id": "j1", "kind": "flow", "enabled": True, "flow": "记事本写一句",
     "when": {"type": "daily", "at": "09:00"}, "title": "每天九点记一句",
     "created": now - 86400, "next_ts": now + 3600,
     "last": {"ts": now - 3600, "ok": True,
              "text": "跑完了，7 步全成，共用 3.2s。"}},
    {"id": "j2", "kind": "watch", "enabled": True, "window": "Visual Studio",
     "mode": "settle", "settle": 3, "interval": 10, "title": "等编译结束",
     "created": now - 600, "next_ts": now + 10},
    {"id": "j3", "kind": "watch", "enabled": False, "window": "下载",
     "mode": "change", "interval": 5, "title": "等下载完成",
     "created": now - 7200, "next_ts": 0,
     "last": {"ts": now - 1800, "ok": True,
              "text": "「下载」画面变了（0.4% 的像素不一样了）。"}},
])

app = QApplication([])
app.setStyle("Fusion")
theme.force("dark")
app.setStyleSheet(theme.qss())
w = MainWindow()
w.resize(1400, 900)
w.show()

# 空白会话，别把以前的聊天带进截图
from core.session import Session  # noqa: E402

w.agent.session = Session()
w.chat.render_history([])
w.agent.session.usage = {"prompt": 0, "completion": 0, "total": 0}
w._ctx = {}

# 任务面板展开，其他几个按默认来
w.task_panel.set_expanded(True)
w._poll_tasks()
w._update_info()


def shoot():
    out = ROOT / "shot-tasks.png"
    w.grab().save(str(out))
    print("saved", out)

    # 再来一张面板特写：只留任务面板那块，看清楚每行的字
    g = w.task_panel.grab()
    out2 = ROOT / "shot-tasks-close.png"
    g.save(str(out2))
    print("saved", out2, g.width(), "x", g.height())
    app.quit()


QTimer.singleShot(900, shoot)
app.exec()

if bak is None:
    jobs.FILE.unlink(missing_ok=True)
else:
    jobs.FILE.write_bytes(bak)
