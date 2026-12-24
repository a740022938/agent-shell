"""模型能力标记：不支持工具的模型不许假装调工具。

跑法：& .\\venv\\Scripts\\python.exe tests\\test_caps.py
"""
import copy
import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtWidgets import QApplication                       # noqa: E402

from core import config, events, tools                           # noqa: E402
from core.agent import Agent, SYSTEM_CHAT_TMPL, SYSTEM_TMPL      # noqa: E402
import ui.dialogs.settings as S                                  # noqa: E402

ok = 0
bad = []


def chk(name, cond, extra=""):
    global ok
    if cond:
        ok += 1
        print(f"  ok  {name}")
    else:
        bad.append(name)
        print(f" FAIL {name}  {extra}")


app = QApplication.instance() or QApplication([])

print("— 配置层 —")
chk("缺省是支持工具的", config.CAPS_DEFAULT["tools"] is True)
# DEFAULTS 只内置了两家，测试用全部预设当配置
BASE = {
    "provider": "openai",
    "providers": copy.deepcopy(config.PRESETS),
    "context": {"max_tokens": 60000, "reserve": 8000, "min_keep": 2},
    "max_steps": 8,
}
cfg = copy.deepcopy(BASE)
_dscur = config.PRESETS["deepseek"]["model"]
chk(f"{_dscur} 标了工具", config.model_caps(cfg, "deepseek", _dscur)["tools"])
chk("gpt-4o 标了能看图", config.model_caps(cfg, "openai", "gpt-4o")["vision"])
chk("本地 qwen4 不能看图", config.model_caps(cfg, "local", "qwen4")["vision"] is False)
chk("没标过的模型沿用缺省（仍支持工具）",
    config.model_caps(cfg, "local", "从没见过的模型")["tools"] is True)

config.set_model_caps(cfg, "local", "从没见过的模型", {"tools": False, "json": False})
chk("写进去能读回", config.model_caps(cfg, "local", "从没见过的模型")["tools"] is False)
chk("没写的项保持缺省",
    config.model_caps(cfg, "local", "从没见过的模型")["vision"] is False
    and config.model_caps(cfg, "local", "从没见过的模型")["json"] is False)
chk("不影响别的模型", config.model_caps(cfg, "local", "qwen4")["tools"] is True)

print("— 提示词两套 —")
chk("有工具版提到 update_plan", "update_plan" in SYSTEM_TMPL)
chk("提示词引导优先文件工具", "优先用结构化文件工具" in SYSTEM_TMPL)
chk("纯聊天版明说不支持", "不支持工具调用" in SYSTEM_CHAT_TMPL)
chk("纯聊天版不许编文件", "绝不要编造" in SYSTEM_CHAT_TMPL)

print("— 设置对话框 —")
dlg = S.SettingsDialog(copy.deepcopy(BASE))
dlg.combo.setCurrentIndex(dlg.combo.findData("openai"))
chk("打开就是当前模型的能力", dlg.cap_vision.isChecked() is True
    and dlg.cap_tools.isChecked() is True)
dlg.model.setEditText("o4-mini")
chk("切模型能力跟着切", dlg.cap_vision.isChecked() is True)
dlg.cap_vision.setChecked(False)
dlg.model.setEditText("gpt-4o")
chk("切走时把改动记下了",
    dlg.cfg["providers"]["openai"]["model_caps"]["o4-mini"]["vision"] is False,
    dlg.cfg["providers"]["openai"]["model_caps"])
chk("另一个模型没被波及",
    dlg.cfg["providers"]["openai"]["model_caps"]["gpt-4o"]["vision"] is True)

dlg.cap_tools.setChecked(False)
v = dlg.values()
chk("保存带出 caps",
    v["providers"]["openai"]["model_caps"]["gpt-4o"]["tools"] is False,
    v["providers"]["openai"]["model_caps"])


# ---------- 真链路：模拟一个"给工具也不调"的模型 ----------

class Mock(BaseHTTPRequestHandler):
    seen = []

    def log_message(self, *a):
        pass

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(n))
        Mock.seen.append(body)

        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        payload = {"choices": [{"delta": {"content": "这个我做不了。"}}]}
        self.wfile.write(("data: " + json.dumps(payload) + "\n\n").encode())
        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()


