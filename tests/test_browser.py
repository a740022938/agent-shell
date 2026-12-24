"""浏览器 server 的离线自检：WS 帧协议 / 工具参数 / 页面逻辑（用假 CDP）/ MCP 协议。

不碰真浏览器——真机那条链路由 scripts/try_browser.py 负责。
"""
import base64
import hashlib
import json
import socket
import struct
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "mcp"))

import browser_server as bs                                  # noqa: E402

ok = fail = 0
fails = []


def chk(name, cond, detail=""):
    global ok, fail
    if cond:
        ok += 1
        print(f"  ok  {name}")
    else:
        fail += 1
        fails.append(name)
        print(f"  FAIL {name}  {detail}")


# ------------------------------------------------------------------ 假 WS 服务端

GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


def _recv_exact(conn, n):
    buf = b""
    while len(buf) < n:
        c = conn.recv(n - len(buf))
        if not c:
            raise ConnectionError("对端断了")
        buf += c
    return buf


def _read_frame(conn):
    b1, b2 = _recv_exact(conn, 2)
    op = b1 & 0x0F
    masked = b2 & 0x80
    ln = b2 & 0x7F
    if ln == 126:
        ln = struct.unpack("!H", _recv_exact(conn, 2))[0]
    elif ln == 127:
        ln = struct.unpack("!Q", _recv_exact(conn, 8))[0]
    mk = _recv_exact(conn, 4) if masked else b""
    data = _recv_exact(conn, ln) if ln else b""
    if masked and ln:
        data = bytes(a ^ mk[i % 4] for i, a in enumerate(data))
    return op, data


def _send_frame(conn, op, data: bytes):
    n = len(data)
    if n < 126:
        hdr = struct.pack("!BB", 0x80 | op, n)
    elif n < 65536:
        hdr = struct.pack("!BBH", 0x80 | op, 126, n)
    else:
        hdr = struct.pack("!BBQ", 0x80 | op, 127, n)
    conn.sendall(hdr + data)


class FakeWS(threading.Thread):
    """只干三件事：握手、回显文本、ping 一次看客户端会不会 pong。"""

    def __init__(self):
        super().__init__(daemon=True)
        self.sock = socket.socket()
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(1)
        self.port = self.sock.getsockname()[1]
        self.got_pong = threading.Event()
        self.big_ok = False
        self.done = threading.Event()

    def run(self):
        conn, _ = self.sock.accept()
        conn.settimeout(10)
        head = b""
        while b"\r\n\r\n" not in head:
            head += conn.recv(1024)
        key = ""
        for line in head.decode("latin-1").split("\r\n"):
            if line.lower().startswith("sec-websocket-key:"):
                key = line.split(":", 1)[1].strip()
        accept = base64.b64encode(hashlib.sha1((key + GUID).encode()).digest()).decode()
        conn.sendall(("HTTP/1.1 101 Switching Protocols\r\n"
                      "Upgrade: websocket\r\nConnection: Upgrade\r\n"
                      f"Sec-WebSocket-Accept: {accept}\r\n\r\n").encode())

        _send_frame(conn, 0x9, b"hi")            # ping，等客户端 pong
        try:
            while True:
                op, data = _read_frame(conn)
                if op == 0xA:
                    self.got_pong.set()
                    continue
                if op == 0x8:
                    break
                if op == 0x1:
                    txt = data.decode()
                    if txt == "hello":
                        _send_frame(conn, 0x1, b"echo:hello")
                    elif txt == "big":
                        _send_frame(conn, 0x1, json.dumps({"n": 1} ).encode())
                        _send_frame(conn, 0x1, ("x" * 200000).encode())
                        self.big_ok = True
        except Exception:                       # noqa: BLE001
            pass
        finally:
            conn.close()
            self.done.set()


print("— WebSocket 帧 —")
srv = FakeWS()
srv.start()
ws = bs.WS(f"ws://127.0.0.1:{srv.port}/devtools/page/x", timeout=5)
chk("握手成功", True)
ws.send("hello")
chk("收到回显", ws.recv() == "echo:hello")
chk("ping 自动回了 pong", srv.got_pong.wait(3))
ws.send("big")
m1 = ws.recv()
m2 = ws.recv()
chk("两帧都收到", m1 == '{"n": 1}')
chk("20 万字节也能过（127 长度分支）", len(m2) == 200000, len(m2))
ws.close()
chk("close 不抛异常", True)
time.sleep(0.2)

print("— 握手被拒 —")
bad = socket.socket()
bad.bind(("127.0.0.1", 0))
bad.listen(1)
bad_port = bad.getsockname()[1]


def _bad():
    c, _ = bad.accept()
    while b"\r\n\r\n" not in c.recv(1024) and True:
        pass
    c.sendall(b"HTTP/1.1 403 Forbidden\r\n\r\n")
    c.close()


