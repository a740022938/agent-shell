"""MCP 管理界面测试（无头）：载入 / 编辑 / 增删 / 改名 / 保存校验 / 权限表。"""
import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6.QtWidgets import QApplication, QComboBox, QMessageBox  # noqa: E402

app = QApplication([])

from core import mcpcfg  # noqa: E402
from ui.dialogs.mcp_manage import McpDialog  # noqa: E402

ok = fail = 0
fails = []


def chk(name, cond, extra=""):
    global ok, fail
    if cond:
        ok += 1
        print("  ok  " + name)
    else:
        fail += 1
        fails.append(name)
        print("  FAIL " + name + (f"  {extra}" if extra else ""))


# 弹窗一律当成「点了确定」，不然测试会挂在那儿
_warned = []
QMessageBox.warning = classmethod(lambda cls, *a, **k: _warned.append(a[2] if len(a) > 2 else ""))
QMessageBox.question = classmethod(lambda cls, *a, **k: QMessageBox.Yes)

cfg = {"mcp": {"servers": {
    "demo": {"command": "python.exe", "args": ["demo_server.py"], "enabled": True,
             "mode": "read", "timeout": 60, "desc": "样例"},
    "browser": {"command": "python.exe", "args": ["b.py", "--port", "9222"],
                "mode": "read", "timeout": 150,
                "tool_modes": {"click": "write", "js": "exec"}},
}}}

print("— 载入 —")
dlg = McpDialog(cfg)
chk("列表列出两台", dlg.list.count() == 2, dlg.list.count())
chk("按名字排序", dlg.list.item(0).data(0x0100) == "browser",
    dlg.list.item(0).data(0x0100))
dlg.list.setCurrentRow(0)                     # browser
chk("选中后载入名字", dlg._cur == "browser", dlg._cur)
chk("载入命令", dlg.cmd.text() == "python.exe", dlg.cmd.text())
chk("载入参数（一行一个）", dlg.args.toPlainText() == "b.py\n--port\n9222",
    dlg.args.toPlainText())
chk("载入默认权限", dlg.mode.currentData() == "read")
chk("载入超时", dlg.timeout.value() == 150, dlg.timeout.value())
chk("权限表只列配过的", dlg.table.rowCount() == 2, dlg.table.rowCount())
modes = {}
for r in range(dlg.table.rowCount()):
    modes[dlg.table.item(r, 0).text()] = dlg.table.cellWidget(r, 1).property("mode")
chk("权限表带着单独提权", modes == {"click": "write", "js": "exec"}, modes)

print("— 编辑 —")
dlg.timeout.setValue(99)
dlg.desc.setText("改过的说明")
spec = dlg._edit_spec()
chk("改动进 spec", spec["timeout"] == 99 and spec["desc"] == "改过的说明", spec)
chk("参数原样带回去", spec["args"] == ["b.py", "--port", "9222"], spec["args"])
chk("权限表原样带回去", spec["tool_modes"] == {"click": "write", "js": "exec"},
    spec.get("tool_modes"))

# 权限表改一行 → 和默认档一样就该从 tool_modes 里消失
btn = dlg.table.cellWidget(0, 1)
chk("权限格是按钮且带档位", btn.property("mode") == "write", btn.property("mode"))
btn.click()                                   # write → exec
chk("点一下换一档", btn.property("mode") == "exec", btn.property("mode"))
btn.click()                                   # exec → read
chk("点回只读", btn.property("mode") == "read", btn.property("mode"))
chk("按钮文字跟着档位",
    btn.text() == mcpcfg.MODE_LABELS["read"], btn.text())
spec2 = dlg._edit_spec()
chk("改回默认档就不单独记", spec2["tool_modes"] == {"js": "exec"}, spec2.get("tool_modes"))

print("— 切换保住改动 —")
dlg._stash()
demo_row = [r for r in range(dlg.list.count())
            if dlg.list.item(r).data(0x0100) == "demo"][0]
