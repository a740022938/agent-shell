"""拍一张「后台任务有结果」的界面：对话里有两条提示，运行信息里能看到任务数。"""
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
    {"id": "j1", "kind": "watch", "enabled": True, "window": "Visual Studio",
     "mode": "settle", "settle": 3, "interval": 10, "title": "等编译结束",
     "created": now - 600, "next_ts": now + 3600},
    {"id": "j2", "kind": "flow", "enabled": False, "flow": "整理下载夹",
     "when": {"type": "daily", "at": "09:00"}, "title": "每天整理下载夹",
     "created": now - 86400, "next_ts": 0,
     "last": {"ts": now - 3600, "ok": True,
              "text": "跑完了，6 步全成，共用 12.4s。"}},
])

app = QApplication([])
app.setStyle("Fusion")
theme.force("dark")
app.setStyleSheet(theme.qss())
w = MainWindow()
w.resize(1240, 780)
w.show()

# 用空白会话拍，别把用户以前的聊天和大图带进截图
from core.session import Session  # noqa: E402

w.agent.session = Session()
w.chat.render_history([])
w.agent.session.usage = {"prompt": 0, "completion": 0, "total": 0}
w._ctx = {}

w.chat.append_notice(
    "⏰ 每天整理下载夹\n"
    "1. ✓ 扫 D:\\下载 共 42 个文件\n"
    "2. ✓ 按后缀归到 图片/文档/安装包\n"
    "跑完了，6 步全成，共用 12.4s。")
w.chat.append_notice(
    "👀 等编译结束\n「Visual Studio」已经连续 4 次没变化，应该跑完了。")
w._update_info()


def shoot():
    out = ROOT / "shot-jobs.png"
    w.grab().save(str(out))
    print("saved", out)
    app.quit()


QTimer.singleShot(700, shoot)
app.exec()

if bak is None:
    jobs.FILE.unlink(missing_ok=True)
else:
    jobs.FILE.write_bytes(bak)
