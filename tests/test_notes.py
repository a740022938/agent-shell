"""自检留痕 测试：note 存进会话、显示给人、**不回灌模型**。

第三段是真链路的：起一个假接口，让它写一个文件，看收尾后
会话里有没有多出一条 note，以及第二轮请求里有没有把 note 塞进去（不能塞）。
"""
import json
import os
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import config, events, tools, verify          # noqa: E402
from core import pending, memory as mem                  # noqa: E402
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


print("— 会话：note 能存、能来回、不抢标题 —")
s = Session()
s.add_user("帮我建个文件")
s.add_assistant("建好了")
s.add_note("自检通过 · x.txt 3 字，首行「abc」")
chk("存成了 note 角色", s.messages[-1]["role"] == "note", s.messages[-1])
chk("顺序是 用户→回答→证据",
    [m["role"] for m in s.messages] == ["user", "assistant", "note"],
    [m["role"] for m in s.messages])
chk("标题取的是用户那句，不是 note", s.title.startswith("帮我建个文件"), s.title)

back = Session.from_dict(json.loads(json.dumps(s.to_dict(), ensure_ascii=False)))
chk("存盘再读回来还在", back.messages[-1]["role"] == "note", back.messages)
chk("内容一字不差",
    back.messages[-1]["content"] == "自检通过 · x.txt 3 字，首行「abc」",
    back.messages[-1]["content"])

print("— 留档那句话：四种情况各说各的 —")
v = verify.check([], str(Path(tempfile.mkdtemp())))
t = verify.note_text(v)
chk("没落盘产物时不硬凑一句话", t == "", t)

d = Path(tempfile.mkdtemp())
(d / "x.txt").write_text("abc", encoding="utf-8")
v = verify.check([{"tool": "write_file", "path": "x.txt", "content": "abc"}], str(d))
t = verify.note_text(v)
chk("通过时以「自检通过」开头", t.startswith("自检通过"), t)
chk("带上字数和首行", "3 字" in t and "abc" in t, t)
chk("不再留 ✓ 符号（那是界面装饰）", "✓" not in t, t)

v2 = verify.check([{"tool": "write_file", "path": "x.txt", "content": "abc"},
                   {"tool": "run_shell", "path": "", "opaque": True},
                   {"tool": "run_shell", "path": "", "opaque": True}], str(d))
t2 = verify.note_text(v2)
chk("跑过命令要明说没法机核", "2 步跑命令" in t2 and "没法机核" in t2, t2)

v3 = verify.check([{"tool": "write_file", "path": "nope.txt", "content": "x"}], str(d))
t3 = verify.note_text(v3, exhausted=True)
chk("没过时直说没过", "自检没过" in t3, t3)
chk("没过时带上事实", "nope.txt" in t3, t3)
chk("补过仍不过要说清", "叫回来补过" in t3, t3)


print("— 真链路：写文件后收尾，note 进会话，但不进第二轮请求 —")


class Mock(BaseHTTPRequestHandler):
    seen = []                       # 每次请求的 messages，用来查有没有把 note 塞进去

    def log_message(self, *a):
        pass

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(n))
        Mock.seen.append(body.get("messages") or [])
        has_tool = any(m.get("role") == "tool" for m in body["messages"])

        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()

        def sse(delta):
            self.wfile.write(
                ("data: " + json.dumps({"choices": [{"delta": delta}]}) + "\n\n").encode())
            self.wfile.flush()

        if not has_tool:
            sse({"content": "我来写。"})
            sse({"tool_calls": [{"index": 0, "id": "c1", "type": "function",
                                 "function": {"name": "write_file",
                                              "arguments": '{"path":"note-e2e.txt","content":"说明"}'}}]})
        else:
            sse({"content": "写好了。"})
        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()


work = Path(tempfile.mkdtemp(prefix="note-"))
_mem_tmp = Path(tempfile.mkdtemp(prefix="note-mem-"))
pending.PATH = _mem_tmp / "pending.md"
mem.PATH = _mem_tmp / "memory.md"
srv = HTTPServer(("127.0.0.1", 18769), Mock)
threading.Thread(target=srv.serve_forever, daemon=True).start()

