"""ask_user 通道测试：模型停下来问、内核挂起等、界面回话、结果回灌。

不依赖真实模型和真实界面：用一个假 emit 在收到 QUESTION 的瞬间就当"用户点了"。
端口 18769。
"""
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import config, events, tools  # noqa: E402
from core.agent import Agent  # noqa: E402


class Mock(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(n))
        self.last_body = body
        has_tool_msg = any(m.get("role") == "tool" for m in body["messages"])

        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()

        def sse(delta, usage=None):
            payload = {"choices": [{"delta": delta}]}
            if usage:
                payload["usage"] = usage
            self.wfile.write(("data: " + json.dumps(payload) + "\n\n").encode())
            self.wfile.flush()

        if not has_tool_msg:
            # 先流一点"思考"，再发起提问
            sse({"reasoning_content": "这里要用户拍板，"})
            sse({"reasoning_content": "我不该替他决定。"})
            sse({"content": "这一步得你来定。"})
            sse({"tool_calls": [{"index": 0, "id": "call_ask", "type": "function",
                                 "function": {"name": "ask_user", "arguments": ""}}]})
            sse({"tool_calls": [{"index": 0, "function": {"arguments":
                '{"question":"先备份还是直接改？","options":['
                '{"label":"A. 先备份","description":"稳妥，多一步"},'
                '{"label":"B. 直接改","description":"快，但改坏要靠备份救"}]}'}}]})
        else:
            sse({"content": "好，按你选的来。"})

        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()


def main():
    srv = HTTPServer(("127.0.0.1", 18769), Mock)
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    cfg = config.load()
    cfg["provider"] = "mock"
    cfg.setdefault("providers", {})["mock"] = {
        "label": "mock", "base_url": "http://127.0.0.1:18769/v1",
        "model": "mock", "api_key": "x", "temperature": 0.1,
        "request_timeout": 30,
    }
    cfg["max_steps"] = 4
    tools.configure(cfg)
    tools.load_all()

    got = []
    holder = {}

    def emit(ev):
        got.append(ev)
        if ev["type"] == events.QUESTION:
            holder["q"] = ev
            holder["reply_at"] = len(got)
            # 模拟用户点第一个按钮（同线程内回话，验证不会死锁）
            agent.resolve_answer(ev["call_id"], ["A. 先备份"])

    agent = Agent(cfg, emit)
    holder["agent"] = agent
    agent.add_user("改一下配置文件")
    agent.run()

    types = [e["type"] for e in got]
    checks = []

    q = holder.get("q") or {}
    checks.append(("收到提问事件", bool(q)))
    checks.append(("问题原文对", q.get("question") == "先备份还是直接改？"))
    checks.append(("选项解析成两条", len(q.get("options") or []) == 2))
    checks.append(("选项带说明", (q.get("options") or [{}])[0].get("description") == "稳妥，多一步"))
    checks.append(("收到思考片段", types.count(events.REASONING) == 2))

    res = [e for e in got if e["type"] == events.TOOL_RESULT]
    checks.append(("工具返回成功", bool(res) and res[0]["ok"]))
    checks.append(("结果带用户选择", bool(res) and "A. 先备份" in res[0]["output"]))
    checks.append(("答案回灌到模型", bool(res) and "用户选择了" in res[0]["output"]))
    checks.append(("轮次走完", events.DONE in types))
    from core.tools import registry as treg
    checks.append(("没留悬挂回调", treg.ASK_HANDLER is None))

    # 选项容错：模型常把 options 写成字符串数组
    from core.tools.builtin.ask import _norm
    checks.append(("字符串选项兼容", _norm(["甲", "乙"]) == [
        {"label": "甲", "description": ""}, {"label": "乙", "description": ""}]))
    checks.append(("选项上限 8 个", len(_norm([f"选项{i}" for i in range(20)])) == 8))

    # ── call_id 串轮收口：旧答案不能漏进下一轮提问 ──
    # 先塞一条上一轮的旧答案并叫醒；新一轮 _ask_user 应先清空旧答案，
    # 旧 call_id 对不上 → 按未选处理，不能把旧 picks 当成本轮用户选择。
    lock_agent = Agent(cfg, lambda ev: None)
    lock_agent.answer_timeout = 1.0
    lock_agent._answer = {"call_id": "ask_old", "picks": ["A. 先备份"]}
    lock_agent._answer_event.set()
    old = lock_agent._ask_user("新一问？", [
        {"label": "A. 先备份", "description": ""},
        {"label": "B. 直接改", "description": ""}])
    checks.append(("串轮旧答案按未选处理", "最佳方案" in old))
    checks.append(("串轮答案没被当成用户选择", "用户选择了" not in old))
    lock_agent.stop()

    # ── 自治模式：ask_user 直接短路，不发提问、不挂起，按首选自行决策 ──
    auto_got = []

    def emit_auto(ev):
        auto_got.append(ev)

    agent2 = Agent(cfg, emit_auto)
    agent2.session.mode = "autonomous"
    agent2.add_user("做个回文函数")
    agent2.run()

    types2 = [e["type"] for e in auto_got]
    res2 = [e for e in auto_got if e["type"] == events.TOOL_RESULT]
    checks.append(("自治不发提问事件", events.QUESTION not in types2))
    checks.append(("ask_user 有结果回灌", bool(res2)))
    checks.append(("结果按首选自行决策",
                   bool(res2) and "自行决策" in res2[0]["output"]))
    checks.append(("自治轮次走完", events.DONE in types2))
    from core.tools import registry as treg2
    checks.append(("自治没留悬挂回调", treg2.ASK_HANDLER is None))
    srv.shutdown()

    bad = [n for n, ok in checks if not ok]
    for e in got:
        if e["type"] == events.REASONING:
            print("  [思考]", e["text"])
    print(f"提问通道测试 {len(checks) - len(bad)}/{len(checks)}: "
          + ("通过" if not bad else f"失败 → {bad}"))
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())