dlg.list.setCurrentRow(demo_row)
chk("切到 demo", dlg._cur == "demo", dlg._cur)
chk("demo 的说明没被 browser 的冲掉", dlg.desc.text() == "样例", dlg.desc.text())
chk("离开前那台的改动已存进内存",
    dlg.servers["browser"]["timeout"] == 99, dlg.servers["browser"]["timeout"])

print("— 添加 / 删除 —")
n0 = dlg.list.count()
dlg._add()
chk("列表多一台", dlg.list.count() == n0 + 1, dlg.list.count())
chk("新名字不撞车", dlg._cur not in ("demo", "browser"), dlg._cur)
chk("新的一台是空命令", dlg.cmd.text() == "", dlg.cmd.text())
chk("加了就标记改动过", dlg.mcp_changed is True)
new_name = dlg._cur
dlg.list.setCurrentRow([r for r in range(dlg.list.count())
                        if dlg.list.item(r).data(0x0100) == "demo"][0])
dlg._del()
chk("删掉 demo", "demo" not in dlg.servers, list(dlg.servers))
chk("删完列表也少一个", dlg.list.count() == n0, dlg.list.count())

print("— 保存校验 —")
dlg.list.setCurrentRow([r for r in range(dlg.list.count())
                        if dlg.list.item(r).data(0x0100) == new_name][0])
dlg.cmd.setText("")                            # 命令空 → 不该保存成功
_warned.clear()
dlg._save()
chk("命令空的保存被拦", dlg.result() != 1 and _warned, (_warned, dlg.result()))
dlg.cmd.setText("py.exe")
dlg.name.setText("bad name")                   # 名字带空格 → 也拦
_warned.clear()
dlg._save()
chk("名字不合法的保存被拦", _warned, _warned)

print("— 保存 —")
dlg.name.setText("newsrv")
dlg.args.setPlainText("a.py\n\n  b.py  ")
dlg._save()
chk("保存后写回 cfg", "newsrv" in cfg["mcp"]["servers"], list(cfg["mcp"]["servers"]))
chk("改名后旧键没了", new_name not in cfg["mcp"]["servers"], list(cfg["mcp"]["servers"]))
chk("参数去空行去空白",
    cfg["mcp"]["servers"]["newsrv"]["args"] == ["a.py", "b.py"],
    cfg["mcp"]["servers"]["newsrv"].get("args"))
chk("保存标记了改动", dlg.mcp_changed is True)
chk("对话框是 Accepted", dlg.result() == 1, dlg.result())

print("— 没改就不重连 —")
cfg2 = {"mcp": {"servers": {"a": {"command": "x", "mode": "read", "timeout": 120}}}}
d2 = McpDialog(cfg2)
d2.list.setCurrentRow(0)
d2._save()
chk("原样保存不算改动", d2.mcp_changed is False, d2.mcp_changed)

print("— 探测 —")
cfg3 = {"mcp": {"servers": {"demo": {
    "command": sys.executable,
    "args": [str(ROOT / "mcp" / "demo_server.py")],
    "mode": "read", "timeout": 30, "tool_modes": {}}}}}
d3 = McpDialog(cfg3)
d3.list.setCurrentRow(0)
tools, err = mcpcfg.discover("demo", cfg3["mcp"]["servers"]["demo"], ROOT / "data" / "logs")
chk("探测拿得到工具", not err and tools, (err, tools))
d3._on_probe("demo", tools, err)
chk("探测后表里真有这些工具",
    d3.table.rowCount() == len(tools) and d3.table.item(0, 0).text() == tools[0]["name"],
    (d3.table.rowCount(), len(tools)))
d3._on_probe("demo", [], "连不上")
chk("探测失败只提示不崩", "连不上" in d3.probe_hint.text(), d3.probe_hint.text())

print()
print(f"MCP 界面测试 {ok}/{ok + fail}" + ("" if not fail else f"，失败：{fails}"))
sys.exit(0 if not fail else 1)
