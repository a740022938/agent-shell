"""跟它说「你好」，它应该只回一句。

真机现象：一句招呼换来一大篇——列计划、开表格、问要不要帮忙。根子不在模型，
在提示词：整篇二十几条都是"怎么干活"（多步先列计划、干完要留痕、输出分两份用表格），
而模型没法判断"这句话是不是任务"，它只会照着规矩办事。

这一刀在代码里分路（软提醒对弱模型无效，第一百二十一刀已验）：
认出寒暄 → 换一套极短提示、一个工具表都不发、只走一步、跳过收尾自检。

卡这几件事：
  1. 判定要窄：「你好 / 谢谢 / 好的 / 在吗」算；「你好，帮我清一下桌面」「删了吧」不算；
  2. 寒暄那一轮：只发 1 次请求、payload 里没有 tools、system 里没有"列计划/表格"那套；
  3. 收尾干净：一句正文落历史，DONE 是「完成」，不带自检插话；
  4. 反面：真派活的那一轮照旧——有 tools、system 还是完整那套。

跑法：venv\Scripts\python.exe tests\test_small.py
"""
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import config, events, tools          # noqa: E402
from core.agent import Agent                    # noqa: E402
from core.smalltalk import is_smalltalk         # noqa: E402

MODE = {"name": "small"}      # small=一句短话 / task=先调工具再收尾
REQS = []


class Mock(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(n))
        msgs = body.get("messages") or []
        system = ""
        for m in msgs:
            if m.get("role") == "system":
                system = str(m.get("content") or "")
                break
        REQS.append({"system": system, "has_tools": "tools" in body,
                     "n_tools": len(body.get("tools") or [])})

        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()

        def sse(delta):
            self.wfile.write(("data: " + json.dumps({"choices": [{"delta": delta}]})
                              + "\n\n").encode())
            self.wfile.flush()

        first = len(REQS) == 1
        if MODE["name"] == "small":
            sse({"content": "你好，有事说一声。"})
        elif first:
            sse({"tool_calls": [{"index": 0, "id": "c1", "type": "function",
                                 "function": {"name": "list_dir",
                                              "arguments": json.dumps({"path": "D:\\agent-shell\\tests"})}}]})
        else:
            sse({"content": "tests 目录里有不少测试脚本，具体见上面的回执。"})

        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()


def run_once(port: int, mode: str, text: str):
    MODE["name"] = mode
    REQS.clear()
    srv = HTTPServer(("127.0.0.1", port), Mock)
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    cfg = config.load()
    cfg["provider"] = "mock"
    cfg.setdefault("providers", {})["mock"] = {
        "label": "mock", "base_url": f"http://127.0.0.1:{port}/v1",
        "model": "mock", "api_key": "x", "temperature": 0.1,
        "request_timeout": 30, "thinking": False,
    }
    cfg["max_steps"] = 8
    cfg["ui"] = {"thinking": False}
    tools.configure(cfg)
    tools.load_all()

    evs = []
    ag = Agent(cfg, evs.append)
    ag.add_user(text)
    ag.run()
    srv.shutdown()
    return ag, evs


def main() -> int:
    checks = []

    print("— 认得出什么是招呼，什么不是 —")
    for t in ("你好", "您好！", "嗨", "谢谢", "辛苦了", "好的", "在吗", "你好呀", "嗯嗯", "hi!"):
        checks.append((f"「{t}」算寒暄", is_smalltalk(t)))
    for t in ("你好，帮我清一下桌面", "帮我把这个改成 pdf", "今天几号", "删了吧",
              "谢谢，顺便把日志删了", "在吗，那个表格呢"):
        checks.append((f"「{t}」不算寒暄", not is_smalltalk(t)))
    checks.append(("带图不算寒暄", not is_smalltalk("你好", has_attach=True)))

    print("— 真壳：一句「你好」只回一句 —")
    ag, evs = run_once(18791, "small", "你好")
    done = next((e for e in evs if e["type"] == events.DONE), {})
    text = "".join(e.get("text", "") for e in evs if e["type"] == events.DELTA)
    checks.append(("认成寒暄了", ag._small is True))
    checks.append(("只发了 1 次请求", len(REQS) == 1, len(REQS)))
    checks.append(("payload 里没有 tools", REQS and not REQS[0]["has_tools"], REQS[:1]))
    checks.append(("提示词是短的那套", REQS and "不是任务" in REQS[0]["system"]))
    checks.append(("提示词里没有干活规矩", REQS and "多步任务必须先列计划" not in REQS[0]["system"]))
    checks.append(("提示词里没有表格那套", REQS and "Markdown 表格" not in REQS[0]["system"]))
    checks.append(("提示词很短（<400 字）", REQS and len(REQS[0]["system"]) < 400,
                   REQS and len(REQS[0]["system"])))
    checks.append(("回的话很短（<60 字）", len(text) <= 60, text))
    checks.append(("收尾是「完成」", done.get("reason") == "完成", done.get("reason")))
    checks.append(("正文落进了历史", "有事说一声" in ag.session.messages[-1].get("content", ""),
                   ag.session.messages[-1].get("content")))

    print("— 反面：真派活照旧 —")
    ag2, evs2 = run_once(18792, "task", "帮我把 tests 目录列一遍")
    checks.append(("不算寒暄", ag2._small is False))
    checks.append(("payload 里有 tools", REQS and REQS[0]["has_tools"], REQS[:1]))
    checks.append(("工具表不少（>10）", REQS and REQS[0]["n_tools"] > 10, REQS and REQS[0]["n_tools"]))
    checks.append(("system 还是完整那套", REQS and "多步任务必须先列计划" in REQS[0]["system"]))
    checks.append(("活干完了", next((e for e in evs2 if e["type"] == events.DONE), {})
                   .get("reason", "").startswith("完成"), next((e for e in evs2
                                                               if e["type"] == events.DONE), {}).get("reason")))

    bad = [n for n, o, *_ in checks if not o]
    for e in checks:
        print(("  ok  " if e[1] else "  !!  ") + e[0] + ("" if len(e) < 3 else f"   {e[2]!r}"[:120]))
    print(f"\n寒暄闸测试 {len(checks) - len(bad)}/{len(checks)}: "
          + ("通过" if not bad else f"失败 → {bad}"))
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())
