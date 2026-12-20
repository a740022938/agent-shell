"""渲染一张界面快照到 shot.png（或 shot-dark.png / shot-light.png）。

    venv\\Scripts\\python.exe scripts\\shot_ui.py            # 跟系统配色
    venv\\Scripts\\python.exe scripts\\shot_ui.py --dark     # 强制深色
    venv\\Scripts\\python.exe scripts\\shot_ui.py --light    # 强制浅色

想拍成"有活儿在跑"的样子，就造一轮完整的回答：思考块 + 内联时间线 + 正文 +
计量行，右边「进度」摆三步计划、「工具流水」摆三张卡。
**只改内存，不写盘**——会话、任务、流程都还是你自己的。

注意：右栏的高度是**按内容收的**（见 Panel.set_fit / _fit_plan_view），
所以这张图同时也在验「空的地方不占地方」：流水只有三张卡时不该长到半屏。
"""
import os
import sys
import time
from pathlib import Path

if "--offscreen" in sys.argv:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from ui import theme  # noqa: E402
from ui.main_window import MainWindow  # noqa: E402

app = QApplication([])
app.setStyle("Fusion")
w = MainWindow()
w.resize(1280, 900)

forced = "dark" if "--dark" in sys.argv else ("light" if "--light" in sys.argv else None)
if forced:
    theme.force(forced)
    app.setStyleSheet(theme.qss())
    w.chat.restyle()
    w.flow.restyle()
    w._update_info()

# ---------- 对话：一轮完整的活 ----------
w.chat.append_user("看看 D:\\agent-work 里有什么，把大于 1MB 的文件挑出来")
w.chat.append_reasoning(
    "先 list_dir 列一层，按大小筛出超过 1 MB 的。\n"
    "如果都在根目录，就不用递归了——这个目录不长草。")

STEPS = [
    ("list_dir", {"path": "."}, 0.02, True),
    ("find_big", {"min_mb": 1}, 0.31, True),
    ("read_file", {"path": "日志.txt", "limit": 3}, 0.06, True),
]
for i, (name, args, _secs, _ok) in enumerate(STEPS):
    w.chat.append_step(name, args, f"c{i}")
for i, (_n, _a, secs, ok) in enumerate(STEPS):
    w.chat.finish_step(f"c{i}", ok, secs)

# 折叠头写的是「这一轮从第一次调工具到现在」的真实墙钟时间。脚本里这几步是
# 瞬间跑完的，不摆一下就会写成「用过 3 个工具 · 0.0s」，看着像没测到。
if w.chat._bot is not None:
    w.chat._bot.timeline._t0 = time.monotonic() - 3.3

w.chat.append_delta(
    "目录里 12 个条目，超过 1MB 的有三个：\n\n"
    "| 文件 | 大小 | 说明 |\n"
    "|---|---|---|\n"
    "| `模型.bin` | 3.2 GB | 权重 |\n"
    "| `日志.txt` | 2.1 MB | 文本 |\n"
    "| `备份.zip` | 1.4 GB | 归档 |\n\n"
    "删之前得先定个策略：")
w.chat.append_question(
    "q-demo", "这三个大文件怎么处理？",
    [
        {"label": "A. 先打包再删", "description": "压到 归档.zip（约 3.9 GB）后删原件，可逆"},
        {"label": "B. 只删日志", "description": "保留模型和备份，只清掉 2.1 MB 的日志"},
        {"label": "C. 都先别动", "description": "只列清单，等你自己决定"},
    ],
    False,
    "推荐 A：省得最多，而且出问题能捞回来")
w.chat.append_metrics({"ttft": 1.8, "tps": 27.4, "completion": 312,
                       "elapsed": 13.2, "estimated": False})
w.chat.close_message()

# ---------- 右栏：进度 + 流水 ----------
w.plan.set_steps([
    {"text": "列出三个大文件并核对大小", "state": "done"},
    {"text": "按 A 方案打包成 归档.zip", "state": "doing"},
    {"text": "校验压缩包完整后删原件", "state": "todo"},
], "1/3", "选了 A：先打包再删")
w.progress_panel.set_badge("1/3")

for i, (name, args, secs, _ok) in enumerate(STEPS):
    w.flow.add_call(name, args, f"c{i}")
    w.flow.finish(f"c{i}", True, f"#{i} 的返回", secs)
w.flow_panel.set_badge(str(len(STEPS)))

w.show()

out = ROOT / (f"shot-{forced}.png" if forced else "shot.png")
QTimer.singleShot(620, lambda: (w.grab().save(str(out)), app.quit()))
app.exec()
print("saved", out, "配色:", theme.scheme())
