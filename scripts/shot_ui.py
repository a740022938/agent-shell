"""渲染一张界面快照到 shot.png（或 shot-dark.png / shot-light.png）。

    venv\\Scripts\\python.exe scripts\\shot_ui.py            # 跟系统配色
    venv\\Scripts\\python.exe scripts\\shot_ui.py --dark     # 强制深色
    venv\\Scripts\\python.exe scripts\\shot_ui.py --light    # 强制浅色

想拍成"有活儿在跑"的样子，就造一轮完整的回答：思考块 + 内联时间线 + 正文 +
计量行，右边「进度」摆三步计划。时间线里**点开一步**，连「完整入参 + 返回」
一起拍进去——那是第七十四刀从右侧流水搬过来的本事，不拍出来等于没验。
**只改内存，不写盘**——会话、任务、流程都还是你自己的。

注意：右栏的高度是**按内容收的**（见 Panel.set_fit / _fit_plan_view），
所以这张图同时也在验「空的地方不占地方」。
"""
import os
import sys
import time
from pathlib import Path

if "--offscreen" in sys.argv:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QPoint, QTimer  # noqa: E402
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
    w._update_info()

# ---------- 对话：一轮完整的活 ----------
w.chat.append_user("看看 D:\\agent-work 里有什么，把大于 1MB 的文件挑出来")
w.chat.append_reasoning(
    "先 list_dir 列一层，按大小筛出超过 1 MB 的。\n"
    "如果都在根目录，就不用递归了——这个目录不长草。")

STEPS = [
    ("list_dir", {"path": "D:\\agent-work"}, 0.02, True,
     "12 个条目\n  模型.bin   3.2 GB\n  日志.txt   2.1 MB\n  备份.zip   1.4 GB\n  …"),
    ("find_big", {"min_mb": 1}, 0.31, True,
     "3 个超过 1MB：模型.bin、日志.txt、备份.zip"),
    ("read_file", {"path": "日志.txt", "limit": 3}, 0.06, True,
     "2026-12-20 21:04 启动\n2026-12-20 21:06 加载模型\n2026-12-20 21:07 就绪"),
]
for i, (name, args, _secs, _ok, _out) in enumerate(STEPS):
    w.chat.append_step(name, args, f"c{i}")
for i, (_n, _a, secs, ok, out) in enumerate(STEPS):
    w.chat.finish_step(f"c{i}", ok, secs, out)

# 点开第一步：图里要看得见「展开之后长什么样」。
# 必须放在 close_message() 之后——收工那一刻时间线会按「超过两条就收起」折叠，
# 先点开等于白点（第一次拍出来就是折叠头一行，什么细节都没看见）。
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

# 收工之后再把时间线摊开、点开第一步：这张图要拍的是「展开能看见入参和返回」。
# 注意取 _round_bot：close_message() 之后 _bot 已经交棒成 None，
# 只认 _bot 的话这段是空转（第二版图还是折叠头，就是这么来的）。
row = w.chat._round_bot or w.chat._bot
if row is not None:
    row.timeline.set_open(True)
    row.timeline._lines["c0"].set_open(True)

# ---------- 右栏：只剩进度 ----------
w.plan.set_steps([
    {"text": "列出三个大文件并核对大小", "state": "done"},
    {"text": "按 A 方案打包成 归档.zip", "state": "doing"},
    {"text": "校验压缩包完整后删原件", "state": "todo"},
], "1/3", "选了 A：先打包再删")
w.progress_panel.set_badge("1/3")

w.show()

# ---------- 出制品那一屏（--art）----------
# 拍的是「让位」之后的样子：右栏是预览，进度收成底行那颗 `▤ 1/3`。
# 图现造一张（磁盘上不落真文件，会话也不动），只是为了验版面，不是作品。
if "--art" in sys.argv:
    import tempfile

    from PySide6.QtGui import QColor, QPainter, QPixmap

    tmp = Path(tempfile.mkdtemp(prefix="shot-art-")) / "封面-1221-2215.png"
    pm = QPixmap(900, 560)
    pm.fill(QColor("#16233c"))
    pt = QPainter(pm)
    pt.fillRect(0, 360, 900, 200, QColor("#0c1526"))
    pt.setBrush(QColor("#3f6fd8"))
    pt.setPen(QColor("#7ea6ff"))
    pt.drawEllipse(110, 70, 250, 250)
    pt.setPen(QColor("#5c7ba8"))
    for i in range(6):
        pt.drawLine(480, 150 + i * 30, 820 - i * 26, 150 + i * 30)
    pt.end()
    pm.save(str(tmp))
    w._preview_artifact(str(tmp), "封面-1221-2215.png",
                        tmp.stat().st_size, "image", auto=True)

out = ROOT / (f"shot-art-{forced}.png" if ("--art" in sys.argv and forced)
              else "shot-art.png" if "--art" in sys.argv
              else f"shot-{forced}.png" if forced else "shot.png")
def snap() -> None:
    """对准这一轮的顶：思考块 + 整条时间线（含展开的入参和返回）+ 正文。

    不滚的话拍下来的是「贴底」那一屏——时间线正好被顶出去，图上一行都看不见；
    滚到最顶又会拍到那条欢迎语（91 个工具那张表），同样看不见这一轮的活。
    所以对准「这一轮那条回复」的 y 坐标。_want_bottom 先关掉，免得排完版又弹回底部。
    """
    w.chat._want_bottom = False
    row = w.chat._round_bot or w.chat._bot
    bar = w.chat.verticalScrollBar()
    if row is not None:
        y = row.mapTo(w.chat.widget(), QPoint(0, 0)).y()
        bar.setValue(max(0, y - 10))
    w.grab().save(str(out))
    app.quit()


QTimer.singleShot(620, snap)
app.exec()
print("saved", out, "配色:", theme.scheme())