threading.Thread(target=_bad, daemon=True).start()
try:
    bs.WS(f"ws://127.0.0.1:{bad_port}/", timeout=3)
    chk("非 101 会抛", False)
except bs.WSClosed:
    chk("非 101 会抛", True)
except Exception as e:                          # noqa: BLE001
    chk("非 101 会抛", False, type(e).__name__)
bad.close()

# ------------------------------------------------------------------ 假 CDP

class FakeCDP:
    url = None                              # 连的哪个标签（真实实现里记 ws url）

    def __init__(self, pages):
        self.pages = pages                      # {expr 关键词: 返回值}
        self.calls = []
        self.nav = []
        self.has_file_input = True

    def call(self, method, params=None, timeout=30):
        self.calls.append((method, params or {}))
        if method == "Page.navigate":
            self.nav.append((params or {}).get("url"))
            return {}
        if method == "Input.dispatchMouseEvent":
            return {}
        if method == "Page.captureScreenshot":
            return {"data": base64.b64encode(b"\x89PNG fakedata").decode()}
        if method == "DOM.getDocument":
            return {"root": {"nodeId": 1}}
        if method == "DOM.querySelector":
            return {"nodeId": 7 if self.has_file_input else 0}
        return {}

    def eval(self, expr, timeout=30, await_promise=False):
        for k, v in self.pages.items():
            if k in expr:
                return v
        return ""

    def close(self):
        pass


_shot_dir = Path("data/browser")     # 工具截图落盘的地方，清理时只删自己造的


class FakeState:
    profile = Path("data/browser-profile")   # 截图会落到它旁边的 browser\ 下

    def __init__(self, cdp, pages=None):
        self.cdp = cdp
        self._pages = list(pages or [])
        self.attached = []
        self.closed = []

    def ensure(self):
        return self.cdp

    def drop(self):
        self.cdp = None

    def pages(self):
        return list(self._pages)

    def page_of(self):
        for p in self._pages:
            if p.get("webSocketDebuggerUrl") == getattr(self.cdp, "url", None):
                return p
        return None

    def attach(self, page):
        self.attached.append(page)
        c = FakeCDP(page.get("_eval") or {})
        c.url = page.get("webSocketDebuggerUrl")
        self.cdp = c
        return c

    def close_page(self, page):
        self.closed.append(page)
        if page in self._pages:
            self._pages.remove(page)
        if page.get("webSocketDebuggerUrl") == getattr(self.cdp, "url", None):
            self.cdp = None


print("— 工具清单 —")
names = set(bs.TOOLS)
chk("十九个工具都在", names == {"open", "read", "links", "click", "fill", "shot",
                                "back", "js", "note_site", "site_notes",
                                "tabs", "switch_tab", "close_tab",
                                "download", "downloads", "upload",
                                "search", "follow_link", "fill_submit"}, names)
for n, t in bs.TOOLS.items():
    if not (t.get("fn") and t.get("desc") and t.get("schema")):
        chk(f"{n} 字段齐", False)
chk("每个工具字段齐", all(t.get("fn") and t.get("desc") and t["schema"] for t in bs.TOOLS.values()))
chk("schema 都是 object", all(t["schema"].get("type") == "object" for t in bs.TOOLS.values()))

req_bad = []
for n, t in bs.TOOLS.items():
    props = set((t["schema"].get("properties") or {}).keys())
    for r in t["schema"].get("required") or []:
        if r not in props:
            req_bad.append(f"{n}.{r}")
chk("required 都在 properties 里", not req_bad, req_bad)

print("— read 分页 —")
body = "字" * 1000
cdp = FakeCDP({"innerText": body})
bs.S = FakeState(cdp)
out = bs.t_read(max_chars=400, offset=0)
chk("按上限截断", len(out.split("\n…（")[0]) == 400)
chk("提示还能读多少", "还有 600 字" in out and "offset 设成 400" in out)
out2 = bs.t_read(max_chars=400, offset=400)
chk("第二段接得上", out2.startswith("字") and "600" not in out2)
out3 = bs.t_read(max_chars=400, offset=800)
chk("读到末尾会说明", "已经读到末尾" in out3)

cdp = FakeCDP({"innerText": ""})
bs.S = FakeState(cdp)
chk("空正文给提示", "还在加载" in bs.t_read())

print("— links —")
cdp = FakeCDP({"querySelectorAll('a[href]')": [
    ["首页", "https://a.com/"], ["新闻中心", "https://a.com/news"], ["", "https://a.com/x"]
]})
bs.S = FakeState(cdp)
out = bs.t_links(limit=10)
chk("列出行号", "1. 首页" in out and "2. 新闻中心" in out)
chk("没文字的标出来", "(无文字)" in out)
out = bs.t_links(limit=10, keyword="新闻")
chk("关键词能过滤", "新闻中心" in out and "首页" not in out)
cdp = FakeCDP({"querySelectorAll('a[href]')": []})
bs.S = FakeState(cdp)
chk("没链接说人话", "没找到链接" in bs.t_links())

