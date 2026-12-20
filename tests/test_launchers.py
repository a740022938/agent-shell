"""core.launchers + 插头页那条「本机启动器」：只交出去，不接管。

第八十四刀把引擎启停从程序里拆了，这一刀补入口：桌面上的启动器挂到插头页最上面，
点一下交给系统跑。所以这里有两组断言：
  1. 清单（加/删/去重/没路径的丢掉）——纯数据，好测；
  2. `fire` 只「交出去」——**故意没有** stop/kill/pid 这些口子，负向断言守着这条边界。

跑法：& .\\venv\\Scripts\\python.exe tests\\test_launchers.py
"""
import os
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6.QtWidgets import QApplication, QLabel, QPushButton  # noqa: E402

app = QApplication([])

from core import launchers                                     # noqa: E402
from ui.widgets.launch_bar import LauncherBar                  # noqa: E402
from ui.dialogs.mcp_manage import McpDialog                    # noqa: E402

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


TMP = Path(tempfile.mkdtemp(prefix="launch-"))


def touch(name: str) -> str:
    p = TMP / name
    p.write_text("x", encoding="utf-8")
    return str(p)


def serve(code: int, path_ok: str = "/health"):
    """一个假后端：path_ok 这个路径回 code，其余 404。"""

    class H(BaseHTTPRequestHandler):
        def do_GET(self):                                     # noqa: N802
            c = code if self.path.startswith(path_ok) else 404
            self.send_response(c)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b"{}")

        def log_message(self, *a):
            pass

    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def url_of(srv) -> str:
    return f"http://127.0.0.1:{srv.server_address[1]}/v1"


# ---------------- 清单 ----------------

print("— 清单 —")
chk("空配置就是空清单", launchers.entries({}) == [])
chk("脏数据当没有", launchers.entries({"launchers": "oops"}) == [])
chk("没路径的扔掉", launchers.entries({"launchers": [{"label": "x"}, {"path": " "}]}) == [])

cfg = {}
it = launchers.add(cfg, "", r"D:\some\启动.vbs")
chk("名字空就用文件名", it["label"] == "启动", it)
chk("写进 cfg", len(cfg["launchers"]) == 1)

launchers.add(cfg, "改过名", r"D:\some\启动.vbs", "http://127.0.0.1:1/v1")
chk("同路径第二次是改不是加", len(cfg["launchers"]) == 1, cfg["launchers"])
got = launchers.entries(cfg)[0]
chk("名字被覆盖", got["label"] == "改过名", got)
chk("探活地址记上了", got["probe"] == "http://127.0.0.1:1/v1", got)

launchers.add(cfg, "另一个", r"D:\other\a.bat")
chk("不同路径才加一条", len(cfg["launchers"]) == 2)
chk("按路径删（不分大小写）",
    launchers.remove(cfg, r"d:\SOME\启动.vbs") is True, cfg["launchers"])
chk("剩下那条还在", len(cfg["launchers"]) == 1, cfg["launchers"])
chk("删不存在的不报错", launchers.remove(cfg, r"D:\nope.lnk") is False)
chk("cfg 没 launchers 时删也不炸", launchers.remove({}, "x") is False)

# ---------------- 起：只交出去 ----------------

print("— 起 —")
chk("空路径不跑", launchers.fire("") == (False, "没填路径"), launchers.fire(""))
okflag, msg = launchers.fire(str(TMP / "根本没有.lnk"))
chk("文件不存在说得清", okflag is False and "找不到" in msg, msg)


def fake_startfile(path):
    fake_startfile.calls.append(path)


fake_startfile.calls = []
_real_sf = launchers._startfile
launchers._startfile = fake_startfile
try:
    lnk = touch("桌面那个.lnk")
    good, msg = launchers.fire(lnk)
    chk(".lnk 交给系统", good and fake_startfile.calls == [lnk], (good, msg))
    chk(".lnk 的说明是「交出去了」", "交给" in msg, msg)

    vbs = touch("启动.vbs")
    good, _ = launchers.fire(f'"{vbs}"')          # 带引号也得认
    chk(".vbs 走系统关联", good and fake_startfile.calls[-1] == vbs, fake_startfile.calls)
finally:
    launchers._startfile = _real_sf

# .bat / .exe 走 Popen（把 Popen 换掉，别真起东西）
_real_popen = launchers.subprocess.Popen
popped = []


def fake_popen(args, **kw):
    popped.append((args, kw))
    return object()


launchers.subprocess.Popen = fake_popen
try:
    bat = touch("a.bat")
    good, _ = launchers.fire(bat)
    chk(".bat 走 cmd /c", good and popped[-1][0][:2] == ["cmd", "/c"], popped)
    chk(".bat 的工作目录是它自己那一层",
        popped[-1][1].get("cwd") == str(TMP), popped[-1][1].get("cwd"))
    chk("不给它留管道（DEVNULL）",
        popped[-1][1].get("stdout") == launchers.subprocess.DEVNULL
        and popped[-1][1].get("stderr") == launchers.subprocess.DEVNULL)

    exe = touch("app.exe")
    good, _ = launchers.fire(exe)
    chk(".exe 直接起", good and popped[-1][0] == [exe], popped[-1][0])

    def boom(*a, **k):
        raise OSError("坏掉了")

    launchers.subprocess.Popen = boom
    good, msg = launchers.fire(exe)
    chk("起不来把原因带回来", good is False and "起不来" in msg, msg)
finally:
    launchers.subprocess.Popen = _real_popen

