"""局域网手机接入服务：标准库 HTTP + SSE，token 鉴权。

不引第三方 Web 框架：`http.server.ThreadingHTTPServer` 足够一个单会话手机端。
路由：
  GET  /              手机对话页（内嵌 HTML）
  GET  /events        SSE 长连接，回流内核事件
  GET  /api/state     空闲/忙碌 + 会话历史
  GET  /qr            二维码 PNG（软导入 qrcode，缺库回 404）
  POST /api/chat      发消息
  POST /api/approval  审批回送（允许/拒绝）
  POST /api/answer    提问选项回送
  POST /api/grant     目录授权回送

鉴权：token 走 query `?token=` 或请求头 `X-Token`；局域网内只防随手连，
真要暴露公网必须再加白名单/HTTPS（第二阶段的事，先不做）。
"""
from __future__ import annotations

import json
import secrets
import sys
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from core.phone import netutil, page
from core.phone.remote import RemoteAgent

MAX_BODY = 64 * 1024


class _PhoneHTTPServer(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):
        # 手机/浏览器断开长连接属正常，重置/管道破裂不往 stderr 刷 traceback。
        exc = sys.exc_info()[1]
        if isinstance(exc, (ConnectionResetError, BrokenPipeError)):
            return
        super().handle_error(request, client_address)


class PhoneServer:
    """持有一个远程会话 Agent，起后台 HTTP 线程。"""

    def __init__(self, cfg: dict):
        self.cfg = cfg
        phone_cfg = cfg.get("phone") or {}
        self.host = str(phone_cfg.get("host") or "0.0.0.0")
        self.port = int(phone_cfg.get("port") or 8765)
        self.token = str(phone_cfg.get("token") or secrets.token_hex(8))
        self.remote = RemoteAgent(cfg)
        self._httpd: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    # ── 生命周期 ──────────────────────────────────────────────

    def start(self) -> None:
        from core.tools import configure, load_all
        configure(self.cfg)
        load_all()
        self._httpd = _PhoneHTTPServer((self.host, self.port), _Handler)
        self._httpd.phone = self  # type: ignore[attr-defined]
        self._thread = threading.Thread(
            target=self._httpd.serve_forever, daemon=True, name="phone-http")
        self._thread.start()

    def stop(self) -> None:
        if self._httpd:
            self._httpd.shutdown()
            self._httpd.server_close()

    # ── 地址 ──────────────────────────────────────────────────

    def base_url(self) -> str:
        return f"http://{netutil.lan_ip()}:{self.port}"

    def page_url(self) -> str:
        return f"{self.base_url()}/?token={self.token}"


class _Handler(BaseHTTPRequestHandler):
    server: ThreadingHTTPServer

    # ── 基础应答 ──────────────────────────────────────────────

    def _phone(self) -> PhoneServer:
        return self.server.phone  # type: ignore[attr-defined]

    def _authorized(self) -> bool:
        q = urllib.parse.urlparse(self.path).query
        tok = urllib.parse.parse_qs(q).get("token", [""])[0]
        if not tok:
            tok = self.headers.get("X-Token", "")
        return secrets.compare_digest(tok, self._phone().token)

    def _send(self, status: int, body: bytes, ctype: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _html(self, body: str) -> None:
        self._send(200, body.encode("utf-8"), "text/html; charset=utf-8")

    def _json(self, obj: dict, status: int = 200) -> None:
        self._send(status, json.dumps(obj, ensure_ascii=False).encode("utf-8"),
                   "application/json; charset=utf-8")

    def _read_json(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0 or length > MAX_BODY:
            return {}
        raw = self.rfile.read(length)
        try:
            return json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return {}

    def log_message(self, fmt, *args):  # 压掉默认控制台噪音
        pass

    # ── GET ─────────────────────────────────────────────────

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        if not self._authorized():
            self._json({"error": "unauthorized"}, 401)
            return
        path = parsed.path
        if path in ("/", "/index.html"):
            self._html(page.PAGE)
        elif path == "/events":
            self._sse()
        elif path == "/api/state":
            r = self._phone().remote
            self._json({"busy": r.busy, "history": r.history()})
        elif path == "/qr":
            self._qr()
        else:
            self._json({"error": "not found"}, 404)

    def _sse(self) -> None:
        remote = self._phone().remote
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "keep-alive")
        self.end_headers()

        gone = threading.Event()

        def push(ev: dict) -> None:
            try:
                self.wfile.write(
                    f"data: {json.dumps(ev, ensure_ascii=False)}\n\n".encode("utf-8"))
                self.wfile.flush()
            except OSError:
                gone.set()

        # 先回填历史，再订阅后续事件
        for ev in remote.events_history():
            push(ev)
        remote.subscribe(push)
        try:
            # 15s 一次心跳探活：空闲断连最迟一个周期内被感知，线程不长期泄漏。
            while not gone.is_set():
                if gone.wait(15):
                    break
                try:
                    self.wfile.write(b": ping\n\n")
                    self.wfile.flush()
                except OSError:
                    gone.set()
        finally:
            remote.unsubscribe(push)

    def _qr(self) -> None:
        png = netutil.qr_png_bytes(self._phone().page_url())
        if png is None:
            self._json({"error": "qrcode 库未安装"}, 404)
            return
        self._send(200, png, "image/png")

    # ── POST ─────────────────────────────────────────────────

    def do_POST(self) -> None:
        if not self._authorized():
            self._json({"error": "unauthorized"}, 401)
            return
        body = self._read_json()
        path = urllib.parse.urlparse(self.path).path
        remote = self._phone().remote

        if path == "/api/chat":
            try:
                remote.send(str(body.get("text", "")))
                self._json({"ok": True})
            except ValueError as e:
                self._json({"ok": False, "error": str(e)}, 400)
            except RuntimeError as e:
                self._json({"ok": False, "error": str(e)}, 409)
            return

        if path == "/api/approval":
            remote.resolve_approval(str(body.get("call_id", "")), bool(body.get("allow")))
            self._json({"ok": True})
            return
        if path == "/api/answer":
            remote.resolve_answer(str(body.get("call_id", "")), body.get("picks") or [])
            self._json({"ok": True})
            return
        if path == "/api/grant":
            remote.resolve_grant(str(body.get("call_id", "")), bool(body.get("allow")))
            self._json({"ok": True})
            return

        self._json({"error": "not found"}, 404)