print("— click —")


class SeqCDP(FakeCDP):
    """第一次返回原网址，之后返回新网址——模拟「点完跳走了」。"""

    def __init__(self, pages, jump_to="https://b.com/new"):
        super().__init__(pages)
        self.jump_to = jump_to
        self.href_hits = 0

    def eval(self, expr, timeout=30, await_promise=False):
        if "location.href" in expr:
            self.href_hits += 1
            if self.href_hits >= 2:
                return self.jump_to
        return super().eval(expr, timeout, await_promise)


# 1) 默认走 JS：按钮型
cdp = SeqCDP({
    "location.href": "https://a.com/",
    "const vis": {"tag": "BUTTON", "text": "登录", "href": "", "target": "", "mode": "click"},
    "document.title": "首页",
})
bs.S = FakeState(cdp)
out = bs.t_click(text="登录")
chk("点中了会报元素", "点了 <button>「登录」" in out)
chk("默认不算真实鼠标", "JS click" in out and "真实鼠标" not in out)
chk("默认不发鼠标事件", not any(c[0] == "Input.dispatchMouseEvent" for c in cdp.calls))
chk("跳走了会说地址变了", "b.com/new" in out)

# 2) 链接型：直接按 href 跳
cdp = SeqCDP({
    "location.href": "https://a.com/",
    "const vis": {"tag": "A", "text": "下一页", "href": "https://b.com/2",
                  "target": "", "mode": "href"},
    "document.title": "第二页",
}, jump_to="https://b.com/2")
bs.S = FakeState(cdp)
out = bs.t_click(text="下一页")
chk("链接标成按链接跳", "按链接直接跳" in out)
chk("带原链接", "https://b.com/2" in out)

# 3) real=True 才发真鼠标
cdp = SeqCDP({
    "location.href": "https://a.com/",
    "const vis": {"tag": "BUTTON", "text": "提交", "href": "", "target": "",
                  "x": 100, "y": 50, "w": 60, "h": 30},
    "document.title": "首页",
})
bs.S = FakeState(cdp)
out = bs.t_click(text="提交", real=True)
mouse_events = [c for c in cdp.calls if c[0] == "Input.dispatchMouseEvent"]
chk("real=True 会发鼠标事件", len(mouse_events) == 3, len(mouse_events))
chk("按下时 buttons=1", any(c[1].get("type") == "mousePressed" and c[1].get("buttons") == 1
                          for c in mouse_events))
chk("抬起时 buttons=0", any(c[1].get("type") == "mouseReleased" and c[1].get("buttons") == 0
                          for c in mouse_events))
chk("会先 bringToFront", any(c[0] == "Page.bringToFront" for c in cdp.calls))

# 4) 找不到 —— 现在会顺手截一张现场图回来
cdp = FakeCDP({"location.href": "https://a.com/", "const vis": None})
bs.S = FakeState(cdp)
_before = set(_shot_dir.glob("shot-*.png")) if _shot_dir.exists() else set()
out = bs.t_click(text="不存在的按钮")
chk("找不到会说清楚", isinstance(out, dict) and "没找到能点的" in out.get("text", ""),
    str(out)[:120])
chk("找不到时自动截现场给它看", isinstance(out, dict) and len(out.get("images") or []) == 1,
    str(out)[:120])
chk("现场图是 png", isinstance(out, dict) and out["images"][0]["mime"] == "image/png")
for f in (set(_shot_dir.glob("shot-*.png")) - _before):
    f.unlink()
chk("找不到时不乱发鼠标", not any(c[0] == "Input.dispatchMouseEvent" for c in cdp.calls))
chk("两个参数都不给会拒绝", "要给 selector 或 text" in bs.t_click())

print("— fill —")
cdp = FakeCDP({"document.querySelector": {"tag": "INPUT", "value": "PySide6"}})
bs.S = FakeState(cdp)
chk("填好了会回显", "现在是「PySide6」" in bs.t_fill(selector="#kw", value="PySide6"))
chk("没给定位会拒绝", "要告诉我填哪个输入框" in bs.t_fill(value="x"))
_before = set(_shot_dir.glob("shot-*.png")) if _shot_dir.exists() else set()
cdp = FakeCDP({"document.querySelector": None})
bs.S = FakeState(cdp)
_miss = bs.t_fill(selector="#nope", value="x")
chk("找不到输入框说人话", isinstance(_miss, dict) and "没找到输入框" in _miss.get("text", ""),
    str(_miss)[:120])
chk("填不进也带现场图", isinstance(_miss, dict) and len(_miss.get("images") or []) == 1)
for f in (set(_shot_dir.glob("shot-*.png")) - _before):
    f.unlink()

