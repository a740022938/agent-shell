"""第四刀骨架：顶栏的灯、底栏的按钮、提示位的寿命。

这一刀改的全是「看着对不对」的东西，最容易被"截图里看着没问题"骗过去。
所以只考能断言的：

1. **灯说不了的就别说**。本地没探过 → 灰；探到 503 → 黄不是红；
   云端 → 只报上次调用结果，不许假装实时。
2. **一颗按钮两种意思**。发送 ↔ 停止，靠 `mode` 属性换色，不是两个控件。
3. **提示位会自己收，但不许收掉更新的**。旧定时器把新消息清掉，
   这个 bug 每改一次提示位都会重现。
4. **顶栏的短名**砍掉量化尾巴，但完整名字还得在 tooltip / 菜单里。

跑法：venv\\Scripts\\python.exe tests\\test_topbar.py
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtWidgets import QApplication                     # noqa: E402

from ui.main_window import MainWindow, _tiny                   # noqa: E402
from ui.widgets.top_bar import TopBar                          # noqa: E402

PASS = FAIL = 0


def ok(cond, what: str) -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ok   {what}")
    else:
        FAIL += 1
        print(f"  FAIL {what}")


def main() -> int:
    app = QApplication.instance() or QApplication([])          # noqa: F841

    print("— 顶栏 —")
    bar = TopBar()
    bar.set_lamp("ok", "端口通了")
    ok(bar.lamp.property("state") == "ok", "绿灯就是 ok")
    bar.set_lamp("loading")
    ok(bar.lamp.property("state") == "loading", "加载中是黄灯，不是红灯")
    bar.set_lamp("都没这个状态")
    ok(bar.lamp.property("state") == "down", "不认识的状态一律当灰：宁可不说，不可乱说")
    bar.set_busy(True)
    ok(not bar.stop.isHidden(), "跑起来才给停止按钮")
    bar.set_busy(False)
    ok(bar.stop.isHidden(), "闲着的时候收起来，别摆个按了没用的")
    bar.set_step("第 3 步 / 共 12 步 · 正在读网页")
    ok("第 3 步" in bar.step.text(), "中间那行只管这一轮的进度")

    print("— 短名 —")
    ok(_tiny(r"D:\m\Qwen4-35B-A3B-Uncensored-AD-Q4_K_M.gguf") == "Qwen4-35B-A3B",
       "量化档和 uncensored 尾巴砍掉，只留认得出的那截")
    ok(_tiny("deepseek-chat") == "deepseek-chat", "云端的名字本来就不长，不动它")
    ok(_tiny("") == "", "空的还是空的，不编一个")

    print("— 底栏的按钮 —")
    w = MainWindow()
    ok(hasattr(w, "ctl") and w.ctl.agent is w.agent, "窗口经门面持 agent，ctl 已装配")
    ok(w.ctl.session is w.agent.session, "门面会话与内核会话同一对象")
    w._set_busy_ui(True)
    ok(w.run_btn.text() == "停止", "跑起来：发送变停止")
    ok(w.run_btn.property("mode") == "stop", "换个属性让 QSS 转红，不是换控件")
    ok(not w.topbar.stop.isHidden(), "顶栏也跟着露停止")
    w._set_busy_ui(False)
    ok(w.run_btn.text() == "发送" and w.run_btn.property("mode") == "send",
       "收工：变回发送")
    ok(w.topbar.stop.isHidden(), "顶栏的停止一起收")

    print("— 提示位 —")
    w._note("第一句", hold=0)
    ok(not w.composer_hint.isHidden() and "第一句" in w.composer_hint.text(),
       "有事才亮")
    ok(w.composer_hint.text().startswith("●"), "前面带个点，一眼看见")
    w._note("")
    ok(w.composer_hint.isHidden(), "空串就收回去")

    w._note("会被旧定时器追上的那句", hold=50)
    time.sleep(0.01)
    w._note("后来的新消息", hold=0)
    t_end = time.monotonic() + 0.25
    while time.monotonic() < t_end:         # 让 50ms 那个定时器到点
        app.processEvents()
        time.sleep(0.01)
    ok("新消息" in w.composer_hint.text() and not w.composer_hint.isHidden(),
       "旧定时器到点不许清掉新消息")

    print("— 灯的数据源 —")
    # 造一个本地档喂进去，别用 w._active()：那个读的是用户当前选中的服务商，
    # 用户切到云端之后这几条就全走云端分支了，测的也就不是本地灯。
    local = {"name": "local", "label": "本地 llama.cpp", "managed": True,
             "base_url": "http://127.0.0.1:8686/v1", "model": "m"}
    w._health = {}
    st, _tip = w._lamp_for(local)
    ok(st in ("down", "ok", "loading", "error"), "本地没探过也给个合法状态")
    w._health = {"state": "loading", "detail": "模型在加载"}
    st, _tip = w._lamp_for(local)
    ok(st == "loading", "503 是黄灯（在准备），不是红灯（坏了）")
    w._health = {"state": "error", "detail": "连不上"}
    st, tip = w._lamp_for(local)
    ok(st == "error", "真连不上才红")
    ok("连不上" in (tip or ""), "红灯必须说清为什么")

    cloud = {"name": "ds", "label": "DeepSeek", "base_url": "https://api.deepseek.com",
             "model": "deepseek-chat", "managed": False, "api_key": "sk-test"}
    w._last_call = None
    st, tip = w._lamp_for(cloud)
    ok(st == "down", "云端没调用过 → 灰，不装作通")
    ok("没调用过" in (tip or ""), "并且老实说：不主动探活（要花钱）")
    w._last_call = (True, "21:04", "")
    st, tip = w._lamp_for(cloud)
    ok(st == "ok" and "21:04" in (tip or ""), "云端亮了就写明是「上次」几点")

    print("— 没填 Key 的云端 —")
    # 没 Key 不是「不知道通不通」，是「根本发不出去」。以前这儿报的是
    # 上一句含糊话，用户得发一条消息撞个 401 才知道少填了一格。
    naked = dict(cloud, api_key="")
    st, tip = w._lamp_for(naked)
    ok(st == "error", "没 Key 直接红灯，不装灰")
    ok("API Key" in (tip or ""), "并且点名缺的是什么")
    w._last_call = (True, "21:04", "")
    st, _tip = w._lamp_for(naked)
    ok(st == "error", "上次调用成功也不顶事——现在这条照样发不出去")
    w._last_call = None

    print("— 三态真的传到请求里 —")
    from core.agent import Agent

    class Shell:                       # thinking_on 只读 cfg，裸壳就够
        pass

    sh = Shell()
    sh.cfg = {"ui": {"thinking": True}}
    ok(Agent.thinking_on(sh) is True, "开 → True，显式 enabled")
    sh.cfg = {"ui": {"thinking": False}}
    ok(Agent.thinking_on(sh) is False, "关 → False，显式 disabled（不然 DeepSeek 偷偷想）")
    sh.cfg = {"ui": {"thinking": "auto"}}
    ok(Agent.thinking_on(sh) is None,
       "自动 → None：这个字段整个不提，交服务端自己判断，不是硬塞 True")
    sh.cfg = {"ui": {"thinking": None}}
    ok(Agent.thinking_on(sh) is None,
       "旧账落 None 同样按自动，不误判成关")
    sh.cfg = {}
    ok(Agent.thinking_on(sh) is False, "没设过就是关，沿用老行为")

    print(f"\n骨架测试 {PASS + FAIL}/{PASS + FAIL}，通过 {PASS}，失败 {FAIL}")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
