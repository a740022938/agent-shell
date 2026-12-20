"""计划流程测试：模型调 update_plan → 内核拆包发事件 → 回灌干净文本 → 面板能画。

前两段是内核 + mock 接口，最后一段用 offscreen 验证面板。
"""
import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import config, events, tools  # noqa: E402
from core.agent import Agent  # noqa: E402
from core.tools.builtin.plan import _norm  # noqa: E402


class Mock(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(n))
        has_tool_msg = any(m.get("role") == "tool" for m in body["messages"])

        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()

        def sse(delta):
            self.wfile.write(
                ("data: " + json.dumps({"choices": [{"delta": delta}]}) + "\n\n"
                 ).encode())
            self.wfile.flush()

        if not has_tool_msg:
            sse({"content": "这活儿分三步。"})
            steps = [
                {"text": "看目录里有什么", "state": "done"},
                {"text": "统计各文件行数", "state": "doing"},
                {"text": "写一份汇总", "state": "todo"},
            ]
            sse({"tool_calls": [{"index": 0, "id": "call_p", "type": "function",
                                 "function": {"name": "update_plan", "arguments": json.dumps(
                                     {"steps": steps, "note": "先摸底再统计"},
                                     ensure_ascii=False)}}]})
        else:
            sse({"content": "计划已经列好，继续做第二步。"})

        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()


def test_kernel() -> list:
    srv = HTTPServer(("127.0.0.1", 18770), Mock)
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    cfg = config.load()
    cfg["provider"] = "mock"
    cfg.setdefault("providers", {})["mock"] = {
        "label": "mock", "base_url": "http://127.0.0.1:18770/v1",
        "model": "mock", "api_key": "x", "temperature": 0.1,
        "request_timeout": 30,
    }
    cfg["max_steps"] = 4
    tools.configure(cfg)
    tools.load_all()

    got = []
    agent = Agent(cfg, got.append)
    agent.add_user("统计一下这个目录")
    agent.run()
    srv.shutdown()

    plans = [e for e in got if e["type"] == events.PLAN]
    res = [e for e in got if e["type"] == events.TOOL_RESULT]
    checks = [
        ("收到计划事件", len(plans) == 1),
        ("步骤三条", bool(plans) and len(plans[0]["steps"]) == 3),
        ("进度 1/3", bool(plans) and plans[0]["progress"] == "1/3"),
        ("说明带过来了", bool(plans) and plans[0]["note"] == "先摸底再统计"),
        ("状态原样保留",
         bool(plans) and [s["state"] for s in plans[0]["steps"]]
         == ["done", "doing", "todo"]),
        ("回灌给模型的是人话", bool(res) and res[0]["output"].startswith("计划已更新")),
        ("回灌里没有 __plan__", bool(res) and "__plan__" not in res[0]["output"]),
        ("轮次走完", any(e["type"] == events.DONE for e in got)),
    ]
    return checks


def test_norm() -> list:
    a = _norm(["甲", "乙", "丙"])
    b = _norm([{"text": "x", "state": "done"}, {"text": "y"}])
    c = _norm([f"步骤{i}" for i in range(20)])
    d = _norm([])
    return [
        ("字符串数组补状态", [s["state"] for s in a] == ["doing", "todo", "todo"]),
        ("缺状态接在 done 后面", [s["state"] for s in b] == ["done", "doing"]),
        ("超长截到 12 步", len(c) == 12),
        ("空输入返回空", d == []),
        ("非法状态当没给", _norm([{"text": "x", "state": "???"}])[0]["state"] == "doing"),
    ]


def test_panel() -> list:
    from PySide6.QtWidgets import QApplication
    from ui import theme
    from ui.panels.plan import PlanPanel

    app = QApplication.instance() or QApplication([])
    app.setStyle("Fusion")
    theme.apply(app)

    p = PlanPanel()
    p.resize(300, 240)
    checks = []

    p.set_steps([])
    checks.append(("空态进度为空", p.progress_text() == ""))

    p.set_steps([
        {"text": "看目录", "state": "done"},
        {"text": "统计行数", "state": "doing"},
        {"text": "写汇总", "state": "todo"},
    ], "1/3", "先摸底")
    checks.append(("画了三行", len(p._rows) == 4))       # 3 步 + 1 条说明
    checks.append(("进度读得出", p.progress_text() == "1/3"))
    # 第七十五刀：话改成人话，符号配了图例
    checks.append(("头部说人话：第几步 / 共几步", p._head.text().startswith("第 2 步 / 共 3 步")))
    checks.append(("头部点名正在做的那一步", "统计行数" in p._head.text()))
    checks.append(("有步骤才露图例", p._legend.isVisibleTo(p)))
    checks.append(("图例解释了每个符号", all(m in p._legend.text()
                                       for m in ("○", "◐", "●"))))
    checks.append(("进行中那行有高亮名", any(
        lb.objectName() == "planDoing" for lb in p._rows)))
    checks.append(("完成那行是灰的", any(
        lb.objectName() == "planDone" for lb in p._rows)))

    p.set_steps([{"text": "一步", "state": "done"}], "1/1")
    checks.append(("全做完就说全做完", p._head.text() == "1 步全做完了"))

    p.clear()
    checks.append(("清空后没行", p._rows == []))
    checks.append(("清空后进度空", p.progress_text() == ""))
    checks.append(("清空后图例也收", not p._legend.isVisibleTo(p)))
    return checks


def main():
    checks = test_kernel() + test_norm() + test_panel()
    bad = [n for n, ok in checks if not ok]
    print(f"计划测试 {len(checks) - len(bad)}/{len(checks)}: "
          + ("通过" if not bad else f"失败 → {bad}"))
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())