print("— 复合：search 直达 —")
cdp = FakeCDP({"document.readyState": "complete",
               "li.b_algo": [["猫咪指南", "https://a.com/cat", "讲猫的"],
                             ["狗狗百科", "https://a.com/dog", "讲狗的"]]})
bs.S = FakeState(cdp)
out = bs.t_search("猫")
chk("跳到 bing 搜索结果页", cdp.nav and "bing.com/search" in cdp.nav[0], cdp.nav)
chk("列出标题和链接", "猫咪指南" in out and "a.com/cat" in out, out)
chk("空关键词被拒", "要搜什么" in bs.t_search(""))

print("— 复合：follow_link 点链接 —")
cdp = SeqCDP({
    "location.href": "https://a.com/",
    "a[href]": [["新闻中心", "https://a.com/news"], ["首页", "https://a.com/"]],
    "const vis": {"tag": "A", "text": "新闻中心", "href": "https://a.com/news",
                  "target": "", "mode": "href"},
    "document.title": "新闻",
}, jump_to="https://a.com/news")
bs.S = FakeState(cdp)
out = bs.t_follow_link("新闻")
chk("单命中直接点开", "新闻中心" in out and "a.com/news" in out, out)

cdp = FakeCDP({"a[href]": [["百度地图", "https://map.baidu.com/"],
                           ["百度百科", "https://baike.baidu.com/"]]})
bs.S = FakeState(cdp)
out = bs.t_follow_link("百度")
chk("多命中先列候选不瞎点", "多条" in out and "百度地图" in out and "百度百科" in out, out)

_real_snap, bs._snap = bs._snap, lambda full_page=False, show=True, note="", cdp=None: note
cdp = FakeCDP({"a[href]": []})
bs.S = FakeState(cdp)
out = bs.t_follow_link("不存在")
chk("无命中带现场说明", "没找到" in out, out)
bs._snap = _real_snap

print("— 复合：fill_submit 填表并提交 —")
cdp = FakeCDP({"HTMLInputElement": {"tag": "INPUT", "value": "hello"},
               "getBoundingClientRect": {"tag": "BUTTON", "text": "登录", "href": "",
                             "target": "", "mode": "click"},
               "location.href": "https://a.com/", "document.title": "登录后"})
bs.S = FakeState(cdp)
out = bs.t_fill_submit(selector="#kw", value="hello", submit_text="登录")
chk("先填再点提交", "填好了" in out and "登录" in out, out)

cdp2 = FakeCDP({"HTMLInputElement": {"tag": "INPUT", "value": "y"}})
bs.S = FakeState(cdp2)
out2 = bs.t_fill_submit(selector="#kw", value="y")
chk("不给提交按钮就只填不提交", "没指定提交按钮" in out2, out2)
chk("空 value 被拒", "value" in bs.t_fill_submit(selector="#k"))

print("— verify 主动验 —")
cdp = FakeCDP({"document.querySelector": {"tag": "INPUT", "value": "x"},
               "document.title": "填完了"})
bs.S = FakeState(cdp)
_before = set(_shot_dir.glob("shot-*.png")) if _shot_dir.exists() else set()
_ok = bs.t_fill(selector="#kw", value="x", verify=True)
chk("fill verify=true 会带图", isinstance(_ok, dict) and len(_ok.get("images") or []) == 1,
    str(_ok)[:120])
chk("带图时也保留回显", isinstance(_ok, dict) and "填好了" in _ok.get("text", ""))
for f in (set(_shot_dir.glob("shot-*.png")) - _before):
    f.unlink()

print("— open —")
cdp = FakeCDP({"document.readyState": "complete", "document.title": "百度一下",
               "location.href": "https://www.baidu.com/", "innerText": "正文内容" * 10})
bs.S = FakeState(cdp)
out = bs.t_open("www.baidu.com")
chk("没写协议自动补 https", cdp.nav and cdp.nav[0] == "https://www.baidu.com")
chk("回标题和地址", "标题：百度一下" in out and "https://www.baidu.com/" in out)
out = bs.t_open()
chk("不传 url 就报当前页", "当前页：百度一下" in out)

print("— 站点笔记（接进浏览器工具）—")
import tempfile                                            # noqa: E402
_notes = Path(tempfile.mkdtemp(prefix="sites-b-"))
bs.sites.root = lambda: _notes          # 别往真 data/sites 里写测试数据

cdp = FakeCDP({"document.readyState": "complete", "document.title": "百度一下",
               "location.href": "https://www.baidu.com/", "innerText": "正文内容" * 10})
bs.S = FakeState(cdp)
bs.sites.add("www.baidu.com", "搜索框", "#kw", "placeholder 是「百度一下」")
out = bs.t_open("www.baidu.com")
chk("打开时自动带上该站笔记", "记过 1 条" in out and "#kw" in out, out[-200:])
chk("笔记接在正文后面不是顶掉正文", "正文内容" in out, out[:160])