cfg = config.load()
cfg["provider"] = "mock"
cfg.setdefault("providers", {})["mock"] = {
    "label": "mock", "base_url": "http://127.0.0.1:18769/v1", "model": "mock",
    "api_key": "x", "temperature": 0.1, "request_timeout": 30,
}
cfg["max_steps"] = 4
cfg["work_dir"] = str(work)
tools.configure(cfg)
tools.load_all()

got = []
a = Agent(cfg, got.append)
a.add_user("建个 note-e2e.txt")
a.run()

notes = [m for m in a.session.messages if m.get("role") == "note"]
selfcheck = [n for n in notes if "自检通过" in n["content"]]
cand = [n for n in notes if "可沉淀候选" in n["content"]]
chk("跑完会话里留了自检 note", len(selfcheck) == 1, notes)
chk("自检 note 说自检通过", selfcheck and "自检通过" in selfcheck[0]["content"], notes)
chk("收口另留了一条沉淀候选 note", len(cand) == 1, notes)
chk("候选带上了本轮产物", cand and "note-e2e.txt" in cand[0]["content"], cand)
chk("候选 note 落在回答后面",
    a.session.messages[-1].get("role") == "note",
    [m.get("role") for m in a.session.messages])
chk("界面收到了 note 事件",
    any(e["type"] == events.NOTE and e.get("ok") for e in got),
    [e["type"] for e in got])
chk("结束原因里也带证据",
    any(e["type"] == events.DONE and "自检" in (e.get("reason") or "") for e in got),
    [e.get("reason") for e in got if e["type"] == events.DONE])
chk("DONE 事件带出沉淀候选",
    any(e["type"] == events.DONE and e.get("memory_candidates") for e in got),
    [e.get("memory_candidates") for e in got if e["type"] == events.DONE])
pend_rows = pending._read()
chk("收口候选进了待定候选账", any("note-e2e.txt" in r["text"] for r in pend_rows), pend_rows)

# 再发一轮：这一轮的请求里绝不能出现 role=note
a.add_user("再说一句")
a.run()

leaked = [m for req in Mock.seen for m in req if m.get("role") == "note"]
chk("note 一条都没漏进请求（不回灌模型）", not leaked, leaked)
chk("两轮都真的发了请求", len(Mock.seen) >= 3, len(Mock.seen))
sys_msgs = [m for req in Mock.seen for m in req if m.get("role") == "system"]
chk("第二轮 system 带上待定候选段",
    any("待定沉淀候选" in (m.get("content") or "") for m in sys_msgs),
    [m.get("content", "")[:40] for m in sys_msgs])

srv.shutdown()

print("— 历史重绘：重启之后那行证据还得画出来 —")
# 这段要 QApplication，所以放到最后；没装图形栈的环境直接跳过
try:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from ui.widgets.chat_view import ChatView, NoticeLine
    _app = QApplication.instance() or QApplication([])
    view = ChatView()
    view.resize(880, 620)
    view.show()
    view.render_history([
        {"role": "user", "content": "建个文件"},
        {"role": "assistant", "content": "已完成"},
        {"role": "note", "content": "自检通过 · 留痕.txt 4 字，首行「留痕成功」"},
    ])
    for _ in range(6):
        _app.processEvents()
    kinds = [type(view._v.itemAt(i).widget()).__name__
             for i in range(view._v.count())
             if view._v.itemAt(i).widget() is not None]
    chk("note 在历史里画成了一行提示", "NoticeLine" in kinds, kinds)
    chk("提示排在回答后面", kinds and kinds[-1] == "NoticeLine", kinds)
    note_w = [view._v.itemAt(i).widget() for i in range(view._v.count())
              if isinstance(view._v.itemAt(i).widget(), NoticeLine)][0]
    chk("提示行有高度（没被压平）", note_w.height() >= 16, note_w.height())
    chk("提示行真的可见", note_w.isVisible(), note_w.isVisible())
    # 这一条是最贵的教训：铺完历史后滚动要贴底，否则最后一条被顶在视口外
    sb = view.verticalScrollBar()
    chk("铺完历史贴着底（最后一条不被顶出去）",
        sb.value() >= sb.maximum() or sb.maximum() == 0,
        f"{sb.value()}/{sb.maximum()}")
except ImportError:
    print("  skip 没有 PySide6，跳过界面重绘这段")

print(f"\n自检留痕测试 {ok}/{ok + bad}" + ("：通过" if bad == 0 else "：有失败"))
sys.exit(0 if bad == 0 else 1)
