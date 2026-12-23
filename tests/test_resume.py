"""断点续跑测试：跑了一半就断，重开还能接着走，且**不重放工具**。

第三段是真链路的：假接口第一步让它调 write_file，第二步直接把连接掐了
（模拟进程被杀/接口抖断），然后新建一个 Agent 当"重启后"，
断言它拿到的上下文里有上一次的工具结果、而 write_file 只执行了一次。
"""
import json
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import config, events, journal, tools        # noqa: E402
from core.agent import Agent                            # noqa: E402
from core.session import Session                        # noqa: E402

ok = 0
bad = 0


def chk(name, cond, extra=""):
    global ok, bad
    if cond:
        ok += 1
        print("  ok ", name)
    else:
        bad += 1
        print("  FAIL", name, extra)


print("— 账本本身：存得下、读得回、销得掉 —")
sid = "test-resume-abc"
journal.clear(sid)

rec = {"step": 2, "of": 8, "turn": [{"role": "tool", "content": "x"}],
       "artifacts": [], "fails": {}, "verifies": 0, "answered": 1,
       "user_text": "干活", "resumes": 0}
journal.save(sid, rec)
back = journal.load(sid)
chk("存了能读回来", back.get("step") == 2, back)
chk("自动补上会话 id 和时间", back.get("session") == sid and back.get("updated"), back)
chk("不留临时文件", not (journal.DIR / f"{sid}.tmp").exists())
journal.clear(sid)
chk("销账之后读不到", journal.load(sid) == {}, journal.load(sid))

print("— 工作面字段：落盘读回 / 老账缺字段兜底 —")
sid3 = "test-resume-face"
journal.clear(sid3)
face = {"cwd": "D:\\work", "blockers": [{"name": "run_shell", "out": "exit 1", "n": 3, "src": "dog"}],
        "scratch": "先改配置；再跑测试；收尾"}
rec3 = {"step": 1, "of": 8, "turn": [{"role": "tool", "content": "x"}],
        "answered": 1, "user_text": "干活", **face}
journal.save(sid3, rec3)
fback = journal.load(sid3)
chk("工作面字段落盘读回",
    fback.get("cwd") == "D:\\work"
    and fback["blockers"][0]["name"] == "run_shell"
    and fback["scratch"] == "先改配置；再跑测试；收尾",
    fback)
brief = journal.face_brief(fback)
chk("工作面短摘要拼出目录/阻塞/结论",
    "工作目录：D:\\work" in brief and "阻塞：run_shell" in brief
    and "临时结论：先改配置" in brief, brief)
chk("老账缺字段兜底不炸", journal.face_brief({}) == "", journal.face_brief({}))
chk("老账无 trace 字段按空兜底", list(journal.load(sid3).get("trace") or []) == [],
    journal.load(sid3))
journal.clear(sid3)

print("— 什么账能接、什么账必须扔 —")


def mk(messages, rec):
    s = Session("s-resume")
    s.messages = messages
    return journal.usable(rec, s)


base = {"turn": [{"role": "tool", "content": "x"}], "answered": 1,
        "user_text": "干活", "step": 1, "of": 8}
chk("对得上就接", mk([{"role": "user", "content": "干活"}], base))
chk("空账不接", not mk([{"role": "user", "content": "干活"}], {}))
chk("没有工具往返不接（等于没开跑）",
    not mk([{"role": "user", "content": "干活"}], dict(base, turn=[])))
chk("会话变长了不接（那轮其实答完了）",
    not mk([{"role": "user", "content": "干活"},
            {"role": "assistant", "content": "好了"}], base))
chk("用户改了问题不接（别串线）",
    not mk([{"role": "user", "content": "换个事"}], base))
chk("末尾挂着 note 照样接（note 不进条数）",
    mk([{"role": "user", "content": "干活"},
        {"role": "note", "content": "自检通过"}],
       dict(base, answered=1)))

print("— 摘要话术 —")
chk("说清停在第几步、跑了几个工具",
    journal.summary({"step": 3, "of": 8,
                     "turn": [{"role": "tool"}, {"role": "tool"}]})
    == "停在 第 3/8 步，已经跑完 2 个工具",
    journal.summary({"step": 3, "of": 8, "turn": [{"role": "tool"}] * 2}))


print("— 真链路：断在半路 → 重开接着走 → 工具不重放 —")


class Mock(BaseHTTPRequestHandler):
    seen = []
    kill_at = 2          # 第几次请求把连接掐了（模拟进程/接口断掉）

    def log_message(self, *a):
        pass

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(n))
        Mock.seen.append(body.get("messages") or [])
        idx = len(Mock.seen)
        n_tool = sum(1 for m in body["messages"] if m.get("role") == "tool")

        if idx == Mock.kill_at:
            # 这一下等于"跑到第二步时被拔了电源"：不回话，直接断
            self.send_response(500)
            self.end_headers()
            self.wfile.write(b'{"error":"boom"}')
            return

        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()

        def sse(delta):
            self.wfile.write(
                ("data: " + json.dumps({"choices": [{"delta": delta}]}) + "\n\n").encode())
            self.wfile.flush()

        if n_tool == 0:
            sse({"content": "我来写。"})
            sse({"tool_calls": [{"index": 0, "id": "c1", "type": "function",
                                 "function": {"name": "write_file",
                                              "arguments": '{"path":"resume.txt","content":"一次就好"}'}}]})
        else:
            sse({"content": "写好了，resume.txt 已就位。"})
        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()