cdp = FakeCDP({"location.href": "https://www.baidu.com/", "location.host": "www.baidu.com"})
bs.S = FakeState(cdp)
_w = bs.t_note_site(key="搜索按钮", selector="#su", tip="文字也叫「百度一下」")
chk("能记一条到当前站点", "记下了" in _w and "#su" in _w, _w)
chk("真写进了文件",
    any(n["key"] == "搜索按钮" for n in bs.sites.notes_of("www.baidu.com")))
chk("同 key 再记是改", "现在有 2 条" in bs.t_note_site(key="搜索框", selector="#new-kw")
    and bs.sites.notes_of("www.baidu.com")[0]["selector"] == "#new-kw"
    or any(n["selector"] == "#new-kw" for n in bs.sites.notes_of("www.baidu.com")))

_see = bs.t_site_notes()
chk("site_notes 列当前站点", "#new-kw" in _see and "搜索按钮" in _see, _see)
chk("site_notes all 列站点", "www.baidu.com" in bs.t_site_notes(host="all"))
chk("没笔站点说人话", "还没有笔记" in bs.t_site_notes(host="nothing.example"))
chk("缺 key 会拒绝", "要告诉我这是什么东西" in bs.t_note_site(selector="#x"))

# 泛选择器要当场提醒，并把更好的候选摆出来给它抄
_real_hint = bs._selector_hint
bs._selector_hint = lambda s: (5, ["#model-input", ".btn-primary"])
cdp = FakeCDP({"location.href": "https://www.baidu.com/", "location.host": "www.baidu.com"})
bs.S = FakeState(cdp)
_w = bs.t_note_site(key="泛的", selector="div")
chk("匹配到多个会提醒", "匹配到 5 个" in _w, _w)
chk("顺带给候选选择器", "#model-input" in _w, _w)
bs._selector_hint = lambda s: (0, [])
_w = bs.t_note_site(key="空的", selector="#不存在")
chk("一个都匹配不上也会说", "一个都匹配不上" in _w, _w)
bs._selector_hint = lambda s: (1, [])
_w = bs.t_note_site(key="准的", selector="#unique")
chk("唯一的就不啰嗦", "⚠" not in _w, _w)
bs._selector_hint = lambda s: (9, ["#a"])
chk("记别的站点时不验当前页",
    "⚠" not in bs.t_note_site(key="x", selector="#y", host="other.com"))
bs._selector_hint = _real_hint

print("— shot —")
cdp = FakeCDP({})
bs.S = FakeState(cdp)


class _St:
    profile = Path("data/browser-profile")


# 只收自己造的文件：用户真机截的图也在这个目录，不能一并扫掉
_before_shot = set(_shot_dir.glob("shot-*.png")) if _shot_dir.exists() else set()
bs.S = FakeState(cdp)
bs.S.profile = Path("data/browser-profile")
out = bs.t_shot()
chk("截图存下来了", isinstance(out, dict) and "截图已存" in out.get("text", ""), str(out)[:120])
p = Path(out["text"].split("：")[1].split("（")[0])
chk("文件真存在", p.exists(), p)
imgs = out.get("images") or []
chk("默认把图一起回传", len(imgs) == 1, imgs)
chk("回传的是 png", bool(imgs) and imgs[0]["mime"] == "image/png" and imgs[0]["data"])
quiet = bs.t_shot(show=False)
chk("show=false 只给路径", isinstance(quiet, str) and "截图已存" in quiet, str(quiet)[:120])
chk("show=false 说清没回传", "没把图回传" in quiet)
for f in {p, Path(quiet.split("：")[1].split("（")[0])}:
    if f.exists():
        f.unlink()

print("— MCP 协议 —")
sent = []
bs.send = lambda obj: sent.append(obj)


def last():
    return sent[-1]


bs.handle({"jsonrpc": "2.0", "id": 1, "method": "initialize"})
chk("initialize 回协议版本", last()["result"]["protocolVersion"] == bs.PROTOCOL)
chk("serverInfo 有名字", last()["result"]["serverInfo"]["name"] == "browser")

bs.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
tools = last()["result"]["tools"]
chk("tools/list 十九个", len(tools) == 19, len(tools))
chk("带 inputSchema", all(t.get("inputSchema") for t in tools))

bs.handle({"jsonrpc": "2.0", "id": 3, "method": "tools/call",
           "params": {"name": "read", "arguments": {"max_chars": 50}}})
chk("tools/call 能走通", "content" in last()["result"])

bs.handle({"jsonrpc": "2.0", "id": 4, "method": "tools/call",
           "params": {"name": "nope", "arguments": {}}})
chk("未知工具标 isError", last()["result"].get("isError") is True)

