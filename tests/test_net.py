"""HTTP 请求的回归测试：真起一个本地服务器，各种答复都过一遍。

要钉死的错：

  1. **协议放行太宽**——`file://` 能读本地文件，一旦放行，所有文件沙箱都绕过
  2. **4xx 当失败**——大部分 API 把错误原因写在 body 里，直接判失败等于丢掉唯一线索
  3. **二进制塞进对话**——把乱码当正文交给模型，它会一本正经总结出不存在的信息
  4. **没有上限**——一个视频流能把内存和上下文一起撑爆
  5. **编码只认 utf-8**——中文站还有一批 gbk，解不开就说「读不了」而不是乱码

全部跑在 127.0.0.1 的临时端口上，不联网、不碰外网。

跑法：venv\\Scripts\\python.exe tests\\test_net.py
"""
from __future__ import annotations

import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core import net                                  # noqa: E402
from core.tools import registry                       # noqa: E402

PASS = FAIL = 0

PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
    "0000000a49444154789c63000100000500010d0a2db40000000049454e44ae426082")


def ok(cond, what: str) -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {what}")
    else:
        FAIL += 1
        print(f"  FAIL  {what}")


def no_raise(fn, *a, **kw) -> str:
    try:
        fn(*a, **kw)
        return ""
    except Exception as e:                            # noqa: BLE001
        return f"{type(e).__name__}: {e}"


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):                        # 别往 stderr 刷日志
        pass

    def _send(self, code: int, body: bytes, ctype: str):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def do_GET(self):                                 # noqa: N802
        u = urlsplit(self.path)
        p = u.path
        if p == "/json":
            self._send(200, b'{"ok": true, "name": "\\u6d4b\\u8bd5"}', "application/json; charset=utf-8")
        elif p == "/text":
            self._send(200, "你好 world".encode("utf-8"), "text/plain; charset=utf-8")
        elif p == "/gbk":
            self._send(200, "中文编码".encode("gbk"), "text/plain")
        elif p == "/png":
            self._send(200, PNG, "image/png")
        elif p == "/bin":
            self._send(200, bytes(range(256)) * 4, "application/octet-stream")
        elif p == "/err":
            self._send(404, b'{"error": "no such thing"}', "application/json")
        elif p == "/slow":
            time.sleep(1.6)
            self._send(200, b"late", "text/plain")
        elif p == "/redirect":
            self.send_response(302)
            self.send_header("Location", "/json")
            self.end_headers()
        elif p == "/big":
            self._send(200, b"x" * (net.MAX_BODY + 2048), "text/plain")
        elif p == "/q":
            q = parse_qs(u.query)
            self._send(200, str(q).encode("utf-8"), "text/plain; charset=utf-8")
        elif p == "/hang":
            time.sleep(5)
            self._send(200, b"late", "text/plain")
        else:
            self._send(200, f"path={p}".encode(), "text/plain; charset=utf-8")

    def do_POST(self):                                # noqa: N802
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(n)
        ct = self.headers.get("Content-Type") or ""
        if self.path == "/echo":
            self._send(200, raw, ct or "application/json")
        else:
            self._send(200, f"ct={ct};len={len(raw)};body={raw.decode('utf-8', 'replace')}".encode(),
                       "text/plain; charset=utf-8")


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="net-"))
    old = registry.WORK_DIR
    registry.configure({"work_dir": str(tmp), "extra_roots": [], "access": "full"})

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{port}"

    # ---------------------------------------------------------- 1. 网址把关
    print("\n[1] 网址把关")
    ok("X=1" in net.build_url("http://a.com/p", {"X": 1}), "params 拼进网址")
    ok("?a=1&b=2" in net.build_url("http://a.com/p?a=1", {"b": 2}), "已有 ? 时用 & 接")
    ok("f=false" in net.build_url("http://a.com", {"f": False}), "布尔值写成 false 不是 False")
    ok("n=" in net.build_url("http://a.com", {"n": None}), "None 写成空串，不写 None")
    msg = no_raise(net.build_url, "file:///C:/Windows/win.ini", None)
    ok(msg != "" and "http" in msg, "file:// 直接拒绝（放行就等于绕过所有文件沙箱）")
    ok(no_raise(net.build_url, "ftp://a.com/x", None) != "", "ftp 也拒绝")
    ok(no_raise(net.build_url, "", None) != "", "空网址报错")
    ok(no_raise(net.build_url, "http://", None) != "", "没主机名报错")
    ok(no_raise(net.build_url, "127.0.0.1:8686/x", None) != "", "漏协议要报错")

    # ---------------------------------------------------------- 2. 请求体
    print("\n[2] 请求体")
    h = {}
    b = net.build_body(json_body={"a": 1}, headers=h)
    ok(b == b'{"a": 1}' and "application/json" in h.get("Content-Type", ""),
       "json_body 编成 JSON 并自动带 Content-Type")
    ok("中文".encode("utf-8") in net.build_body(json_body={"t": "中文"}, headers={}),
       "JSON 里的中文不转义成 \\u")
    h = {}
    b = net.build_body(form={"x": "1 2"}, headers=h)
    ok(b == b"x=1+2" and "x-www-form-urlencoded" in h.get("Content-Type", ""), "form 编成表单")
    h = {}
    ok(net.build_body(data="纯文本", headers=h) == "纯文本".encode(), "data 字符串转字节")
    ok("text/plain" in h.get("Content-Type", ""), "纯文本带 text/plain")
    h = {}
    net.build_body(json_body={"j": 1}, form={"f": 1}, headers=h)
    ok("application/json" in h.get("Content-Type", ""), "json_body 优先于 form")

    # ---------------------------------------------------------- 3. 类型判断
    print("\n[3] 内容类型")
    ok(net.is_text_type("text/html; charset=utf-8"), "text/* 算文本")
    ok(net.is_text_type("application/json"), "application/json 算文本")
    ok(net.is_text_type("application/vnd.api+json"), "+json 也算文本")
    ok(not net.is_text_type("image/png"), "image/png 不算文本")
    ok(not net.is_text_type(""), "没类型不算文本（宁可当二进制）")
    ok(net.charset_of("text/plain; charset=GBK") == "gbk", "charset 取出来并小写")
    ok(net.decode("中文".encode("gbk"), "text/plain")[0] == "中文", "gbk 能解开")
    ok(net.decode("中文".encode("utf-8"), "")[0] == "中文", "没写 charset 时用 utf-8")
    ok(net.decode(PNG, "image/png")[0] is None, "二进制解不成文本，返回 None")
    ok(net.ext_of("image/jpeg") == ".jpg", "MIME 对到扩展名")

    # ---------------------------------------------------------- 4. 真请求
    print("\n[4] 真发请求")
    r = net.request(f"{base}/json")
    ok(r["ok"] and r["status"] == 200, "200 拿到")
    ok("测试" in r["text"] or "\\u6d4b" in r["text"], "JSON 正文回来了")
    ok(r["elapsed"] >= 0, "记了耗时")

    r = net.request(f"{base}/text")
    ok(r["text"] == "你好 world", "text/plain 中文原样回来")

    r = net.request(f"{base}/gbk")
    ok(r["text"] == "中文编码", "没有 charset 的 gbk 也能解（不是乱码）")

    r = net.request(f"{base}/q", params={"k": "值", "n": 2})
    ok("'k': ['值']" in r["text"] and "'n': ['2']" in r["text"],
       "params 真到了服务器那边（中文参数也原样）")

    # ---------------------------------------------------------- 5. 二进制
    print("\n[5] 二进制")
    r = net.request(f"{base}/png")
    ok(r.get("binary") and r["attach"].startswith("[[attach:att://"), "图片存成附件，能回灌给模型")
    ok(not r["text"], "图片没被当正文塞进对话")

    r = net.request(f"{base}/bin")
    ok(r.get("binary") and not r["saved"], "别的二进制不自动存，只报类型大小")
    ok(r["ctype"].startswith("application/octet-stream"), "类型报对了")

    dest = tmp / "out" / "a.bin"
    r = net.request(f"{base}/bin", save_to=str(dest))
    ok(dest.exists() and dest.stat().st_size == 1024, "给了 save_to 就真存下来")
    ok(r["saved"] == str(dest), "返回里写着存到哪")

    msg = no_raise(net.request, f"{base}/bin", save_to="C:\\Windows\\evil.bin")
    ok(msg == "", "越界不抛异常（错误写在结果里）")
    r = net.request(f"{base}/bin", save_to="C:\\Windows\\evil.bin")
    ok(r["error"] and "越界" in r["error"], "往工作目录外存，直接拒绝")

    # ---------------------------------------------------------- 6. 发数据
    print("\n[6] 发数据")
    r = net.request(f"{base}/echo", method="POST", json_body={"名字": "张三", "n": 3})
    ok('"名字": "张三"' in r["text"], "POST 的 JSON 原样到了对面（中文没被转义）")

    r = net.request(f"{base}/form", method="POST", form={"a": "1 2"})
    ok("a=1+2" in r["text"], "表单编码对")

    r = net.request(f"{base}/echo", method="GET")
    ok(r["status"] == 200, "GET 不带体也正常")

    # ---------------------------------------------------------- 7. 错误与跳转
    print("\n[7] 4xx / 跳转 / 超时 / 连不上")
    r = net.request(f"{base}/err")
    ok(r["ok"] and r["status"] == 404, "404 也算「服务器答复了」")
    ok("no such thing" in r["text"], "404 的正文必须读出来（错误原因都在里面）")

    r = net.request(f"{base}/redirect")
    ok(r["status"] == 200 and r["final_url"].endswith("/json"), "跟了跳转，并记下最终地址")

    r = net.request(f"{base}/hang", timeout=1)
    ok(not r["ok"] and "等太久" in r["error"], "等超时要明说等太久，不是含糊失败")

    r = net.request("http://127.0.0.1:9/nothing", timeout=2)
    ok(not r["ok"] and "连不上" in r["error"], "端口没人听，说连不上")

    # ---------------------------------------------------------- 8. 上限
    print("\n[8] 上限")
    r = net.request(f"{base}/big")
    ok(r["truncated"], "超过 4MB 标成截断")
    ok(len(r["text"]) <= net.MAX_BODY, "交给模型的正文不超过上限")

    # ---------------------------------------------------------- 9. 工具层
    print("\n[9] 工具层说人话")
    from core.tools.builtin import net as net_tool
    txt = net_tool.http_request(url=f"{base}/json")
    ok("200" in txt and "application/json" in txt, "报告里有状态码和类型")
    txt = net_tool.http_request(url=f"{base}/png")
    ok("[[attach:att://" in txt, "图片在报告里给成附件标记")
    txt = net_tool.http_request(url="file:///C:/Windows/win.ini")
    ok("没发通" in txt and "http" in txt, "非法协议在报告里说清楚")
    txt = net_tool.http_request(url=f"{base}/bin")
    ok("二进制" in txt and "save_to" in txt, "二进制会提示怎么存")

    # ---------------------------------------------------------- 9b. 自动带 key
    print("\n[9b] 命中已登记服务自动带 key")
    from core import config
    real_load = config.load
    config.load = lambda: {"providers": {
        "loc": {"base_url": "http://127.0.0.1:8080/v1", "api_key": "sk-test-123"},
        "nokey": {"base_url": "http://127.0.0.1:9090/v1", "api_key": ""},
    }}
    try:
        h = net_tool._auth_headers("http://127.0.0.1:8080/v1/models", None)
        ok(h.get("Authorization") == "Bearer sk-test-123", "命中登记地址带上对应 key")
        h = net_tool._auth_headers("http://127.0.0.1:8080/v1", None)
        ok(h.get("Authorization") == "Bearer sk-test-123", "地址正好等于 base_url 也带")
        h = net_tool._auth_headers("http://evil.example.com/v1/models", None)
        ok("Authorization" not in h, "没登记的外网地址不带 key（不外泄）")
        h = net_tool._auth_headers("http://127.0.0.1:9090/v1/x", None)
        ok("Authorization" not in h, "provider 没存 key 不带空 Bearer")
        h = net_tool._auth_headers("http://127.0.0.1:8080/v1/x",
                                   {"Authorization": "Bearer manual"})
        ok(h["Authorization"] == "Bearer manual", "显式传的 Authorization 不被覆盖")
    finally:
        config.load = real_load

    srv.shutdown()
    print(f"\n{'=' * 46}\n  PASS {PASS}   FAIL {FAIL}\n{'=' * 46}")
    registry.configure({"work_dir": str(old)})
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
