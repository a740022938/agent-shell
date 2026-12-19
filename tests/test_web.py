"""联网搜索工具测试：不碰真网络，起一个假的 SearXNG 在本机回固定 JSON。"""
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, ".")

from core import searxng                                    # noqa: E402
import core.tools as tools                                  # noqa: E402

tools.load_builtin()

OK = 0
BAD = 0


def chk(name, cond, detail=""):
    global OK, BAD
    if cond:
        OK += 1
        print(f"  ok  {name}")
    else:
        BAD += 1
        print(f"  FAIL {name}  {detail}")


PAYLOAD = {
    "results": [
        {"title": "第一条", "url": "https://a.example/1",
         "content": "这是一段摘要" * 60, "engine": "duckduckgo"},
        {"title": "第二条", "url": "https://a.example/2", "content": "", "engine": "bing"},
    ] + [
        {"title": f"第{i}条", "url": f"https://a.example/{i}", "content": "x", "engine": "q"}
        for i in range(3, 13)
    ],
    "answers": ["直接答案就是这样"],
    "suggestions": [],
}


class Handler(BaseHTTPRequestHandler):
    mode = "ok"

    def log_message(self, *a):
        pass

    def _send(self, code, ctype, body: bytes):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = self.path.split("?")[0]

        # --- 下面几个路径给 fetch_page 用 ---
        if path == "/page":
            para = "第一段正文，讲的是一个具体的事实。" * 6
            para2 = "第二段正文，补充细节和数字。" * 6
            html = ("<html><head><meta charset='utf-8'><title>页面标题</title>"
                    "<style>.x{color:red}</style><script>var a=1;</script></head>"
                    "<body><nav>导航</nav><article><h1>小节</h1>"
                    f"<p>{para}</p><p>{para2}</p>"
                    "<pre>a  b\nc  d</pre></article></body></html>")
            self._send(200, "text/html; charset=utf-8", html.encode("utf-8"))
            return
        if path == "/txt":
            body = "纯文本内容，一二三。" * 12
            self._send(200, "text/plain; charset=utf-8", body.encode("utf-8"))
            return
        if path == "/img":
            self._send(200, "image/png", b"\x89PNG\r\n\x1a\n" + b"0" * 50)
            return
        if path == "/short":
            self._send(200, "text/html; charset=utf-8",
                       b"<html><body><script>app()</script></body></html>")
            return
        if path == "/big":
            para = "".join(f"第{i}句内容。" for i in range(1, 501))
            html = f"<html><head><title>长文</title></head><body><p>{para}</p></body></html>"
            self._send(200, "text/html; charset=utf-8", html.encode("utf-8"))
            return
        if path == "/missing":
            self._send(404, "text/plain", b"gone")
            return

        # --- 其余都当 SearXNG 的 /search ---
        if Handler.mode == "403":
            self._send(403, "text/plain", b"nope")
            return
        if Handler.mode == "notjson":
            self._send(200, "text/html", b"<html>hi</html>")
            return
        if Handler.mode == "empty":
            body = json.dumps({"results": [], "answers": []}).encode()
        else:
            body = json.dumps(PAYLOAD, ensure_ascii=False).encode()
        self._send(200, "application/json", body)


srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
port = srv.server_address[1]
threading.Thread(target=srv.serve_forever, daemon=True).start()
base = f"http://127.0.0.1:{port}"

cfg = {
    "work_dir": ".",
    "access": "standard",
    "web": {"searxng_url": base, "autostart": False, "max_results": 8, "show_engine": True},
}
tools.configure(cfg)

print("— 正常搜索 —")
out = tools.call("web_search", {"query": "测试关键词", "count": 8})
chk("标题行带条数", "搜索「测试关键词」：8 条结果" in out, out[:80])
chk("结果不超过 max_results", out.count("https://a.example/") == 8, out.count("https://a.example/"))
chk("摘要被截断到 260 字内", "…" in out and out.count("这是一段摘要") < 60, out.count("这是一段摘要"))
chk("带来源引擎", "（来源：duckduckgo）" in out)
chk("空摘要的行不留空行", "第二条\n   https://a.example/2\n" in out)

print("— 参数 —")
out = tools.call("web_search", {"query": "看", "count": 2})
chk("count=2 只要两条", out.count("https://a.example/") == 2, out.count("https://a.example/"))
out = tools.call("web_search", {"query": "看", "count": 999})
chk("count 超上限被夹住", out.count("https://a.example/") == 8, out.count("https://a.example/"))
out = tools.call("web_search", {"query": "看", "time_range": "week"})
chk("时间范围写进标题", "（week 内）" in out)
out = tools.call("web_search", {"query": "   "})
chk("空搜索词直接拒", "搜索词是空的" in out)

