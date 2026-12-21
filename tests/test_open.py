"""「继续」要真的接得上：走满不销账，下一轮接着停的地方走。

第一百二十二刀让它在跑满时交代「说继续我从这儿接」，可那时候断点账是**直接删掉**的——
用户真回一句「继续」，模型手上连"停在第几步、落了哪几个文件、临走交代了什么"都没有，
只能从历史里猜，而历史的最后一条是它自己那段交代，看着像已经答完了。

这一刀补的就是这段：走满时改存一张"待续"的账，下一轮认得出"用户是在接着说"，
把接点挂进提示词；用户换了话题就作废——把上一轮的接点硬塞给新问题，
比不接更糟（等于凭空给它编了个前情）。

卡这几件事：
  1. 走满后账还在，且标成 open，带 step / artifacts / wrap；
  2. 说得像「继续 / 接着做」→ 认；换话题、说了别的一整句 → 作废；
  3. 真壳两轮：第二轮请求的 system 里出现「接着上一轮做」，带停在第几步与接点原文；
  4. 第二轮正常答完 → 待续账销掉，不带进第三轮（不能一直粘着）；
  5. 待续账不当断点接：工具往返已经在历史里，绝不重放（第二轮 turn 里没有旧往返）。

跑法：venv\Scripts\python.exe tests\test_open.py
"""
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import config, events, journal, tools   # noqa: E402
from core.agent import Agent                     # noqa: E402

MODE = {"name": "tools"}      # tools=每一步都调工具（会走满） / chat=只说话
REQS = []                     # 每次请求的现场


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
        last_user = ""
        for m in reversed(msgs):
            if m.get("role") == "user":
                last_user = str(m.get("content") or "")
                break
        REQS.append({"system": system, "last_user": last_user,
                     "has_tools": "tools" in body})

        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()

        def sse(delta):
            self.wfile.write(("data: " + json.dumps({"choices": [{"delta": delta}]})
                              + "\n\n").encode())
            self.wfile.flush()

        is_wrap = "步数预算用完了" in last_user
        if is_wrap:
            sse({"content": "目录扫完了，找到 3 个候选；停在核对那一步，说「继续」我从对账接着做。"})
        elif MODE["name"] == "chat":
            sse({"content": "接上了，这一段对账我做完了。"})
        else:
            sse({"tool_calls": [{"index": 0, "id": f"c{len(REQS)}", "type": "function",
                                 "function": {"name": "list_dir",
                                              "arguments": json.dumps({"path": "D:\\agent-shell\\tests"})}}]})

        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()


def serve(port: int, mode: str):
    MODE["name"] = mode
    REQS.clear()
    srv = HTTPServer(("127.0.0.1", port), Mock)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def make_cfg(port: int, steps: int) -> dict:
    cfg = config.load()
    cfg["provider"] = "mock"
    cfg.setdefault("providers", {})["mock"] = {
        "label": "mock", "base_url": f"http://127.0.0.1:{port}/v1",
        "model": "mock", "api_key": "x", "temperature": 0.1,
        "request_timeout": 30, "thinking": False,
    }
    cfg["max_steps"] = steps
    cfg["ui"] = {"thinking": False}
    tools.configure(cfg)
    tools.load_all()
    return cfg


class FakeSession:
    def __init__(self, msgs):
        self.messages = msgs


