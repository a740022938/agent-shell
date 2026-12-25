"""插头页测试（无头）：嵌入模式、预设、圆点、flush 闸门、设置页三页签。

不真起进程——预设落地那一步会把 _start_probe 顶掉，只验配置填得对不对。
"""
import os
import sys
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6.QtWidgets import (  # noqa: E402
    QApplication, QDialogButtonBox, QMessageBox, QWidget,
)

app = QApplication([])

from core import httpopener  # noqa: E402
from core import mcpcfg  # noqa: E402
from ui.dialogs.mcp_manage import PRESETS, McpDialog  # noqa: E402
from ui.dialogs.settings import SettingsDialog  # noqa: E402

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


_warned, _informed = [], []
QMessageBox.warning = classmethod(lambda cls, *a, **k: _warned.append(a[2] if len(a) > 2 else ""))
QMessageBox.information = classmethod(lambda cls, *a, **k: _informed.append(a[2] if len(a) > 2 else ""))
QMessageBox.question = classmethod(lambda cls, *a, **k: QMessageBox.Yes)

EMPTY = {"mcp": {"servers": {}}}
_HOST = QWidget()          # 嵌入的前提是有爹：没爹的 Qt.Widget 会被升成窗口


def panel(cfg):
    return McpDialog(cfg, _HOST, embed=True)


print("— 嵌入模式 —")
p = panel({"mcp": {"servers": {}}})
chk("不当独立窗口（不自带标题栏）", p.isWindow() is False, p.isWindow())
chk("没有 QDialogButtonBox（保存归设置管）",
    not p.findChildren(QDialogButtonBox), "embed 时不该有独立保存按钮")

print("— 圆点标记 —")
cfg = {"mcp": {"servers": {
    "on1": {"command": "x", "enabled": True, "mode": "read", "timeout": 60},
    "off1": {"command": "y", "enabled": False, "mode": "read", "timeout": 60},
}}}
p2 = panel(cfg)
texts = [p2.list.item(r).text() for r in range(p2.list.count())]
chk("启用的实心点", any(t.startswith("● on1") for t in texts), texts)
chk("停用的空心点", any(t.startswith("○ off1") for t in texts), texts)
chk("停用行里写明已停用", any("已停用" in t for t in texts), texts)

print("— 预设：多媒体工具箱 —")
cfg3 = {"mcp": {"servers": {}}}
p3 = panel(cfg3)
with mock.patch.object(McpDialog, "_start_probe"):        # 别在测试里真起进程
    p3._add_preset("media")
spec = p3.servers.get("media") or {}
chk("插上了 media", "media" in p3.servers, list(p3.servers))
chk("命令是工具箱的 python", spec.get("command", "").endswith("python.exe"),
    spec.get("command"))
chk("参数指向转接器",
    any(str(a).endswith("media_server.py") for a in spec.get("args") or []),
    spec.get("args"))
chk("cwd 是工具箱根", spec.get("cwd") == r"E:\AI\工具箱Pro", spec.get("cwd"))
chk("超时给足（长任务）", spec.get("timeout") == 3600, spec.get("timeout"))
chk("默认权限标准档", spec.get("mode") == "write", spec.get("mode"))
chk("标记了改动", p3.mcp_changed is True)
chk("清单里已出现", any(p3.list.item(r).data(0x0100) == "media"
                        for r in range(p3.list.count())))
chk("详情已载入这台", p3._cur == "media" and p3.cmd.text() == spec.get("command"),
    (p3._cur, p3.cmd.text()))

print("— 预设不覆盖已经调过的 —")
p3.servers["media"]["tool_modes"] = {"tts_speak": "exec"}
_informed.clear()
p3._cur = ""                                              # 让 _stash 不去改当前这台
with mock.patch.object(McpDialog, "_start_probe"):
    p3._add_preset("media")
chk("重复插只提示", _informed, _informed)
chk("原来那把权限还在", p3.servers["media"]["tool_modes"] == {"tts_speak": "exec"},
    p3.servers["media"].get("tool_modes"))

print("— 浏览器预设带好权限分档 —")
p4 = panel({"mcp": {"servers": {}}})
with mock.patch.object(McpDialog, "_start_probe"):
    p4._add_preset("browser")
b = p4.servers.get("browser") or {}
chk("浏览器默认只读", b.get("mode") == "read", b.get("mode"))
chk("点/填归标准档", (b.get("tool_modes") or {}).get("click") == "write",
    b.get("tool_modes"))
chk("JS 归执行档", (b.get("tool_modes") or {}).get("js") == "exec", b.get("tool_modes"))

print("— flush 闸门 —")
cfg5 = {"mcp": {"servers": {"demo": {"command": "py.exe", "args": ["d.py"],
                                    "mode": "read", "timeout": 60}}}}