def run_once(caps: dict):
    Mock.seen.clear()
    srv = HTTPServer(("127.0.0.1", 18811), Mock)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    c = copy.deepcopy(config.DEFAULTS)
    c["provider"] = "mock"
    c["providers"]["mock"] = {
        "label": "mock", "base_url": "http://127.0.0.1:18811/v1",
        "model": "weak", "api_key": "x", "temperature": 0.1,
        "request_timeout": 30, "model_caps": {"weak": caps},
    }
    c["max_steps"] = 4
    tools.configure(c)
    tools.load_all()
    evs = []
    a = Agent(c, evs.append)
    a.add_user("把 D:\\agent-work 里的旧日志删掉")
    a.run()
    srv.shutdown()
    return evs


print("— 链路：标记为不支持工具 —")
evs = run_once({"tools": False})
body = Mock.seen[0] if Mock.seen else {}
chk("请求里不带 tools 字段", "tools" not in body, list(body)[:8])
chk("system 是纯聊天版", "不支持工具调用" in body["messages"][0]["content"])
chk("没有 tool_calls 事件", not [e for e in evs if e["type"] == events.TOOL_CALL])
chk("只有一步", max([e.get("of") or 0 for e in evs if e["type"] == events.STEP] or [0]) == 1,
    [e.get("of") for e in evs if e["type"] == events.STEP])
chk("界面上说明了原因",
    any(e["type"] == events.STATUS and "不支持工具调用" in (e.get("text") or "") for e in evs),
    [e.get("text") for e in evs if e["type"] == events.STATUS])
chk("正常收尾", any(e["type"] == events.DONE for e in evs))

print("— 链路：标记为支持工具（对照）—")
evs = run_once({"tools": True})
body = Mock.seen[0] if Mock.seen else {}
chk("请求里带 tools", isinstance(body.get("tools"), list) and body["tools"], list(body)[:8])
chk("system 是完整版", "update_plan" in body["messages"][0]["content"])
chk("步数按配置来（4）",
    max([e.get("of") or 0 for e in evs if e["type"] == events.STEP] or [0]) == 4,
    [e.get("of") for e in evs if e["type"] == events.STEP])

print("— 探测按钮 —")


class MockTool(BaseHTTPRequestHandler):
    """一个真的会调工具的假模型。"""

    def log_message(self, *a):
        pass

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        self.rfile.read(n)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        payload = {"choices": [{"delta": {"tool_calls": [{
            "index": 0, "id": "call_1", "type": "function",
            "function": {"name": "get_time", "arguments": "{}"}}]}}]}
        self.wfile.write(("data: " + json.dumps(payload) + "\n\n").encode())
        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()


def probe_against(handler, port: int, prev_checked: bool):
    srv = HTTPServer(("127.0.0.1", port), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    c = copy.deepcopy(BASE)
    c["provider"] = "mock"
    c["providers"]["mock"] = {
        "label": "mock", "base_url": f"http://127.0.0.1:{port}/v1",
        "model": "probe-me", "api_key": "x", "temperature": 0.1,
        "request_timeout": 20,
    }
    d = S.SettingsDialog(c)
    d.cap_tools.setChecked(prev_checked)
    d._probe()
    srv.shutdown()
    return d.cap_tools.isChecked()


real_info, real_warn = S.QMessageBox.information, S.QMessageBox.warning
S.QMessageBox.information = staticmethod(lambda *a, **k: None)
S.QMessageBox.warning = staticmethod(lambda *a, **k: None)
try:
    chk("探测到会调工具 → 自动勾上",
        probe_against(MockTool, 18812, prev_checked=False) is True)
    chk("探测到不调工具 → 自动取消勾选",
        probe_against(Mock, 18813, prev_checked=True) is False)
finally:
    S.QMessageBox.information, S.QMessageBox.warning = real_info, real_warn

print()
print(f"{ok} 通过 / {len(bad)} 失败")
if bad:
    for b in bad:
        print("  ✗", b)
sys.exit(1 if bad else 0)