bs.handle({"jsonrpc": "2.0", "id": 5, "method": "notifications/initialized"})
chk("通知不回复", len(sent) == 4 or last().get("id") != 5)

bs.handle({"jsonrpc": "2.0", "id": 6, "method": "tools/call",
           "params": {"name": "fill", "arguments": {"selector": "#a", "wrong": 1}}})
chk("参数给错算工具错误", last()["result"].get("isError") is True)

bs.S = FakeState(FakeCDP({}))
bs.S.profile = Path("data/browser-profile")
bs.handle({"jsonrpc": "2.0", "id": 8, "method": "tools/call",
           "params": {"name": "shot", "arguments": {}}})
cont = last()["result"]["content"]
chk("shot 回文本 + 图两条 content", len(cont) == 2 and cont[0]["type"] == "text"
    and cont[1]["type"] == "image", [c.get("type") for c in cont])
chk("图带 mimeType 和 base64", cont[1].get("mimeType") == "image/png" and cont[1].get("data"))
for f in (set(_shot_dir.glob("shot-*.png")) - _before_shot):
    f.unlink()


class _BoomCDP(FakeCDP):
    def eval(self, expr, timeout=30, await_promise=False):
        raise bs.CDPError("页面崩了")


bs.S = FakeState(_BoomCDP({}))
bs.handle({"jsonrpc": "2.0", "id": 7, "method": "tools/call",
           "params": {"name": "read", "arguments": {}}})
chk("页面出错也回一条错误而不是崩掉", last()["result"].get("isError") is True)
chk("错误里带原因", "页面崩了" in last()["result"]["content"][0]["text"])

print("— 名字和权限（走 mcp.Manager）—")
import core.mcp as mcp                                       # noqa: E402
import core.tools as ctools                                  # noqa: E402

reg = {}
w = mcp.wire_name("browser", "click")
chk("工具名清洗正常", w == "mcp__browser__click", w)
chk("长名字会截断", len(mcp.wire_name("s", "x" * 100)) <= 64)

# 用假 server 对象喂 Manager._register，验 tool_modes 提权
class _Srv:
    def __init__(self, tools):
        self.tools = tools
        self.timeout = None

    def call(self, name, args):
        return "ok", False, []


class _Reg:
    def __init__(self):
        self.items = {}

    def register_remote(self, name, description, parameters, func, mode="read",
                        group="mcp", meta=None, timeout=None):
        self.items[name] = {"mode": mode, "meta": meta, "group": group,
                             "timeout": timeout}


r = _Reg()
m = mcp.Manager()
m._register("browser", _Srv([{"name": "open", "description": "a"},
                             {"name": "click", "description": "b"},
                             {"name": "js", "description": "c"}]),
            {"mode": "read", "tool_modes": {"click": "write", "js": "exec"}}, r)
chk("默认沿用 server 的 read", r.items["mcp__browser__open"]["mode"] == "read")
chk("click 被提到 write", r.items["mcp__browser__click"]["mode"] == "write")
chk("js 被提到 exec", r.items["mcp__browser__js"]["mode"] == "exec")

r2 = _Reg()
m._register("plain", _Srv([{"name": "a", "description": "x"}]), {"mode": "read"}, r2)
chk("没配 tool_modes 就都跟 server 一样", r2.items["mcp__plain__a"]["mode"] == "read")

print("— 标签 —")
P1 = {"id": "a1", "webSocketDebuggerUrl": "ws://1", "title": "设备参数", "url": "http://127.0.0.1:18899/x.html"}
P2 = {"id": "a2", "webSocketDebuggerUrl": "ws://2", "title": "百度一下", "url": "https://www.baidu.com/"}
P3 = {"id": "a3", "webSocketDebuggerUrl": "ws://3", "title": "", "url": "https://example.com/a"}

st = FakeState(FakeCDP({}), [P1, P2])
st.cdp.url = "ws://1"                     # 假装当前连在第一个上
bs.S = st
out = bs.t_tabs()
chk("列标签带编号", "共 2 个标签" in out and "1. 设备参数" in out and "2. 百度一下" in out, out)
chk("标出当前那个", out.count("▶ 当前") == 1 and "设备参数" in out.split("▶ 当前")[0], out)

chk("没标题就用网址兜底", "example.com/a" in bs._tab_label(P3, 3), bs._tab_label(P3, 3))

st0 = FakeState(FakeCDP({}), [])
bs.S = st0
chk("空浏览器列表不炸", "没有打开的网页标签" in bs.t_tabs(), bs.t_tabs())