p5 = panel(cfg5)
p5.list.setCurrentRow(0)
chk("原样 flush 通过", p5.flush() is True)
chk("原样 flush 不算改动", p5.mcp_changed is False, p5.mcp_changed)
p5.cmd.setText("")
_warned.clear()
chk("命令空的 flush 被拦", p5.flush() is False and _warned, _warned)
p5.cmd.setText("py.exe")
p5.name.setText("name with space")
_warned.clear()
chk("名字带空格的 flush 被拦", p5.flush() is False and _warned, _warned)

print("— 设置页四页签 + 保存闸门 —")
cfg6 = {"mcp": {"servers": {}}, "providers": {}, "ui": {}}
sd = SettingsDialog(cfg6, None)
chk("四个页签", sd.tabs.count() == 4, sd.tabs.count())
chk("第三页叫插头", sd.tabs.tabText(2) == "插头", sd.tabs.tabText(2))
chk("第三页就是插头面板", sd.tabs.widget(2) is sd.plug_page)
chk("第四页是存储", sd.tabs.tabText(3) == "存储", sd.tabs.tabText(3))
chk("插头页是嵌入的", sd.plug_page.embed is True)
chk("默认标题跟随模型页", sd.windowTitle() == "设置 · 模型", sd.windowTitle())
sd.tabs.setCurrentIndex(2)
chk("切到插头页标题跟随", sd.windowTitle() == "设置 · 插头", sd.windowTitle())
sd.tabs.setCurrentIndex(3)
chk("切到存储页标题跟随", sd.windowTitle() == "设置 · 存储", sd.windowTitle())
sd.tabs.setCurrentIndex(0)
sd.plug_page.servers["bad"] = {"command": "", "mode": "read", "timeout": 60}
_warned.clear()
sd._ok()
chk("插头配错时不许关窗", sd.result() != 1 and _warned, (_warned, sd.result()))

print("— 测试连接不许冻界面 —")
# 以前 _test() 是在界面线程里直接 urlopen(timeout=10)：地址不通就僵满 10 秒。
# 现在请求扔进 _Probe 线程，按钮先变「正在测试…」，回来再还原。
import time as _time  # noqa: E402
import urllib.error as _uerr  # noqa: E402


def _slow_then_fail(*a, **k):
    _time.sleep(0.4)                       # 假装一个卡住的端点
    raise _uerr.URLError("连不上（测试用）")


_real = sd.test_btn.text()
# 上面那个 cfg6 没配服务商（combo 是空的），这条要的是「有地址、地址不理人」，
# 另起一个配好本机服务商的窗口来测，别去动前面的断言。
cfg7 = {"mcp": {"servers": {}}, "provider": "local", "ui": {}, "providers": {
    "local": {"label": "本机", "base_url": "http://127.0.0.1:8686/v1",
              "api_key": "", "model": "qwen-test"}}}
sd2 = SettingsDialog(cfg7, None)
_real = sd2.test_btn.text()
with mock.patch("core.httpopener.open", _slow_then_fail):
    _warned.clear()
    t0 = _time.monotonic()
    sd2._test()                            # 这一下必须立刻返回
    spent = _time.monotonic() - t0
    chk("调用立刻返回（<0.2 秒）", spent < 0.2, f"{spent:.3f}s")
    chk("按钮变成正在测试…", sd2.test_btn.text() == "正在测试…", sd2.test_btn.text())
    chk("按钮这期间是灰的", sd2.test_btn.isEnabled() is False)
    chk("后台线程真的在跑",
        getattr(sd2, "_test_probe", None) is not None and sd2._test_probe.isRunning())

    deadline = _time.monotonic() + 5
    while _time.monotonic() < deadline and not _warned:
        app.processEvents()
        _time.sleep(0.02)
    chk("结果回来照实报失败", bool(_warned) and "连不上" in _warned[0], _warned)
chk("按钮还原成「测试连接」", sd2.test_btn.text() == _real, sd2.test_btn.text())
chk("按钮也重新可点", sd2.test_btn.isEnabled() is True)

print("— 底栏角标样式 —")
from ui import theme
_q = theme.qss()
_c = theme.colors()
chk("进度角标有专属规则", "#planBadge" in _q)
chk("手机角标有专属规则", "#phoneBadge" in _q)
# 手机角标必须走灰底 ghost_bg；漏写专属规则就会掉进全局默认蓝底主按钮，在底栏很扎眼
_phone_block = _q.split("#phoneBadge", 1)[1].split("}", 1)[0]
chk("手机角标用灰底", f"background:{_c['ghost_bg']}" in _phone_block, _phone_block[:60])
chk("手机角标不沾蓝主按钮底", f"background:{_c['accent']}" not in _phone_block, _phone_block[:60])

print()
print(f"插头页测试 {ok}/{ok + fail}" + ("" if not fail else f"，失败：{fails}"))
sys.exit(0 if not fail else 1)