def main() -> int:
    checks = []

    print("— 待续账认不认这个会话 —")
    base = [{"role": "user", "content": "把目录清一遍"},
            {"role": "tool", "content": "..."},
            {"role": "assistant", "content": "扫完了"}]
    # answered 是"收尾落盘之后"的条数，跟 base 对齐才对得上账
    rec = {"open": True, "step": 20, "of": 20, "wrap": "停在核对，说继续从对账接着做",
           "artifacts": [{"path": "D:\\out\\a.docx"}], "answered": len(base)}
    checks.append(("用户还没说话 → 认", journal.usable_open(rec, FakeSession(list(base)))))
    for word in ("继续", "接着做", "往下走", "继续吧"):
        checks.append((f"「{word}」→ 认",
                       journal.usable_open(rec, FakeSession(base + [{"role": "user", "content": word}]))))
    for bad in ("今天几号", "把那个文档改成 pdf 吧，顺便再压小一点", "算了"):
        checks.append((f"「{bad[:8]}」→ 作废",
                       not journal.usable_open(rec, FakeSession(
                           base + [{"role": "user", "content": bad}]))))
    checks.append(("隔了两条 → 作废", not journal.usable_open(
        rec, FakeSession(base + [{"role": "user", "content": "继续"},
                                 {"role": "assistant", "content": "好"}]))))
    checks.append(("没标 open 的账不算待续", not journal.usable_open(
        dict(rec, open=False), FakeSession(list(base)))))

    print("— 真壳第一轮：跑满两刀，账要留着 —")
    srv = serve(18781, "tools")
    cfg = make_cfg(18781, 2)
    evs = []
    ag = Agent(cfg, evs.append)
    ag.add_user("扫一遍 tests 目录，核出可疑的")
    ag.run()
    srv.shutdown()
    sid = ag.session.id
    op = journal.load_open(sid)
    checks.append(("走满后账还在，且标成待续", bool(op) and op.get("open") is True, op.get("step")))
    checks.append(("账里记着停在第几步", op.get("step") == 2 and op.get("of") == 2,
                   (op.get("step"), op.get("of"))))
    checks.append(("账里记着临走那段交代", "停在核对那一步" in (op.get("wrap") or ""),
                   (op.get("wrap") or "")[:40]))
    checks.append(("交代落了历史", "停在核对那一步" in (ag._said or "")))

    print("— 第二轮说「继续」：提示词里要接上 —")
    srv = serve(18782, "chat")
    cfg = make_cfg(18782, 2)          # 配置重来，账在盘上
    evs2 = []
    ag2 = Agent(cfg, evs2.append)
    ag2.session = ag.session          # 同一个会话
    ag2.add_user("继续")
    ag2.run()
    srv.shutdown()
    sys1 = REQS[0]["system"] if REQS else ""
    checks.append(("第二轮只有一次请求（直接答完）", len(REQS) == 1, len(REQS)))
    checks.append(("提示词里挂上了「接着上一轮做」", "接着上一轮做" in sys1))
    checks.append(("说清了停在第 2/2 步", "第 2/2 步" in sys1))
    checks.append(("带上了临走那段交代", "停在核对那一步" in sys1))
    checks.append(("提醒别重做、别重写", "不要重写一遍" in sys1 or "别从头再来" in sys1))
    checks.append(("第二轮里也有那句提示（取自 system）", bool(sys1)))
    checks.append(("答完之后待续账销掉", not journal.load_open(sid),
                   journal.load(sid)))
    checks.append(("正常答完的收尾不写待续", "完成" in (next((e for e in evs2
                                                          if e["type"] == events.DONE), {}).get("reason", "")),
                   next((e for e in evs2 if e["type"] == events.DONE), {}).get("reason")))

    print("— 第三条路：跑满之后换了话题 —")
    srv = serve(18783, "tools")
    cfg = make_cfg(18783, 2)
    ag3 = Agent(cfg, [].append)
    ag3.add_user("扫一遍 tests 目录，核出可疑的")
    ag3.run()
    srv.shutdown()
    checks.append(("这次也留了账", bool(journal.load_open(ag3.session.id))))
    srv = serve(18784, "chat")
    cfg = make_cfg(18784, 2)
    ag4 = Agent(cfg, [].append)
    ag4.session = ag3.session
    ag4.add_user("今天几号")
    ag4.run()
    srv.shutdown()
    sys1 = REQS[0]["system"] if REQS else ""
    checks.append(("换话题就不接：提示词里没有「接着上一轮做」", "接着上一轮做" not in sys1))
    checks.append(("旧账顺手作废", not journal.load_open(ag3.session.id)))

    bad = [n for n, o, *_ in checks if not o]
    for e in checks:
        print(("  ok  " if e[1] else "  !!  ") + e[0] + ("" if len(e) < 3 else f"   {e[2]!r}"[:150]))
    print(f"\n待续账测试 {len(checks) - len(bad)}/{len(checks)}: "
          + ("通过" if not bad else f"失败 → {bad}"))
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())