# _pick_tab：挑错页比报错更糟，所以要求挑得准
ps = [P1, P2, P3]
chk("按编号挑", bs._pick_tab(ps, "2")[0] is P2)
chk("编号带 # 也行", bs._pick_tab(ps, "#3")[0] is P3)
chk("编号越界要报错", bs._pick_tab(ps, "9")[0] is None)
chk("越界说清一共几个", "一共 3 个" in bs._pick_tab(ps, "9")[1])
chk("按标题关键词挑", bs._pick_tab(ps, "百度")[0] is P2)
chk("按网址关键词挑", bs._pick_tab(ps, "example")[0] is P3)
chk("关键词大小写不敏感", bs._pick_tab(ps, "BAIDU")[0] is P2)
chk("挑不到要说挑不到", "没有标题或网址含" in bs._pick_tab(ps, "知乎")[1])
chk("给空串要提示看 tabs", "先调 tabs" in bs._pick_tab(ps, "  ")[1])
chk("多个命中就拒绝猜", bs._pick_tab([P1, P2, {"id": "b", "webSocketDebuggerUrl": "ws://b",
                                            "title": "百度地图", "url": "https://map.baidu.com/"}], "百度")[0] is None)
chk("多个命中把候选列出来",
    "百度地图" in bs._pick_tab([P2, {"id": "b", "webSocketDebuggerUrl": "ws://b",
                                    "title": "百度地图", "url": "https://map.baidu.com/"}], "百度")[1])
chk("同一页面开了两份就不为难", bs._pick_tab([P2, dict(P2, id="c", webSocketDebuggerUrl="ws://c")],
                                        "百度")[0] is P2)
chk("标签带短 id 便于区分", "[a1]" in bs._tab_label(P1, 1), bs._tab_label(P1, 1))

print("— 切标签 —")
P2e = dict(P2, _eval={"title": "百度一下", "href": "https://www.baidu.com/",
                      "innerText": "百度搜索框在这里"})
st = FakeState(FakeCDP({}), [P1, P2e])
st.cdp.url = "ws://1"
bs.S = st
out = bs.t_switch_tab("2")
chk("切过去连的是那个标签", st.attached and st.attached[0] is P2e)
chk("切完告诉你是什么页", "切到「百度一下」" in out and "baidu.com" in out, out)
chk("顺带正文一眼", "百度搜索框在这里" in out, out)
bs.t_switch_tab("设备参数")            # 先切回第一个
chk("已经在那个标签上就别白切", "已经" in bs.t_switch_tab("设备参数"))
chk("切不过去就报错", "没有标题或网址含" in bs.t_switch_tab("新浪"))

st = FakeState(FakeCDP({}), [P1, P2])
st.cdp.url = "ws://1"
bs.S = st
chk("切失败不静默改状态", "没有" in bs.t_switch_tab("知乎") and st.attached == [])

print("— 关标签 —")
st = FakeState(FakeCDP({}), [P1, P2])
st.cdp.url = "ws://1"
bs.S = st
out = bs.t_close_tab("2")
chk("关掉了那个", st.closed and st.closed[0] is P2)
chk("回报还剩几个", "还剩 1 个" in out, out)

st = FakeState(FakeCDP({}), [P1])
st.cdp.url = "ws://1"
bs.S = st
chk("最后一个不让关", "只剩这一个" in bs.t_close_tab("1") and st.closed == [])

st = FakeState(FakeCDP({}), [P1, P2])
st.cdp.url = "ws://1"
bs.S = st
out = bs.t_close_tab("设备参数")            # 关掉自己
chk("关掉自己就断开连接", st.cdp is None)
chk("关完要说现在在哪页", "还剩 1 个" in out, out)

print("— open(new_tab) 直接连新页 —")
Pnew = {"id": "n1", "webSocketDebuggerUrl": "ws://n",
        "_eval": {"title": "新页面", "href": "http://127.0.0.1:18899/y.html", "innerText": "新页正文"}}
st = FakeState(FakeCDP({}), [P1])
st.cdp.url = "ws://1"
st.new_page = lambda url="": Pnew
bs.S = st
_real_wait, bs._wait_ready = bs._wait_ready, lambda c, t=8.0: "complete"
_real_sleep, bs.time.sleep = bs.time.sleep, lambda s: None
_real_render, bs.sites.render = bs.sites.render, lambda h: ""
out = bs.t_open("http://127.0.0.1:18899/y.html", new_tab=True)
chk("新标签直接就位", st.attached and st.attached[0] is Pnew, st.attached)
chk("开完在新页上", "新页面" in out, out)
bs._wait_ready, bs.time.sleep, bs.sites.render = _real_wait, _real_sleep, _real_render

print("— 下载 —")
import tempfile, shutil                                     # noqa: E402
from pathlib import Path as _P                              # noqa: E402

tmpdl = _P(tempfile.mkdtemp(prefix="dl-"))
_st = FakeState(FakeCDP({}), [])
_st.downloads = tmpdl
_st._dl_ok = True
bs.S = _st

chk("空目录不炸", "还是空的" in bs.t_downloads(), bs.t_downloads())