work = Path(tempfile.mkdtemp(prefix="resume-"))
srv = HTTPServer(("127.0.0.1", 18771), Mock)
threading.Thread(target=srv.serve_forever, daemon=True).start()

cfg = config.load()
cfg["provider"] = "mock"
cfg.setdefault("providers", {})["mock"] = {
    "label": "mock", "base_url": "http://127.0.0.1:18771/v1", "model": "mock",
    "api_key": "x", "temperature": 0.1, "request_timeout": 20,
}
cfg["max_steps"] = 6
cfg["work_dir"] = str(work)
tools.configure(cfg)
tools.load_all()

# 数一数 write_file 到底被执行了几次（重放的话会是 2）
real_call = tools.call
ran = []


def spy(name, args):
    ran.append(name)
    return real_call(name, args)


tools.call = spy

session = Session("resume-e2e")
got1 = []
a = Agent(cfg, got1.append, session=session)
a.add_user("把 resume.txt 写出来")
a.run()                      # 第二步被掐：这一轮没有结论

chk("断了要报错，不能假装跑完",
    any(e["type"] == events.ERROR for e in got1), [e["type"] for e in got1])
chk("断点账留下来了", bool(journal.load(session.id)), journal.load(session.id))
saved = journal.load(session.id)
chk("记着走到第几步", saved.get("step") == 1, saved.get("step"))
chk("记着已经跑完的工具往返",
    [m.get("role") for m in (saved.get("turn") or [])] == ["assistant", "tool"],
    [m.get("role") for m in (saved.get("turn") or [])])
chk("记着已经核过哪些产物（自检账也要跟着恢复）",
    len(saved.get("artifacts") or []) == 1
    and (saved["artifacts"][0].get("path") or "").endswith("resume.txt"),
    saved.get("artifacts"))
# 工具结果分层留痕：状态 / 一句话摘要 / 产物路径 / 时间戳，完整输出不入库
tr = saved.get("trace") or []
chk("断点账留了工具结果分层痕迹",
    len(tr) == 1 and tr[0].get("name") == "write_file"
    and tr[0].get("ok") is True and tr[0].get("ts"),
    tr)
chk("留痕只存短摘要，不带完整长输出",
    tr and len(tr[0].get("brief") or "") <= 120,
    tr[0].get("brief") if tr else None)
chk("留痕带上产物路径",
    tr and any("resume.txt" in p for p in (tr[0].get("paths") or [])),
    tr[0].get("paths") if tr else None)
chk("模型挂了不落 assistant，但留一条 note 说明为什么断",
    [m.get("role") for m in session.messages] == ["user", "note"],
    session.messages)
chk("文件确实写过一次了", (work / "resume.txt").exists())
chk("工具只执行过一次", ran.count("write_file") == 1, ran)

# 模拟重启：同一份会话，新的 Agent，重新发 run
got2 = []
b = Agent(cfg, got2.append, session=session)
b.run()

chk("重开之后接上了（状态里说话了）",
    any(e["type"] == events.STATUS and "断点" in (e.get("text") or "")
        for e in got2),
    [e.get("text") for e in got2 if e["type"] == events.STATUS])
chk("接上之后真的跑完了",
    any(e["type"] == events.DONE for e in got2), [e["type"] for e in got2])
last_req = Mock.seen[-1]
chk("模型看到了上一次的工具结果（接着干，不是从零开始）",
    any(m.get("role") == "tool" and "resume.txt" in (m.get("content") or "")
        for m in last_req),
    [m.get("role") for m in last_req])
chk("write_file 没有被重放（还是只执行过一次）",
    ran.count("write_file") == 1, ran)
chk("会话里落了回答", session.messages[-1].get("role") in ("assistant", "note"),
    [m.get("role") for m in session.messages])
chk("接上的这一笔记进了会话（人和将来的自己都看得见）",
    any("断点" in (m.get("content") or "")
        for m in session.messages if m.get("role") == "note"),
    session.messages)
chk("跑完了账要销掉", journal.load(session.id) == {}, journal.load(session.id))
chk("接上之后自检照样核上一次写的东西",
    any(m.get("role") == "note" and "resume.txt" in (m.get("content") or "")
        for m in session.messages),
    [m.get("content") for m in session.messages if m.get("role") == "note"])

print("— 自动接有上限，接不动就别硬接 —")
sid2 = "test-resume-max"
journal.save(sid2, {"turn": [{"role": "tool", "content": "x"}], "answered": 1,
                    "user_text": "干活", "step": 1, "of": 8,
                    "resumes": journal.MAX_AUTO})
s2 = Session(sid2)
s2.messages = [{"role": "user", "content": "干活"}]
c = Agent(cfg, lambda e: None, session=s2)
chk("超过上限就不再自动接", c._pickup() == {}, c._pickup())
chk("不接就把账扔掉", journal.load(sid2) == {}, journal.load(sid2))

srv.shutdown()
tools.call = real_call
print(f"\n断点续跑测试 {ok}/{ok + bad}" + ("：通过" if bad == 0 else "：有失败"))
sys.exit(0 if bad == 0 else 1)
