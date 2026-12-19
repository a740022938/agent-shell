"""渲染一张界面快照到 shot.png。默认用真实平台（中文正常），加 --offscreen 则不弹窗。"""
import os
import sys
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
w.resize(1240, 780)

forced = "dark" if "--dark" in sys.argv else ("light" if "--light" in sys.argv else None)
if forced:
    theme.force(forced)
    app.setStyleSheet(theme.qss())
    w.chat.restyle()
    w.flow.restyle()
    w._update_info()

w.chat.render_history([
    {"role": "user",
     "content": "看看 D:\\agent-work 里有什么，把大于 1MB 的文件挑出来"},
    {"role": "assistant",
     "content": (
         "先看一下目录结构。\n\n"
         "目录里共 12 个条目，超过 1MB 的有三个：\n\n"
         "| 文件 | 大小 | 说明 |\n"
         "|---|---|---|\n"
         "| `模型.bin` | 3.2 GB | 权重 |\n"
         "| `日志.txt` | 2.1 MB | 文本 |\n"
         "| `备份.zip` | 1.4 GB | 归档 |\n\n"
         "需要我把这三个的完整路径列出来吗？"
     )},
    {"role": "user", "content": "把读文件那个函数贴出来，我好看看怎么改"},
    {"role": "assistant",
     "content": (
         "实现在 `core/tools/builtin/fs.py`，核心是这一段：\n\n"
         "```python\n"
         "def read_file(path: str, start: int = 1, limit: int = 400) -> str:\n"
         '    """按行读，带行号，超长截断。"""\n'
         "    p = _safe(path)\n"
         "    if not p.is_file():\n"
         '        raise ToolError(f"不是文件：{path}")\n'
         "    rows = p.read_text(encoding='utf-8', errors='replace').splitlines()\n"
         "    seg = rows[start - 1:start - 1 + limit]\n"
         '    return "\\n".join(f"{i + start:>4}| {t}" for i, t in enumerate(seg))\n'
         "```\n\n"
         "要改的话，注意 `_safe()` 那层拦了沙箱外的路径，别绕过它。"
     )},
])

w.flow.add_call("list_dir", {"path": "."}, "c1")
w.flow.finish("c1", True, "config.json\t312B\nvenv\t<dir>\napp.py\t1.4KB", 0.01)
w.flow.add_call("count_lines", {"path": "core/agent.py"}, "c2")
w.flow.finish("c2", True, "D:\\agent-shell\\core\\agent.py 共 141 行", 0.00)
w.flow_panel.set_badge("2")

# 演示思考过程 + 让用户拍板的选择卡片
w.chat.append_user("这三个大文件怎么处理？")
w.chat.append_reasoning(
    "三个文件 3.2G + 1.4G + 2.1M，一共约 4.7G。\n"
    "删除是不可逆的，我的权限是标准档，删之前应该先问一句。\n"
    "可以先打包归档再删，这样还留得回来。")
w.chat.append_delta("三个文件加起来约 4.7 GB。删之前得先定个策略：")
w.chat.append_question(
    "q-demo", "这三个大文件怎么处理？",
    [
        {"label": "A. 先打包再删", "description": "压到 归档.zip（约 3.9 GB）后删原件，可逆"},
        {"label": "B. 只删日志", "description": "保留模型和备份，只清掉 2.1 MB 的日志"},
        {"label": "C. 都先别动", "description": "只列清单，等你自己决定"},
    ],
    False,
    "推荐 A：省得最多，而且出问题能捞回来")
w.chat.append_delta("你选哪个，我就按哪个来。")
w.chat.close_message()

# 计划面板：模型调 update_plan 之后的样子
w.plan.set_steps([
    {"text": "列出三个大文件并核对大小", "state": "done"},
    {"text": "按 A 方案打包成 归档.zip", "state": "doing"},
    {"text": "校验压缩包完整后删原件", "state": "todo"},
], "1/3", "选了 A：先打包再删")
w.plan_panel.set_badge("1/3")
w.plan_panel.set_expanded(True)

# 造一份"上下文用到七成"的读数，方便看信息面板的样子
_budget = (w.cfg.get("context") or {}).get("max_tokens") or 52000
w._ctx = {"tokens": 21800, "budget": _budget, "dropped": 14, "total": 47}
w.agent.session.usage = {"prompt": 31200, "completion": 1840, "total": 33040}
w._update_info()

w.show()


def _scroll_tools():
    """工具面板滚到 MCP 那几组的中段：截图要能看见外挂工具的名字。"""
    from PySide6.QtWidgets import QCheckBox, QLabel, QScrollArea

    for sa in w.findChildren(QScrollArea):
        if sa.isAncestorOf(w.tools_list):
            boxes = [b for b in w.tools_list.findChildren(QCheckBox)
                     if b.text().startswith("mcp__")]
            if boxes:
                sa.ensureWidgetVisible(boxes[len(boxes) // 2], 0, 0)
                return
            for lab in w.tools_list.findChildren(QLabel):
                if str(lab.text()).startswith("MCP"):
                    sa.ensureWidgetVisible(lab, 0, 0)
                    return
            bar = sa.verticalScrollBar()
            bar.setValue(bar.maximum())


QTimer.singleShot(520, _scroll_tools)
out = ROOT / (f"shot-{forced}.png" if forced else "shot.png")
QTimer.singleShot(620, lambda: (w.grab().save(str(out)), app.quit()))
app.exec()
print("saved", out, "配色:", theme.scheme())
