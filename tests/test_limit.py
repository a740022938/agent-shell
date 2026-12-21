"""走满步数：兜底一句「人话交代」，而不是只贴一句"跑满了"。

真机上最常见的收场是：上面一串工具流水、下面一行计费，中间什么都没有。
用户看不出做成了什么、该不该说「继续」。这一刀在走满时**再要一次**——
不带工具、关掉思考，让它照回执说两三句。

四件事要卡住：
  1. 走满 + 最后一次没说正文 → 多发一次调用，且这次**没有 tools 字段**、thinking=disabled；
  2. 兜底拿到的正文原样落进对话（流式给界面、也进历史），DONE 的原因写明"补了一句交代"；
  3. 兜底也空回 → 退回我们自己那句"跑满 N 步"的说明，绝不装作答完了；
  4. 最后一次已经说了正文 → 不再多发（多花一次钱不值）。

跑法：venv\Scripts\python.exe tests\test_limit.py
"""
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import config, events, tools   # noqa: E402
from core.agent import Agent             # noqa: E402

MODE = {"name": "wrap"}                  # wrap / empty / said
REQS = []                                # 每次请求的现场：有没有 tools、thinking、最后一条 user


class Mock(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(n))
        msgs = body.get("messages") or []
        last_user = ""
        for m in reversed(msgs):
            if m.get("role") == "user":
                last_user = str(m.get("content") or "")
                break
        REQS.append({"has_tools": "tools" in body,
                     "thinking": (body.get("thinking") or {}).get("type"),
                     "last_user": last_user,
                     "n_msgs": len(msgs)})

        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()

        def sse(delta):
            self.wfile.write(("data: " + json.dumps({"choices": [{"delta": delta}]})
                              + "\n\n").encode())
            self.wfile.flush()

        is_wrap = "步数预算用完了" in last_user
        if is_wrap:
            if MODE["name"] == "empty":
                pass                                  # 空回：正文一个字没有
            else:
                sse({"content": "做成："})
                sse({"content": "扫了两遍目录，找到 3 个候选文件；"})
                sse({"content": "停在核对那一步，说「继续」我从对账接着做。"})
        elif MODE["name"] == "said":
            sse({"content": "我先看看目录。"})
            sse({"tool_calls": [{"index": 0, "id": f"c{len(REQS)}", "type": "function",
                                 "function": {"name": "list_dir",
                                              "arguments": json.dumps({"path": "D:\\agent-shell\\tests"})}}]})
        else:
            sse({"tool_calls": [{"index": 0, "id": f"c{len(REQS)}", "type": "function",
                                 "function": {"name": "list_dir",
                                              "arguments": json.dumps({"path": "D:\\agent-shell\\tests"})}}]})

        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()


def run_once(port: int, mode: str, steps: int):
    MODE["name"] = mode
    REQS.clear()
    srv = HTTPServer(("127.0.0.1", port), Mock)
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    cfg = config.load()
    cfg["provider"] = "mock"
    cfg.setdefault("providers", {})["mock"] = {
        "label": "mock", "base_url": f"http://127.0.0.1:{port}/v1",
        "model": "mock", "api_key": "x", "temperature": 0.1,
        "request_timeout": 30, "thinking": True,
    }
    cfg["max_steps"] = steps
    cfg["ui"] = {"thinking": True}
    tools.configure(cfg)
    tools.load_all()

    evs = []
    agent = Agent(cfg, evs.append)
    agent.add_user("看看 tests 目录里有什么，顺手核一遍")
    agent.run()
    srv.shutdown()
    return agent, evs


def main() -> int:
    checks = []
    done = lambda evs: next((e for e in evs if e["type"] == events.DONE), {})
    deltas = lambda evs: "".join(e.get("text", "") for e in evs if e["type"] == events.DELTA)

    print("— 走满三刀，兜底要一句交代 —")
    ag, evs = run_once(18771, "wrap", 3)
    wraps = [r for r in REQS if "步数预算用完了" in r["last_user"]]
    checks.append(("走满后多发了一次调用", len(REQS) == 4, len(REQS)))
    checks.append(("兜底那次真的一次只发一次", len(wraps) == 1, len(wraps)))
    checks.append(("兜底那次没有给工具", wraps and not wraps[0]["has_tools"], wraps[:1]))
    checks.append(("兜底那次把推理关掉了", wraps and wraps[0]["thinking"] == "disabled",
                   wraps[:1]))
    checks.append(("兜底的话进了对话", "停在核对那一步" in deltas(evs), deltas(evs)[-120:]))
    checks.append(("DONE 写明补了一句交代", "补了一句交代" in done(evs).get("reason", ""),
                   done(evs).get("reason")))
    checks.append(("兜底的话也进了历史", "停在核对那一步" in (ag._said or ""), (ag._said or "")[:80]))

    print("— 兜底也空回：用我们自己的说明顶上 —")
    ag, evs = run_once(18772, "empty", 2)
    text = deltas(evs)
    checks.append(("空回时不装作答完了", "跑满 2 步" in text, text[-140:]))
    checks.append(("DONE 不写「补了一句交代」", "补了一句交代" not in done(evs).get("reason", ""),
                   done(evs).get("reason")))
    checks.append(("空回也照样收尾", events.DONE in [e["type"] for e in evs]))

    print("— 最后一刀已经有正文：不再多发 —")
    ag, evs = run_once(18773, "said", 2)
    checks.append(("没有多发调用", len(REQS) == 2, len(REQS)))
    checks.append(("也不贴「跑满」的说明（它已经说过话）", "跑满" not in deltas(evs), deltas(evs)[-100:]))
    checks.append(("正文留住了", "我先看看目录" in (ag._said or ""), (ag._said or "")[:60]))

    bad = [n for n, o, *_ in checks if not o]
    for e in checks:
        print(("  ok  " if e[1] else "  !!  ") + e[0] + ("" if len(e) < 3 else f"   {e[2]}"))
    print(f"\n走满兜底测试 {len(checks) - len(bad)}/{len(checks)}: "
          + ("通过" if not bad else f"失败 → {bad}"))
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())