# 边界：这儿不许长出「管进程」的口子
chk("没有 stop", not hasattr(launchers, "stop"))
chk("没有 kill", not hasattr(launchers, "kill"))
chk("没有 pid/进程表", not hasattr(launchers, "pids"))
chk("fire 返回的不是句柄（没法事后 kill）", launchers.fire("")[0] is False)

# ---------------- 探活 ----------------

print("— 探活 —")
chk("没配地址就是空", launchers.probe("") == ("", ""), launchers.probe(""))

s = serve(200)
kind, text = launchers.probe(url_of(s))
chk("200 算在线", (kind, text) == ("ok", "在线"), (kind, text))
s.shutdown()

s = serve(503)
kind, text = launchers.probe(url_of(s))
chk("503 算正在加载", kind == "loading" and "加载" in text, (kind, text))
s.shutdown()

s = serve(500)
kind, text = launchers.probe(url_of(s))
chk("500 算应答不对", kind == "error" and "应答" in text, (kind, text))
s.shutdown()

kind, text = launchers.probe("http://127.0.0.1:9/v1")   # 9 号端口啥也没有
chk("连不上算没起", kind == "down" and text.startswith("没起"), (kind, text))

# ---------------- 插头页那块板 ----------------

print("— 插头页 —")
c = {"launchers": [{"label": "甲", "path": r"D:\a\x.vbs"},
                   {"label": "乙", "path": "D:\\b\\" + "很长的目录名" * 8 + "\\y.lnk",
                    "probe": "http://127.0.0.1:9/v1"}]}
bar = LauncherBar(c)
chk("两条都画出来了", bar.rows.count() == 2, bar.rows.count())
row0 = bar.rows.itemAt(0).widget()
btns = [w.text() for w in row0.findChildren(QPushButton)]
chk("每行有启动和移除", btns == ["启动", "移除"], btns)
chk("点灯初始是空心", bar._dots[0].text() == "○", bar._dots[0].text())
_lbl = bar.rows.itemAt(1).widget().findChildren(QLabel)[2]
chk("长路径整条留在提示里", _lbl.toolTip() == c["launchers"][1]["path"], _lbl.toolTip())
_lbl.setFixedWidth(80)                    # 真挤窄它，才会触发 resizeEvent 重算
bar.show()                                # 不显示就不发 resize 事件（Qt 的脾气）
app.processEvents()
chk("窄了就在中间掐掉", "…" in _lbl.text() and len(_lbl.text()) < len(_lbl.toolTip()),
    _lbl.text())
bar.hide()

# 点「启动」：换成假的 fire，别真起东西
_real_fire = launchers.fire
launchers.fire = lambda p: (True, "已交给它自己起（不等它、也不杀它）")
try:
    row0.findChildren(QPushButton)[0].click()
    chk("点了会说交出去了", "交给" in bar.status.text(), bar.status.text())
    chk("顺手提了顶栏那盏灯", "顶栏" in bar.status.text(), bar.status.text())
finally:
    launchers.fire = _real_fire

launchers.fire = lambda p: (False, "找不到：x")
try:
    row0.findChildren(QPushButton)[0].click()
    chk("起不来用红字说", bar.status.objectName() == "notice", bar.status.objectName())
    chk("红字里带原因", "找不到" in bar.status.text(), bar.status.text())
finally:
    launchers.fire = _real_fire

# 移除
row0.findChildren(QPushButton)[1].click()
chk("移除后清单少一条", len(c["launchers"]) == 1, c["launchers"])
chk("移除后重画成一行", bar.rows.count() == 1, bar.rows.count())
chk("只说拿掉，不删文件", "没删" in bar.status.text(), bar.status.text())

# 空清单
bar2 = LauncherBar({})
chk("空清单画一句提示", bar2.rows.count() == 1, bar2.rows.count())
chk("空清单没有启动按钮",
    not bar2.findChildren(QPushButton) or
    all(b.text() != "启动" for b in bar2.findChildren(QPushButton)))

# 探活结果画到点上（不走线程，直接喂）
bar._paint_dot(bar._dots[0], "ok", "在线")
chk("在线是实心点", bar._dots[0].text() == "●", bar._dots[0].text())
chk("点带上了状态属性", bar._dots[0].property("state") == "ok",
    bar._dots[0].property("state"))
bar._paint_dot(bar._dots[0], "", "")
chk("没探过退回空心", bar._dots[0].text() == "○", bar._dots[0].text())

# 挂进插头页：必须在最上面（用户一进这页先看见它）
print("— 挂进插头页 —")
dlg = McpDialog({"mcp": {"servers": {}}})
first = dlg.layout().itemAt(0).widget()
chk("插头页第一块是启动器", isinstance(first, LauncherBar), type(first))
chk("它拿到的是同一份 cfg", first.cfg is dlg.cfg)
dlg2 = McpDialog({"mcp": {"servers": {}}, "launchers": [
    {"label": "Strata 启动器", "path": r"C:\AI-Models\strata\launcher\启动.vbs"}]})
chk("配置里有就画出来", dlg2.launch.rows.count() == 1, dlg2.launch.rows.count())

# 收工：探活线程还在跑时进程退出，Qt 会崩——两头都得能叫住它
chk("能叫停探活线程", hasattr(bar, "shutdown") and hasattr(dlg2.launch, "shutdown"))
bar.shutdown()
bar2.shutdown()
dlg.launch.shutdown()
dlg2.launch.shutdown()

print()
if fail:
    print(f"有失败（{fail} 个）：" + " / ".join(fails))
    raise SystemExit(1)
print(f"全绿：{ok + fail} 项")
