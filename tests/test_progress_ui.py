"""进度事件真的会落到状态栏——不需要鼠标、不需要真窗口。

第十七刀（下载器）里最难验的从来不是下载，而是「下载中 42%」到底有没有显示出来。
真机点按钮会被焦点、窗口被还原、双实例这些跟功能无关的事搅乱，
所以把链路的最后一段单独拎出来考：事件进 _on_event，状态栏出字。

_on_event 是普通方法，随便给个对象当 self 就能调。PROGRESS 分支只许碰 self.status，
下面这个桩就只给它 status 一个属性——它要是偷摸去碰 chat / plan / flow，
这里会当场 AttributeError，比人眼盯屏幕可靠。

跑法：venv\\Scripts\\python.exe tests\\test_progress_ui.py
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")      # 不弹窗，也就抢不到前台

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtWidgets import QApplication, QLabel            # noqa: E402

from core import download as dl                              # noqa: E402
from core import events, toolnames                           # noqa: E402
from core.tools import registry                              # noqa: E402
from ui.main_window import MainWindow                        # noqa: E402

PASS = FAIL = 0


def ok(cond, what: str) -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ok   {what}")
    else:
        FAIL += 1
        print(f"  FAIL {what}")


class OnlyStatus:
    """故意只给两样东西：状态栏 和 顶栏那一行。

    _on_event 拿到的窗口可能还构造到一半，越界碰别的属性就会炸。
    加了顶栏之后，允许碰的从 1 样变成 2 样——所以这里把两样都显式列出来。
    将来谁再想多碰第三样，这个测试会先红，逼他先想清楚要不要。
    """

    def __init__(self):
        self.status = QLabel("（空闲）")
        self.steps = []

    def _show_step(self, text: str) -> None:
        self.steps.append(text)


app = QApplication.instance() or QApplication([])


print("\n[1] 进度事件写进状态栏")
bar = QLabel("（空闲）")
fake = OnlyStatus()
fake.status = bar

MainWindow._on_event(fake, {"type": events.PROGRESS, "text": "下载中 42% · 8.4 MB / 20.0 MB"})
bar_text = bar.text()
print(f"       状态栏现在：{bar_text!r}")
ok("下载中 42%" in bar_text, "百分比原样显示")
ok("8.4 MB / 20.0 MB" in bar_text, "已下/总量原样显示")

print("\n[2] 没有 text 时不显示空白")
MainWindow._on_event(fake, {"type": events.PROGRESS})
ok(bar.text() == "进行中…", f"空文本兜底成「进行中…」，实际 {bar.text()!r}")

print("\n[3] 连续进度是覆盖，不是迭加")
MainWindow._on_event(fake, {"type": events.PROGRESS, "text": "下载中 5% · 1.0 MB / 20.0 MB"})
MainWindow._on_event(fake, {"type": events.PROGRESS, "text": "下载中 99% · 19.8 MB / 20.0 MB"})
ok("99%" in bar.text() and "5%" not in bar.text(), "后一条盖掉前一条，不会堆成一长串")

print("\n[4] 别的进度类型不会被当成进度")
MainWindow._on_event(fake, {"type": events.PROGRESS, "text": "上传中 30%"})
ok("上传中 30%" in bar.text(), "老实的文字照样显示（通道不挑内容）")

print("\n[5] registry.report：没人听的时候一声不吭，听众坏了也不带崩工具")
registry.PROGRESS = None
try:
    registry.report("download_file", 1, 2, "下载中 50%")
    ok(True, "没挂回调时 report 不炸")
except Exception as e:                                     # noqa: BLE001
    ok(False, f"没挂回调时 report 炸了：{e!r}")

got = []
registry.PROGRESS = lambda name, done, total, text: got.append((name, done, total, text))
registry.report("download_file", 1048576, 20971520, "下载中 5%")
ok(got == [("download_file", 1048576, 20971520, "下载中 5%")], f"回调收到原样四件事，实际 {got}")


def boom(*_a):
    raise RuntimeError("界面挂了")


registry.PROGRESS = boom
try:
    registry.report("download_file", 2, 3, "下载中 66%")
    ok(True, "回调抛异常被吞掉，不传染给下载")
except Exception as e:                                     # noqa: BLE001
    ok(False, f"回调异常漏出来了：{e!r}")
registry.PROGRESS = None

print("\n[6] 工具登记：中文名、能不能被模型看见、参数齐不齐")
ok(toolnames.label("download_file").strip().endswith("下文件"),
   f"中文名是「下文件」，实际 {toolnames.label('download_file')!r}")

from core.tools import loader                                # noqa: E402

loader.load_all()
schema = [s for s in registry.schemas()
          if s.get("function", {}).get("name") == "download_file"]
ok(len(schema) == 1, f"load_all 之后模型能看见 download_file（{len(schema)} 条）")
props = schema[0]["function"]["parameters"]["properties"] if schema else {}
ok("url" in props, "参数里有 url")
ok("save_to" in props, "参数里有 save_to")
ok("retries" in props, "参数里有 retries（重试次数让模型能调）")

print("\n[7] 人话单位换算（状态栏上给人看的那串）")
ok(dl.human(0) == "0 字节", f"0 → {dl.human(0)!r}（不许出现 0.0）")
ok(dl.human(1023) == "1023 字节", f"1023 → {dl.human(1023)!r}")
ok(dl.human(1024) == "1.0 KB", f"1024 → {dl.human(1024)!r}")
ok(dl.human(1048576) == "1.0 MB", f"1MB → {dl.human(1048576)!r}")
ok(dl.human(20971520) == "20.0 MB", f"20MB → {dl.human(20971520)!r}")
ok(dl.human(3 * 1024 ** 3) == "3.0 GB", f"3GB → {dl.human(3 * 1024 ** 3)!r}")

print("\n[8] 自治规划步骤进计划面板")

class _PlanCtl:
    def __init__(self, task=None): self._task = task
    def runtime_task(self): return self._task

class _FakePlan:
    def __init__(self): self.got = None
    def set_steps(self, steps, progress="", note=""):
        self.got = (list(steps), progress, note)
    def progress_text(self): return self.got[1] if self.got else ""

class _FakeProgress:
    def __init__(self): self.badge = ""; self.expanded = False
    def set_badge(self, t): self.badge = t
    def is_expanded(self): return self.expanded
    def set_expanded(self, v): self.expanded = True

def _plan_holder(task=None):
    h = OnlyStatus()
    h.plan = _FakePlan()
    h.progress_panel = _FakeProgress()
    h.ctl = _PlanCtl(task)
    h._render_plan = lambda steps, progress="", note="": MainWindow._render_plan(
        h, steps, progress, note)
    return h

task_plan = [{"text": "摸底", "state": "todo"}, {"text": "动手", "state": "todo"}]

h = _plan_holder({"plan": task_plan})
MainWindow._on_event(h, {"type": events.TASK_PLAN, "steps": task_plan})
ok(h.plan.got[0] == task_plan, "事件 steps 直接填进计划面板")
ok(h.progress_panel.expanded, "有计划摊开进度页")

h2 = _plan_holder({"plan": task_plan})
MainWindow._on_event(h2, {"type": events.TASK_PLAN})
ok(h2.plan.got[0] == task_plan, "事件缺 steps 时从任务账兜底")

h3 = _plan_holder(None)
MainWindow._on_event(h3, {"type": events.TASK_PLAN})
ok(h3.plan.got[0] == [], "无步骤不炸、面板落空")

print(f"\n{'=' * 46}\n通过 {PASS} / 失败 {FAIL}\n{'=' * 46}")
sys.exit(1 if FAIL else 0)
