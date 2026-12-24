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

import base64
import json
import secrets
import sys
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from core import artifacts, attach, config, convert, events, tools, tts as tts_engine
from core.phone import netutil, page
from core.phone.remote import RemoteAgent

MAX_BODY = 64 * 1024            # 普通 JSON 请求（聊天、闸门回送）
MAX_ATTACH_BODY = 12 * 1024 * 1024   # 上传 body（base64 膨胀后放宽）
MAX_ATTACH = 8 * 1024 * 1024    # 单张原图上限
MAX_IMAGES = 6                  # 单条消息最多带图数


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
        # 产物文件 token → 真实路径（只注册过、且落在放行根/附件库内的）
        self._files: dict[str, Path] = {}
        self._flock = threading.Lock()

    # ── 产物文件安全 ──────────────────────────────────────────

    def _file_allowed(self, p: Path) -> bool:
        """二次闸门：必须在工具放行根内，或就在附件库里。"""
        try:
            rp = p.resolve()
            if tools.is_inside(str(rp)):
                return True
            att_root = attach.root().resolve()
            return rp == att_root or att_root in rp.parents
        except OSError:
            return False

    def _register_file(self, real) -> str | None:
        if not real:
            return None
        try:
            p = Path(str(real)).resolve()
        except OSError:
            return None
        if not p.is_file() or not self._file_allowed(p):
            return None
        with self._flock:
            tok = secrets.token_hex(8)
            self._files[tok] = p
        return tok

    def _register_att(self, att_id) -> str | None:
        """附件库的图 id → 文件 token；id 不认或文件不在就返回 None。"""
        p = attach.path_of(str(att_id or ""))
        if p is None:
            return None
        return self._register_file(p)

    # 朗读语速档位 → 后端合成 speed（与前端 Web Speech 三档对齐）
    _TTS_SPEED = {"slow": 0.85, "normal": 1.0, "fast": 1.15}

    def tts_synthesize(self, text: str, rate: str = "normal") -> dict:
        """离线合成普通话音频并注册成文件；返回 {file, seconds, size, ext}。

        缺引擎/模型/空文本抛 RuntimeError，原因是人话。压 mp3 失败回落 wav。
        """
        err = tts_engine.available()
        if err:
            raise RuntimeError(err)
        wav_dir = Path(config.DATA_DIR) / artifacts.ROOT_NAME / "tts"
        wav_dir.mkdir(parents=True, exist_ok=True)
        wav = wav_dir / f"read-{secrets.token_hex(4)}.wav"
        res = tts_engine.synthesize(text, wav, speed=self._TTS_SPEED.get(rate, 1.0))
        final = wav
        try:
            mp3 = convert.convert(wav, ".mp3", quality="medium")
            final = mp3["dst"]
            wav.unlink(missing_ok=True)
        except Exception:          # noqa: BLE001  缺 ffmpeg / 转码失败回落 wav
            final = wav
        tok = self._register_file(final)
        if not tok:
            raise RuntimeError("合成音频落盘后未通过文件放行校验")
        return {"file": tok, "seconds": res["seconds"],
                "size": final.stat().st_size, "ext": final.suffix.lower()}

    def _rewrite(self, ev: dict) -> dict | None:
        """artifact / image 事件不下发绝对路径，换成文件 token；打不开的丢掉。"""
        if ev.get("type") == events.ARTIFACT:
            tok = self._register_file(ev.get("path"))
            if not tok:
                return None
            out = dict(ev)
            out["file"] = tok
            out.pop("path", None)
            return out
        if ev.get("type") == events.IMAGE:
            toks = [t for t in (self._register_att(i) for i in ev.get("images") or []) if t]
            if not toks:
                return None
            out = dict(ev)
            out["images"] = toks
            return out
        return ev

    def _wrap_history(self, msgs: list) -> list:
        """历史消息回传前，把附件图 id / 产物路径换成文件 token（同 _rewrite 口径），不下发绝对路径。"""
        out = []
        for m in msgs or []:
            if not isinstance(m, dict):
                out.append(m)
                continue
            m = dict(m)
            # 消息级附件图（用户上传 / 工具回传）：id 换成可访问的文件 token
            imgs = [t for t in (self._register_att(i) for i in m.get("images") or []) if t]
            if imgs:
                m["images"] = imgs
            else:
                m.pop("images", None)
            ui = m.get("ui")
            if isinstance(ui, dict) and ui.get("arts"):
                arts = []
                for a in ui["arts"]:
                    if not isinstance(a, dict):
                        continue
                    tok = self._register_file(a.get("path"))
                    if not tok:
                        continue
                    arts.append({"name": a.get("name"), "kind": a.get("kind"),
                                 "size": a.get("size"), "file": tok})
                m["ui"] = {**ui, "arts": arts}
            out.append(m)
        return out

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

    def _unauthorized(self) -> None:
        # 返回可读 HTML，别让手机浏览器把 JSON 错误体当成 document.json 下载。
        body = (
            "<!DOCTYPE html><html lang=\"zh-CN\"><head><meta charset=\"utf-8\">"
            "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
            "<title>未连接</title><style>"
            "body{margin:0;background:#f5f6f8;color:#1c2330;font-family:-apple-system,"
            "\"Microsoft YaHei\",\"PingFang SC\",sans-serif;display:flex;min-height:100vh;"
            "align-items:center;justify-content:center;padding:24px;}"
            ".box{max-width:340px;background:#fff;border:1px solid #e6e9ef;border-radius:16px;"
            "padding:24px;text-align:center;}"
            "h2{font-size:17px;margin:0 0 10px;}p{font-size:14px;color:#6b7484;line-height:1.6;"
            "margin:0;}</style></head><body><div class=\"box\"><h2>链接未授权或已失效</h2>"
            "<p>请回到电脑上点「手机」按钮，用弹窗里的最新二维码重新扫码；"
            "不要用旧书签或历史地址打开。</p></div></body></html>"
        )
        self._send(401, body.encode("utf-8"), "text/html; charset=utf-8")

    def _read_json(self, max_body: int = MAX_BODY) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0 or length > max_body:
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
            self._unauthorized()
            return
        path = parsed.path
        if path in ("/", "/index.html"):
            self._html(page.PAGE)
        elif path == "/events":
            self._sse()
        elif path == "/api/state":
            r = self._phone().remote
            self._json({
                "busy": r.busy,
                "history": self._phone()._wrap_history(r.history()),
                "settings": r.current(),
                "session": r.current_session(),
                "sessions": r.list_sessions(),
            })
        elif path == "/api/sessions":
            self._json({"sessions": self._phone().remote.list_sessions()})
        elif path == "/qr":
            self._qr()
        elif path.startswith("/file/"):
            self._serve_file(urllib.parse.unquote(path[len("/file/"):]))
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

        def watched(ev: dict) -> None:
            w = self._phone()._rewrite(ev)
            if w:
                push(w)

        # 先回填历史，再订阅后续事件
        for ev in remote.events_history():
            watched(ev)
        remote.subscribe(watched)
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
            remote.unsubscribe(watched)

    def _qr(self) -> None:
        png = netutil.qr_png_bytes(self._phone().page_url())
        if png is None:
            self._json({"error": "qrcode 库未安装"}, 404)
            return
        self._send(200, png, "image/png")

    _AUDIO_MIME = {
        ".wav": "audio/wav", ".mp3": "audio/mpeg", ".m4a": "audio/mp4",
        ".flac": "audio/flac", ".ogg": "audio/ogg", ".aac": "audio/aac",
    }

    def _serve_file(self, tok: str) -> None:
        with self._phone()._flock:
            p = self._phone()._files.get(tok)
        if not p or not p.is_file():
            self._json({"error": "not found"}, 404)
            return
        if not self._phone()._file_allowed(p):
            self._json({"error": "forbidden"}, 403)
            return
        data = p.read_bytes()
        ext = p.suffix.lower()
        if ext in attach.MIME:
            mime = attach.MIME[ext]
        elif ext in self._AUDIO_MIME:
            mime = self._AUDIO_MIME[ext]
        elif ext in artifacts.VIDEO:
            mime = "video/mp4"
        else:
            mime = "application/octet-stream"
        inline = ext in attach.MIME or ext in artifacts.AUDIO or ext in artifacts.VIDEO
        disp = "inline" if inline else (
            "attachment; filename*=UTF-8''" + urllib.parse.quote(p.name))
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Content-Disposition", disp)
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    # ── POST ─────────────────────────────────────────────────

    def do_POST(self) -> None:
        if not self._authorized():
            self._unauthorized()
            return
        path = urllib.parse.urlparse(self.path).path
        remote = self._phone().remote
        body = self._read_json(MAX_ATTACH_BODY if path == "/api/attach" else MAX_BODY)

        if path == "/api/attach":
            ids: list[str] = []
            for f in (body.get("files") or [])[:MAX_IMAGES]:
                name = str(f.get("name") or "")
                ext = Path(name).suffix.lower()
                if ext not in attach.MIME:
                    continue
                try:
                    raw = base64.b64decode(str(f.get("data") or ""), validate=False)
                except ValueError:
                    continue
                if not raw or len(raw) > MAX_ATTACH:
                    continue
                ids.append(attach.save_bytes(raw, ext))
            self._json({"ok": True, "images": ids})
            return

        if path == "/api/chat":
            images = [str(i) for i in (body.get("images") or [])
                      if attach.path_of(str(i))]
            try:
                remote.send(str(body.get("text", "")), images)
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

        if path == "/api/stop":
            remote.stop()
            self._json({"ok": True})
            return

        if path == "/api/tts":
            try:
                res = self._phone().tts_synthesize(str(body.get("text", "")),
                                                   str(body.get("rate", "normal")))
                self._json({"ok": True, **res})
            except RuntimeError as e:
                self._json({"ok": False, "error": str(e)}, 409)
            return

        if path == "/api/switch-provider":
            try:
                remote.switch_provider(str(body.get("name", "")))
                self._json({"ok": True, "settings": remote.current()})
            except ValueError as e:
                self._json({"ok": False, "error": str(e)}, 400)
            except RuntimeError as e:
                self._json({"ok": False, "error": str(e)}, 409)
            return

        if path == "/api/switch-model":
            try:
                remote.switch_model(str(body.get("model", "")))
                self._json({"ok": True, "settings": remote.current()})
            except ValueError as e:
                self._json({"ok": False, "error": str(e)}, 400)
            except RuntimeError as e:
                self._json({"ok": False, "error": str(e)}, 409)
            return

        if path == "/api/thinking":
            v = body.get("value")
            val = True if v == "on" else (False if v == "off" else "auto")
            remote.set_thinking(val)
            self._json({"ok": True, "settings": remote.current()})
            return

        if path == "/api/new-session":
            try:
                remote.new_session()
                self._json({"ok": True, "session": remote.current_session(),
                            "history": self._phone()._wrap_history(remote.history()),
                            "sessions": remote.list_sessions()})
            except RuntimeError as e:
                self._json({"ok": False, "error": str(e)}, 409)
            return

        if path == "/api/session/load":
            try:
                remote.load_session(str(body.get("sid", "")))
                self._json({"ok": True, "session": remote.current_session(),
                            "history": self._phone()._wrap_history(remote.history()),
                            "sessions": remote.list_sessions()})
            except ValueError as e:
                self._json({"ok": False, "error": str(e)}, 400)
            except RuntimeError as e:
                self._json({"ok": False, "error": str(e)}, 409)
            return

        if path == "/api/session/delete":
            try:
                remote.delete_session(str(body.get("sid", "")))
                self._json({"ok": True, "session": remote.current_session(),
                            "sessions": remote.list_sessions()})
            except ValueError as e:
                self._json({"ok": False, "error": str(e)}, 400)
            return

        if path == "/api/settings/save":
            try:
                remote.save_settings(body)
                self._json({"ok": True, "settings": remote.current()})
            except ValueError as e:
                self._json({"ok": False, "error": str(e)}, 400)
            except RuntimeError as e:
                self._json({"ok": False, "error": str(e)}, 409)
            return

        self._json({"error": "not found"}, 404)