# 下完的文件才认；.crdownload 是半截，不能当成品
(tmpdl / "ok.csv").write_bytes(b"a,b\n1,2\n")
(tmpdl / "half.csv.crdownload").write_bytes(b"xx")
got = bs._dl_files(0)
chk("半截文件不算数", [f.name for f, _ in got] == ["ok.csv"], [f.name for f, _ in got])
chk("列出时带大小", "8 B" in bs.t_downloads(), bs.t_downloads())
chk("大小说人话", bs._human_size(1536) == "1.5 KB" and bs._human_size(900) == "900 B",
    (bs._human_size(1536), bs._human_size(900)))

# 点下载：JS_ACTIVATE 的返回就是"点到了什么"。key 取它源码里独有的一段，
# 不能写 "JS_ACTIVATE" —— 真正的表达式里是脚本体，不含这个常量名
ACT_KEY = "label,li,span,div"
c = FakeCDP({ACT_KEY: {"tag": "a", "text": "下载", "mode": "js"}})
st = FakeState(c, [])
st.downloads = tmpdl
st._dl_ok = True
bs.S = st
_real_waitdl = bs._wait_dl
bs._wait_dl = lambda t0, wait: (tmpdl / "ok.csv", 4)
out = bs.t_download(text="下载")
chk("下载完报文件名和路径", "下载好了：ok.csv" in out and str(tmpdl) in out, out)
chk("小文本文件带开头", "--- 开头 ---" in out and "1,2" in out, out)
bs._wait_dl = _real_waitdl

c = FakeCDP({ACT_KEY: {"tag": "a", "text": "下载", "mode": "js"}})
st = FakeState(c, [])
st.downloads = tmpdl
st._dl_ok = True
bs.S = st
bs._wait_dl = lambda t0, wait: None
out = bs.t_download(text="下载", wait=5)
chk("没下来就说没下来", "没看到文件落盘" in out, out)
chk("并给出三种可能", "开了新标签" in out and "看现场" in out, out)
out = bs.t_download()
chk("什么都不给就拒绝", "点哪个" in out, out)
bs._wait_dl = _real_waitdl

c = FakeCDP({})                            # 页面上找不到这东西
st = FakeState(c, [])
st.downloads = tmpdl
st._dl_ok = True
bs.S = st
_real_snap, bs._snap = bs._snap, lambda full_page=False, show=True, note="", cdp=None: note
out = bs.t_download(text="不存在")
chk("找不到就带现场图说明", "没找到要点的" in out, out)
bs._snap = _real_snap

print("— 上传 —")
src = tmpdl / "up.txt"
src.write_text("hello", encoding="utf-8")
c = FakeCDP({})
st = FakeState(c, [])
st.downloads = tmpdl
bs.S = st
out = bs.t_upload(selector="input[type=file]", files=str(src))
chk("上传报塞了几个", "up.txt" in out and "1 个" in out, out)
sets = [p for m, p in c.calls if m == "DOM.setFileInputFiles"]
chk("先清空再塞", len(sets) == 2 and sets[0]["files"] == [] and sets[1]["files"] == [str(src)], sets)
chk("塞的是绝对路径", sets and all(str(src) in f for f in sets[-1]["files"]))
chk("提示还要点提交", "上传 / 提交" in out, out)

c = FakeCDP({})
st = FakeState(c, [])
st.downloads = tmpdl
bs.S = st
bs.t_upload(selector="#f", files=str(src), append=True)
sets = [p for m, p in c.calls if m == "DOM.setFileInputFiles"]
chk("append 时不先清空", len(sets) == 1, sets)

c = FakeCDP({})
c.has_file_input = False
st = FakeState(c, [])
st.downloads = tmpdl
bs.S = st
_real_snap, bs._snap = bs._snap, lambda full_page=False, show=True, note="", cdp=None: note
out = bs.t_upload(selector="#nope", files=str(src))
chk("找不到上传框说清楚", "没有匹配" in out, out)
bs._snap = _real_snap

chk("文件不存在就拒", "不存在" in bs.t_upload(selector="#f", files=str(tmpdl / "nope.txt")))
chk("不给选择器就拒", "哪个 input" in bs.t_upload(files=str(src)))
chk("不给文件就拒", "要给 files" in bs.t_upload(selector="#f"))

src2 = tmpdl / "two.txt"
src2.write_text("x", encoding="utf-8")
c = FakeCDP({})
st = FakeState(c, [])
st.downloads = tmpdl
bs.S = st
out = bs.t_upload(selector="#f", files=f"{src};{src2}")
chk("分号分隔多文件", "2 个" in out, out)

shutil.rmtree(tmpdl, ignore_errors=True)

print()
print(f"浏览器 server 测试 {ok}/{ok + fail}" + ("" if not fail else f"，失败：{fails}"))
sys.exit(0 if not fail else 1)