print("— 关掉来源显示 —")
cfg["web"]["show_engine"] = False
tools.configure(cfg)
out = tools.call("web_search", {"query": "看"})
chk("show_engine=false 时不写来源", "（来源：" not in out)
cfg["web"]["show_engine"] = True
tools.configure(cfg)

print("— 出错怎么说 —")
Handler.mode = "403"
out = tools.call("web_search", {"query": "看"})
chk("403 指向 settings 的 formats", "formats" in out and "json" in out, out)
Handler.mode = "notjson"
out = tools.call("web_search", {"query": "看"})
chk("非 JSON 也指向 formats", "不是 JSON" in out, out)
Handler.mode = "empty"
out = tools.call("web_search", {"query": "看"})
chk("没结果时给出下一步", "没搜到结果" in out and "time_range" in out, out)

cfg["web"]["searxng_url"] = "http://127.0.0.1:9"        # 这个端口肯定没人
tools.configure(cfg)
out = tools.call("web_search", {"query": "看"})
chk("连不上时说人话", "连不上本地搜索服务" in out and "searxng_url" in out, out)

print("— 读正文 —")
tools.configure(cfg)
out = tools.call("fetch_page", {"url": base + "/page"})
chk("标题带书名号", "《页面标题》" in out, out[:60])
chk("正文读到了", "第一段正文" in out and "第二段正文" in out)
chk("脚本和样式没混进来", "var a=1" not in out and "color:red" not in out)
chk("导航被跳过", "导航" not in out, out)
chk("pre 里的空格和换行保住了", "a  b\nc  d" in out, repr(out[-40:]))
chk("报了总字数", "正文共" in out)

out = tools.call("fetch_page", {"url": base + "/txt"})
chk("纯文本也能读", "纯文本内容" in out and "按纯文本读" in out, out[:80])

out = tools.call("fetch_page", {"url": base + "/big", "max_chars": 1000})
chk("超长正文被截断", "后面还有" in out and "offset 设成" in out, out[-90:])
chk("截断时给的是 1000 字左右", "这次给 1–" in out, out[:120])

out = tools.call("fetch_page", {"url": base + "/big", "max_chars": 1000, "offset": 1000})
chk("offset 能接着读", "这次给 1001–" in out, out[:120])

out = tools.call("fetch_page", {"url": base + "/short"})
chk("正文太少时说明是脚本渲染", "JS 渲染" in out, out)

out = tools.call("fetch_page", {"url": base + "/img"})
chk("图片链接不硬啃", "不是网页" in out, out)

out = tools.call("fetch_page", {"url": base + "/missing"})
chk("404 说人话", "HTTP 404" in out and "不存在" in out, out)

out = tools.call("fetch_page", {"url": "file:///C:/Windows/win.ini"})
chk("只认 http/https", "只支持 http/https" in out, out)

out = tools.call("fetch_page", {"url": ""})
chk("空链接直接拒", "链接是空的" in out, out)

out = tools.call("fetch_page", {"url": "http://127.0.0.1:9/x"})
chk("连不上时说人话（读正文）", "连不上" in out, out)

print("— 权限 —")
tools.configure({**cfg, "access": "read"})
chk("只读档也能用搜索", tools.REGISTRY["web_search"].blocked_reason() is None)
chk("只读档也能读正文", tools.REGISTRY["fetch_page"].blocked_reason() is None)
tools.configure({**cfg, "access": "standard", "tools": {"disabled": ["web_search"]}})
chk("被禁用的搜索会被挡", tools.REGISTRY["web_search"].blocked_reason() is not None)

print("— 看护 —")
tools.configure({**cfg, "web": {"searxng_url": "http://127.0.0.1:9", "autostart": False}})
r = searxng.ensure({"web": {"searxng_url": "http://127.0.0.1:9", "autostart": False}})
chk("autostart 关着就不动手", r["ok"] is False and r["started"] is False, r)
chk("拒绝时说明原因", "autostart" in r["why"], r["why"])
r = searxng.ensure({"web": {"searxng_url": base, "autostart": True}})
chk("已经在跑就只报 ok", r["ok"] is True and r["started"] is False, r)
chk("ping 能认出活的", searxng.ping({"web": {"searxng_url": base}}) is True)
chk("url() 去掉尾斜杠", searxng.url({"web": {"searxng_url": base + "/"}}) == base)

print(f"\n联网搜索测试 {OK}/{OK + BAD}: {'通过' if BAD == 0 else '有失败'}")
sys.exit(1 if BAD else 0)
