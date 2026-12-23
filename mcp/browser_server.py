"""浏览器自动化 MCP server（纯标准库，直连 Chrome/Edge 的 CDP）。

为什么不用 playwright / puppeteer：
- 它们要 node 或几百 MB 的浏览器内核；这台机器上 node 只在豆包沙箱里，路径会变
- CDP 本身就是一条 WebSocket，标准库足够，代价是自己写 120 行 RFC6455

实现要点：
- 独立 user-data-dir，不碰你日常浏览器的账号和标签
- 有头运行（你能看着它点），`--headless` 可切无头
- 点按钮走 Input.dispatchMouseEvent（isTrusted=true），JS click 只是找不到坐标时回落
- 填表单用 native setter + input/change 事件，React/Vue 的受控组件也认

stdout 只走 MCP 协议，日志一律 stderr。
"""
import argparse
import base64
import json
import os
import re
import socket
import struct
import subprocess
import sys
import time
import traceback
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import sites                                                # noqa: E402  同目录的站点笔记

CREATE_NO_WINDOW = 0x08000000

EDGE_CANDIDATES = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
]
CHROME_CANDIDATES = [
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
]


def log(*a):
    print(*a, file=sys.stderr, flush=True)


# ---------------------------------------------------------------- WebSocket

class WSClosed(Exception):
    pass


class WS:
    """够用的 WebSocket 客户端：只发文本帧，收文本/二进制，处理 ping 和 close。"""

    def __init__(self, url: str, timeout: float = 30.0):
        u = urllib.parse.urlparse(url)
        if u.scheme != "ws":
            raise ValueError(f"只支持 ws://，收到 {url[:40]}")
        host, port = u.hostname or "127.0.0.1", u.port or 80
        path = u.path or "/"
        if u.query:
            path += "?" + u.query

        self.sock = socket.create_connection((host, port), timeout=timeout)
        self.sock.settimeout(timeout)
        key = base64.b64encode(os.urandom(16)).decode()
        req = (f"GET {path} HTTP/1.1\r\n"
               f"Host: {host}:{port}\r\n"
               "Upgrade: websocket\r\n"
               "Connection: Upgrade\r\n"
               f"Sec-WebSocket-Key: {key}\r\n"
               "Sec-WebSocket-Version: 13\r\n\r\n")
        self.sock.sendall(req.encode("latin-1"))

        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise WSClosed("握手时连接被关掉了")
            buf += chunk
            if len(buf) > 65536:
                raise WSClosed("握手响应异常大，放弃")
        head, _, rest = buf.partition(b"\r\n\r\n")
        first = head.split(b"\r\n")[0].decode("latin-1", "replace")
        if " 101 " not in first + " ":
            raise WSClosed(f"握手被拒：{first}")
        self._buf = rest
        # 之后允许长一点的等待（等页面加载），由调用方控制
        self.sock.settimeout(timeout)

    # --- 低层
    def _read(self, n: int) -> bytes:
        while len(self._buf) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise WSClosed("连接断了")
            self._buf += chunk
        out, self._buf = self._buf[:n], self._buf[n:]
        return out

    def _send_frame(self, opcode: int, payload: bytes) -> None:
        n = len(payload)
        b1 = 0x80 | opcode
        if n < 126:
            hdr = struct.pack("!BB", b1, 0x80 | n)
        elif n < 65536:
            hdr = struct.pack("!BBH", b1, 0x80 | 126, n)
        else:
            hdr = struct.pack("!BBQ", b1, 0x80 | 127, n)
        mask = os.urandom(4)
        if n:
            big = int.from_bytes(payload, "big")
            key = int.from_bytes((mask * ((n + 3) // 4 + 1))[:n], "big")
            payload = (big ^ key).to_bytes(n, "big")
        self.sock.sendall(hdr + mask + payload)

    def send(self, text: str) -> None:
        self._send_frame(0x1, text.encode())

    # --- 收
    def recv(self) -> str:
        while True:
            b1, b2 = self._read(2)
            op = b1 & 0x0F
            masked = b2 & 0x80
            ln = b2 & 0x7F
            if ln == 126:
                ln = struct.unpack("!H", self._read(2))[0]
            elif ln == 127:
                ln = struct.unpack("!Q", self._read(8))[0]
            mk = self._read(4) if masked else b""
            data = self._read(ln) if ln else b""
            if masked and ln:
                big = int.from_bytes(data, "big")
                key = int.from_bytes((mk * ((ln + 3) // 4 + 1))[:ln], "big")
                data = (big ^ key).to_bytes(ln, "big")

            if op == 0x9:                       # ping → pong
                self._send_frame(0xA, data)
                continue
            if op == 0xA:                       # pong，忽略
                continue
            if op == 0x8:
                raise WSClosed("对端关闭了连接")
            if op in (0x1, 0x0):
                return data.decode("utf-8", "replace")
            if op == 0x2:
                return data.decode("utf-8", "replace")
            # 其它 opcode 忽略

    def close(self):
        try:
            self._send_frame(0x8, struct.pack("!H", 1000))
        except Exception:                       # noqa: BLE001
            pass
        try:
            self.sock.close()
        except Exception:                       # noqa: BLE001
            pass


# ---------------------------------------------------------------- CDP

class CDPError(Exception):
    pass


class CDP:
    def __init__(self, ws_url: str, timeout: float = 30.0):
        self.url = ws_url            # 记着连的是哪个标签，切页时要认人
        self.ws = WS(ws_url, timeout)
        self.n = 0

    def call(self, method: str, params: dict = None, timeout: float = 30.0):
        self.n += 1
        mid = self.n
        self.ws.sock.settimeout(timeout)
        self.ws.send(json.dumps({"id": mid, "method": method,
                                 "params": params or {}}, ensure_ascii=False))
        t0 = time.time()
        while True:
            left = timeout - (time.time() - t0)
            if left <= 0:
                raise CDPError(f"{method} 超时（{timeout:.0f}s）")
            self.ws.sock.settimeout(max(0.5, left))
            try:
                txt = self.ws.recv()
            except (TimeoutError, socket.timeout):
                # 原始 socket 超时只会冒出「timed out」，看不出是哪条命令
                raise CDPError(f"{method} 等不到浏览器回话（>{timeout:.0f}s）")
            try:
                msg = json.loads(txt)
            except Exception:                   # noqa: BLE001
                continue
            if msg.get("id") != mid:
                continue                        # 事件帧，跳过
            if "error" in msg:
                e = msg["error"]
                raise CDPError(f"{method} 失败：{e.get('message') or e}")
            return msg.get("result") or {}

    def eval(self, expr: str, timeout: float = 30.0, await_promise: bool = False):
        r = self.call("Runtime.evaluate",
                      {"expression": expr, "returnByValue": True,
                       "awaitPromise": await_promise},
                      timeout=timeout)
        if r.get("exceptionDetails"):
            d = r["exceptionDetails"]
            text = (d.get("exception") or {}).get("description") or d.get("text") or "JS 出错"
            raise CDPError(text[:400])
        return (r.get("result") or {}).get("value")

    def close(self):
        self.ws.close()


# ---------------------------------------------------------------- 浏览器进程

def http_json(port: int, path: str, method: str = "GET", timeout: float = 3.0):
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", method=method)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def alive(port: int) -> bool:
    try:
        http_json(port, "/json/version", timeout=1.5)
        return True
    except Exception:                           # noqa: BLE001
        return False


class State:
    def __init__(self, port: int, profile: Path, browser: str = "", headless: bool = False):
        self.port = port
        # 必须绝对路径：浏览器会按它自己的工作目录解析相对路径，指到别的地方去
        self.profile = Path(profile).resolve()
        self.browser = browser
        self.headless = headless
        self.proc = None
        self.cdp = None
        # 下载落这儿，不去用户的「下载」文件夹乱放
        self.downloads = self.profile.parent / "downloads"
        self._dl_ok = None
        self.bcdp = None          # browser 级连接，必须常驻（见 set_downloads）

    # --- 进程
    def _exe(self) -> str:
        if self.browser and Path(self.browser).exists():
            return self.browser
        for p in EDGE_CANDIDATES + CHROME_CANDIDATES:
            if Path(p).exists():
                return p
        raise CDPError("没找到 Edge 或 Chrome，用 --browser 指一个")

    def _launch(self):
        exe = self._exe()
        self.profile.mkdir(parents=True, exist_ok=True)
        args = [exe,
                f"--remote-debugging-port={self.port}",
                f"--user-data-dir={self.profile}",
                "--no-first-run",
                "--no-default-browser-check",
                "--disable-popup-blocking",
                "--disable-infobars",
                # 上次被强杀过就会弹「恢复页面」，那个弹窗会挡住调试端口
                "--hide-crash-restore-bubble",
                "--disable-session-crashed-bubble",
                "--disable-features=Translate,AcceptCHFrame",
                "about:blank"]
        if self.headless:
            args.insert(1, "--headless=new")
            args.insert(2, "--disable-gpu")
        log(f"启动浏览器：{exe} （端口 {self.port}）")
        self.proc = subprocess.Popen(args, stdout=subprocess.DEVNULL,
                                     stderr=subprocess.DEVNULL,
                                     creationflags=CREATE_NO_WINDOW)

    def _wait_port(self, secs: float = 45) -> bool:
        end = time.time() + secs
        while time.time() < end:
            time.sleep(0.25)
            if alive(self.port):
                return True
            if self.proc and self.proc.poll() is not None:
                return False
        return False

    def ensure_browser(self):
        if alive(self.port):
            return
        self._launch()
        if self._wait_port(45):
            log("浏览器就绪")
            return

        # 起不来基本是 profile 被上次的强杀弄坏了：挪走现场，用全新的再来一次
        log("第一次没起来，怀疑 profile 坏了，换个新的")
        self._kill_tree()
        self.proc = None
        time.sleep(1.0)
        self._quarantine_profile()
        self._launch()
        if self._wait_port(60):
            log("浏览器就绪（新 profile）")
            return
        raise CDPError(f"浏览器起不来（profile：{self.profile}）。"
                       "手动开一个 Edge 看看有没有引导页挡着。")

    # --- 页面
    def pages(self):
        try:
            lst = http_json(self.port, "/json/list")
        except Exception:                       # noqa: BLE001
            return []
        skip = ("edge://", "chrome://", "devtools://", "chrome-extension://")
        return [p for p in lst
                if p.get("type") == "page"
                and p.get("webSocketDebuggerUrl")
                and not (p.get("url") or "").startswith(skip)]

    def new_page(self, url: str = "about:blank"):
        q = urllib.parse.quote(url, safe="")
        try:
            return http_json(self.port, f"/json/new?{q}", method="PUT", timeout=10)
        except Exception:                       # noqa: BLE001
            return http_json(self.port, f"/json/new?{q}", method="GET", timeout=10)

    def _try(self, page: dict, timeout: float = 8.0):
        cdp = CDP(page["webSocketDebuggerUrl"], timeout=timeout)
        for m in ("Page.enable", "Runtime.enable"):
            try:
                cdp.call(m, timeout=5)
            except CDPError:
                pass
        cdp.eval("1", timeout=5)                # 探活：能算数才算连上
        return cdp

    def current(self):
        if self.cdp:
            return self.cdp
        ps = self.pages()
        if not ps:
            page = self.new_page()
            time.sleep(0.3)
            ps = self.pages() or [page]
        # 优先真实网页，其次最新的；一个个试，连不上就换下一个
        ps = sorted(ps, key=lambda p: (not (p.get("url") or "").startswith("http"),))
        last = None
        for p in reversed(ps):
            try:
                self.cdp = self._try(p)
                return self.cdp
            except Exception as e:              # noqa: BLE001
                last = e
                self.drop()
        raise CDPError(f"连不上任何标签页（最后一条：{last}）")

    def attach(self, page: dict):
        """切到某个具体标签页。"""
        self.drop()
        self.cdp = self._try(page)
        return self.cdp

    def page_of(self):
        """当前连着的那个标签（page dict），找不到就 None。"""
        if not self.cdp:
            return None
        for p in self.pages():
            if p.get("webSocketDebuggerUrl") == getattr(self.cdp, "url", None):
                return p
        return None

    def close_page(self, page: dict):
        """按 targetId 关标签。CDP 的 HTTP 端点，不用连 WS。"""
        tid = page.get("id") or ""
        if not tid:
            raise CDPError("这个标签没有 id，关不了")
        http_json(self.port, f"/json/close/{tid}", timeout=5)
        if getattr(self.cdp, "url", None) == page.get("webSocketDebuggerUrl"):
            self.drop()                          # 关的就是自己，连接作废

    # --- 下载
    def set_downloads(self) -> bool:
        """让浏览器把下载存进 self.downloads，而不是用户的「下载」文件夹。

        **这个设置绑在 CDP 会话上，连接一断就恢复默认**（真机踩过：设完就关连接，
        文件全进了用户的下载夹）。所以得留一条常驻的 browser 级连接，不能设完就 close。
        """
        try:
            self.downloads.mkdir(parents=True, exist_ok=True)
        except Exception:                        # noqa: BLE001
            return False
        path = str(self.downloads)
        try:
            if self.bcdp is None:
                v = http_json(self.port, "/json/version", timeout=3)
                self.bcdp = CDP(v["webSocketDebuggerUrl"], timeout=10)
            self.bcdp.call("Browser.setDownloadBehavior",
                           {"behavior": "allow", "downloadPath": path,
                            "eventsEnabled": True}, timeout=10)
            self._dl_ok = True
            return True
        except Exception as e:                   # noqa: BLE001
            log("全局下载设置没成（{}），试 Page 域的".format(type(e).__name__))
            self.bcdp = None
        try:
            # 老版本只认 Page 域；同样得挂在活着的 page 连接上
            self.current().call("Page.setDownloadBehavior",
                                {"behavior": "allow", "downloadPath": path}, timeout=8)
            self._dl_ok = True
            return True
        except Exception as e:                   # noqa: BLE001
            log("下载目录设不上：", e)
            self._dl_ok = False
            return False

    def drop_browser(self):
        """browser 级连接只跟进程同生命周期，关浏览器时才断。"""
        if self.bcdp:
            try:
                self.bcdp.close()
            except Exception:                    # noqa: BLE001
                pass
            self.bcdp = None

    def _graceful_close(self):
        """走 CDP 让浏览器自己退出——强杀会把 profile 弄坏，下次就起不来了。"""
        try:
            v = http_json(self.port, "/json/version", timeout=2)
            c = CDP(v["webSocketDebuggerUrl"], timeout=5)
            try:
                c.call("Browser.close", timeout=5)
            finally:
                c.close()
        except Exception as e:                  # noqa: BLE001
            log("优雅关闭没走通：", type(e).__name__, e)

    def _kill_tree(self):
        if not self.proc:
            return
        try:
            subprocess.run(["taskkill", "/PID", str(self.proc.pid), "/T", "/F"],
                           capture_output=True, creationflags=CREATE_NO_WINDOW, timeout=20)
        except Exception as e:                  # noqa: BLE001
            log("taskkill 没成功：", e)

    def _quarantine_profile(self):
        """profile 坏了就挪走，别删——里面可能有登录态，留个现场。"""
        try:
            broken = self.profile.with_name(
                self.profile.name + ".broken-" + time.strftime("%Y%m%d-%H%M%S"))
            self.profile.rename(broken)
            log(f"profile 已挪到 {broken.name}，用新的")
        except Exception as e:                  # noqa: BLE001
            log("挪 profile 失败：", e)

    def restart(self):
        """重启浏览器：先礼后兵。只在所有标签都连不上时用。"""
        self._graceful_close()
        for _ in range(40):
            if not alive(self.port):
                break
            time.sleep(0.25)
        if alive(self.port):
            self._kill_tree()
            for _ in range(40):
                if not alive(self.port):
                    break
                time.sleep(0.25)
        self.proc = None
        self._dl_ok = None                       # 新进程得重新设下载目录
        self.drop_browser()
        log("浏览器已关闭")

    def ensure(self):
        self.ensure_browser()
        if self._dl_ok is None:              # 每次起来只设一次，别每步都连 browser target
            self.set_downloads()
        try:
            cdp = self.current()
            cdp.eval("1", timeout=6)
            return cdp
        except Exception as e:                  # noqa: BLE001
            log("标签页连不上（{}），重启浏览器".format(type(e).__name__))
            self.drop()
        self.restart()
        self.ensure_browser()
        return self.current()

    def drop(self):
        if self.cdp:
            try:
                self.cdp.close()
            except Exception:                   # noqa: BLE001
                pass
            self.cdp = None


S: State = None


# ---------------------------------------------------------------- 页面脚本

JS_READ = """
(() => {
  const pick = document.querySelector('main, article, [role=main], #content, .content');
  const el = pick || document.body;
  if (!el) return "";
  return el.innerText || el.textContent || "";
})()
"""

JS_TITLE = "document.title"

JS_LINKS = """
(limit => {
  const out = [];
  for (const a of document.querySelectorAll('a[href]')) {
    const t = (a.innerText || a.getAttribute('aria-label') || '').trim().replace(/\\s+/g, ' ');
    const h = a.href;
    if (!h || h.startsWith('javascript:')) continue;
    if (!t && !h) continue;
    out.push([t.slice(0, 80) || '(无文字)', h]);
    if (out.length >= limit) break;
  }
  return out;
})
"""

JS_SEARCH_RESULTS = """
(limit => {
  const out = [];
  for (const li of document.querySelectorAll('li.b_algo')) {
    const a = li.querySelector('h2 a, a.tilk, h2 a[href]');
    if (!a || !a.href || a.href.startsWith('javascript:')) continue;
    const p = li.querySelector('.b_caption p, .b_lineclamp2, p');
    out.push([(a.innerText || '').trim().slice(0, 80), a.href,
              (p ? p.innerText : '').trim().slice(0, 160)]);
    if (out.length >= limit) break;
  }
  return out;
})
"""

JS_FIND_CLICK = """
((sel, txt) => {
  const vis = el => {
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0;
  };
  let el = null;
  if (sel) {
    el = document.querySelector(sel);
  }
  if (!el && txt) {
    const norm = s => (s || '').trim().replace(/\\s+/g, ' ');
    // 先找真链接/按钮，再退回容器元素——否则按文字点会点到包着标题的 div
    const prio = Array.from(document.querySelectorAll(
      'a,button,[role=button],input[type=submit],summary'));
    const rest = Array.from(document.querySelectorAll('label,li,span,div'));
    el = prio.find(e => norm(e.innerText) === txt && vis(e))
      || prio.find(e => norm(e.innerText).includes(txt) && vis(e))
      || prio.find(e => norm(e.value) === txt && vis(e))
      || rest.find(e => norm(e.innerText) === txt && vis(e))
      || rest.find(e => norm(e.innerText).includes(txt) && vis(e));
  }
  if (!el) return null;
  el.scrollIntoView({block: 'center', inline: 'center'});
  const r = el.getBoundingClientRect();
  return {
    tag: el.tagName,
    text: (el.innerText || el.value || '').trim().slice(0, 60),
    href: el.href || '',
    target: el.target || '',
    x: Math.round(r.left + r.width / 2),
    y: Math.round(r.top + r.height / 2),
    w: Math.round(r.width),
    h: Math.round(r.height)
  };
})
"""

JS_FILL = """
((sel, val) => {
  let el = sel ? document.querySelector(sel) : null;
  if (!el) return null;
  el.scrollIntoView({block: 'center'});
  el.focus();
  const proto = el.tagName === 'TEXTAREA' ? HTMLTextAreaElement.prototype
              : el.tagName === 'SELECT' ? null
              : HTMLInputElement.prototype;
  if (el.tagName === 'SELECT') {
    el.value = val;
  } else if (proto) {
    const setter = Object.getOwnPropertyDescriptor(proto, 'value');
    if (setter && setter.set) setter.set.call(el, val); else el.value = val;
  } else {
    el.textContent = val;
  }
  el.dispatchEvent(new Event('input', {bubbles: true}));
  el.dispatchEvent(new Event('change', {bubbles: true}));
  return {tag: el.tagName, value: (el.value !== undefined ? el.value : '')};
})
"""


def js_literal(v) -> str:
    return json.dumps(v, ensure_ascii=False)


# ---------------------------------------------------------------- 工具实现

def _wait_ready(cdp, secs: float = 25) -> str:
    ready, t0 = "", time.time()
    while time.time() - t0 < secs:
        try:
            ready = cdp.eval("document.readyState", timeout=10) or ""
        except Exception:                       # noqa: BLE001
            raise
        if ready == "complete":
            break
        time.sleep(0.3)
    return ready


def _norm_url(url: str) -> str:
    """把用户/模型给的地址补成能 navigate 的形态。

    踩过的坑：只认 http(s)，于是 file:/// 和盘符路径被补成 https://file:///…，
    浏览器报「找不到 file 的服务器 IP」。本地文件必须原样走 file://。
    """
    u = (url or "").strip().strip('"')
    low = u.lower()
    if low.startswith(("http://", "https://", "about:", "file:", "data:",
                       "edge://", "chrome://")):
        return u
    # D:\a\b.html / D:/a/b.html / \\server\share
    if re.match(r"^[a-zA-Z]:[\\/]", u) or u.startswith("\\\\"):
        return Path(u).as_uri()
    if u.startswith("/") and Path(u).exists():
        return Path(u).as_uri()
    return "https://" + u


def t_open(url: str = "", new_tab: bool = False) -> str:
    cdp = S.ensure()
    if not url:
        return f"当前页：{cdp.eval(JS_TITLE) or '(无标题)'}"
    url = _norm_url(url)
    if new_tab:
        page = S.new_page(url)
        S.drop()
        time.sleep(0.5)
        try:
            cdp = S.attach(page)     # 直接连刚开的那个：让它自己挑容易挑错
        except Exception:            # noqa: BLE001
            cdp = S.current()

    try:
        if not new_tab:
            cdp.call("Page.navigate", {"url": url}, timeout=45)
        ready = _wait_ready(cdp)
    except Exception as e:                      # noqa: BLE001
        # 渲染进程被顶住（真机踩过：dispatchMouseEvent 之后偶发）→ 重启再开一次
        log("页面读取卡住（{}），重启浏览器重来".format(type(e).__name__))
        S.drop()
        S.restart()
        S.ensure_browser()
        cdp = S.current()
        if not new_tab:
            cdp.call("Page.navigate", {"url": url}, timeout=45)
        ready = _wait_ready(cdp, 15)

    title = cdp.eval(JS_TITLE) or ""
    cur = cdp.eval("location.href") or url
    body = cdp.eval(JS_READ) or ""
    body = body.strip()
    head = body[:1200]
    note = ""
    if len(body) > 1200:
        note = f"\n…（正文共 {len(body)} 字，用 read 分段读后面）"
    if not body.strip():
        note = "\n（这页正文是空的，可能是纯 JS 渲染或还没加载完，等两秒再 read 一次）"
    # 打不开页面就别装作打开了：点破之后模型才会换地址或问原因，而不是接着瞎点
    if (cur.startswith("chrome-error://") or "ERR_" in body
            or "无法访问此页面" in body or "This site can" in body):
        return (f"标题：{title}\n地址：{cur}\n**这页没打开成功**（{_err_code(body)}）\n---\n{head}"
                "\n\n要看清错误页长什么样就调 shot；也可以换个地址、或用 web_search 找正确网址。")

    # 这站点以前记过笔记就顺手带上：省掉「再摸一遍元素」那两三步
    memo = sites.render(_host_of(cdp))
    if memo:
        return f"标题：{title}\n地址：{cur}\n就绪：{ready or '未知'}\n---\n{head}{note}\n\n{memo}"
    return f"标题：{title}\n地址：{cur}\n就绪：{ready or '未知'}\n---\n{head}{note}"


def _host_of(cdp) -> str:
    try:
        return sites.norm_host(cdp.eval("location.host") or cdp.eval("location.href") or "")
    except Exception:                    # noqa: BLE001
        return ""


def t_note_site(key: str = "", selector: str = "", tip: str = "", host: str = "") -> str:
    """把「这站的东西怎么找」记下来，下次进站自动带上。"""
    here = _host_of(S.ensure())
    h = sites.norm_host(host) or here
    try:
        rec = sites.add(h, key, selector, tip)
    except ValueError as e:
        return str(e)
    n = len(sites.notes_of(h))
    what = rec.get("selector") or ""
    if rec.get("tip"):
        what += ("，" if what else "") + rec["tip"]
    out = f"记下了（{h}）：{rec['key']} → {what}。这个站点现在有 {n} 条笔记。"

    # 选择器只在「记的是当前页」时能验：泛选择器（input / div）当时能点到，
    # 换个页面就点错，所以这里照实说一句，并把更好的候选直接摆出来让它抄
    if selector and h == here:
        cnt, cands = _selector_hint(selector)
        if cnt == 0:
            out += ("\n⚠ 这个选择器在当前页一个都匹配不上——是页面刚变过，"
                    "还是写错了？现在就在这页，建议核对后再记一次覆盖掉。")
        elif cnt > 1:
            hint = ("，可以换成 " + "、".join(cands)) if cands else ""
            out += (f"\n⚠ 这个选择器在当前页匹配到 {cnt} 个元素，点的时候可能点错{hint}。"
                    "建议记成唯一命中的那个（再 note_site 一次、用同一个 key 覆盖）。")
    return out


def _selector_hint(selector: str) -> tuple:
    """当前页这个选择器匹配几个元素，太多了就捡几个更好的候选（id/class）给它抄。"""
    try:
        v = S.ensure().eval(
            "(() => {const els=[...document.querySelectorAll(" + js_literal(selector) + ")];"
            "const tip=els.slice(0,3).map(e=>e.id?('#'+e.id):"
            "(typeof e.className==='string'&&e.className.trim()?"
            "('.'+e.className.trim().split(/\\s+/)[0]):e.tagName.toLowerCase()));"
            "return {n:els.length,tip:tip};})()")
        if isinstance(v, dict):
            return int(v.get("n") or 0), [c for c in (v.get("tip") or []) if c]
        if isinstance(v, (int, float)):        # 只拿到个数字也够用
            return int(v), []
        return 1, []
    except Exception:                    # noqa: BLE001
        return 1, []


def t_site_notes(host: str = "") -> str:
    """看笔记：不传 host 就看当前站点；传 all 列所有站点。"""
    if (host or "").strip().lower() == "all":
        items = sites.all_hosts()
        if not items:
            return "还一个站点都没记过。"
        return "记过这些站点：\n" + "\n".join(
            f"· {x['host']}（{x['count']} 条，{x['updated'][:10]}）" for x in items)
    h = sites.norm_host(host) or _host_of(S.ensure())
    ns = sites.notes_of(h)
    if not ns:
        others = sites.all_hosts()
        tip = ("记过这些站：" + "、".join(f"{x['host']}({x['count']})" for x in others[:8])
               if others else "也还没有任何站点记过。")
        return f"（{h or '当前页'}）还没有笔记。{tip}"
    lines = [f"{h} 的笔记（{len(ns)} 条）："]
    for n in sorted(ns, key=lambda x: (-int(x.get("hits") or 0), x.get("key") or "")):
        bit = " ｜ ".join(x for x in (n.get("selector"), n.get("tip")) if x)
        lines.append(f"· {n.get('key')} → {bit}"
                     + (f"（用过 {n['hits']} 次）" if n.get("hits") else ""))
    return "\n".join(lines)


def _err_code(body: str) -> str:
    """从浏览器错误页里揪出 ERR_xxx，没有就返回一句人话。"""
    m = re.search(r"ERR_[A-Z_]+", body or "")
    return m.group(0) if m else "打不开的原因不明"


def t_read(max_chars: int = 4000, offset: int = 0, selector: str = "") -> str:
    cdp = S.ensure()
    if selector:
        expr = f"(() => {{const e=document.querySelector({js_literal(selector)});" \
               "return e? (e.innerText||e.textContent||'') : '';})()"
    else:
        expr = JS_READ
    body = (cdp.eval(expr) or "").strip()
    if not body:
        return "没读到文字。可能还在加载，或者正文在 iframe 里（read 进不去 iframe）。"
    max_chars = max(200, min(int(max_chars or 4000), 20000))
    offset = max(0, int(offset or 0))
    part = body[offset:offset + max_chars]
    tail = ""
    if offset + max_chars < len(body):
        tail = f"\n…（还有 {len(body) - offset - max_chars} 字，offset 设成 {offset + max_chars} 接着读）"
    elif offset:
        tail = "\n（已经读到末尾）"
    return part + tail


def t_links(limit: int = 30, keyword: str = "") -> str:
    cdp = S.ensure()
    limit = max(1, min(int(limit or 30), 120))
    rows = cdp.eval(f"({JS_LINKS})({limit * (4 if keyword else 1)})") or []
    if keyword:
        k = keyword.lower()
        rows = [r for r in rows if k in (r[0] or "").lower() or k in (r[1] or "").lower()]
    rows = rows[:limit]
    if not rows:
        return "这一页没找到链接" + ("（关键词过滤后为空）" if keyword else "")
    lines = [f"{i+1}. {t or '(无文字)'}  →  {h}" for i, (t, h) in enumerate(rows)]
    return f"共 {len(rows)} 条：\n" + "\n".join(lines)


def _mouse_click(cdp: "CDP", x: int, y: int) -> bool:
    """真实鼠标点一下。事件之间要留缝，同一毫秒发三个事件浏览器会当抖动丢掉。"""
    try:
        cdp.call("Page.bringToFront", {}, timeout=5)
    except CDPError:
        pass
    cdp.call("Input.dispatchMouseEvent",
             {"type": "mouseMoved", "x": x, "y": y, "button": "none"}, timeout=10)
    time.sleep(0.05)
    cdp.call("Input.dispatchMouseEvent",
             {"type": "mousePressed", "x": x, "y": y, "button": "left",
              "clickCount": 1, "buttons": 1}, timeout=10)
    time.sleep(0.06)
    cdp.call("Input.dispatchMouseEvent",
             {"type": "mouseReleased", "x": x, "y": y, "button": "left",
              "clickCount": 1, "buttons": 0}, timeout=10)
    return True


def _js_click(cdp: "CDP", selector: str, text: str) -> None:
    """合成点击（isTrusted=false）。真实鼠标没反应时补一记。"""
    if selector:
        cdp.eval(f"(() => {{const e=document.querySelector({js_literal(selector)});"
                 "if(e) e.click();})()")
    else:
        cdp.eval("(() => {const all=[...document.querySelectorAll("
                 "'a,button,[role=button]')];const e=all.find(x=>"
                 f"(x.innerText||'').trim().includes({js_literal(text)}));"
                 "if(e) e.click();})()")


def t_click(selector: str = "", text: str = "", real: bool = False,
            verify: bool = False):
    if not selector and not text:
        return "要给 selector 或 text，不然我不知道点哪。"
    t_start = time.time()
    cdp = S.ensure()
    before = cdp.eval("location.href") or ""

    # 点之前先把标签快照下来，否则点完再数就把新开的那一个算进「原有」了。
    # 按 target id 数，不按 url —— 两个标签开同一个地址很常见，按 url 会漏认。
    try:
        pages_before = S.pages()
        before_ids = {p.get("id") for p in pages_before}
        n_before = len(pages_before)
    except Exception:                           # noqa: BLE001
        before_ids, n_before = set(), 0

    info, hit = None, False
    if real:
        # 只有明确要「真鼠标」时才走这条路：个别站点认 isTrusted，但 CDP 的
        # dispatchMouseEvent 在部分环境会把渲染进程顶住，所以不当默认
        loc = cdp.eval(f"({JS_FIND_CLICK})({js_literal(selector)}, {js_literal(text)})")
        if loc and loc.get("w", 0) > 0:
            try:
                hit = _mouse_click(cdp, loc["x"], loc["y"])
                info = {"tag": loc["tag"], "text": loc["text"], "href": loc.get("href", ""),
                        "mode": "mouse"}
            except Exception as e:              # noqa: BLE001
                log("真实鼠标失败，改用 JS：", type(e).__name__, e)
                S.drop()
                cdp = S.ensure()

    if info is None:
        info = cdp.eval(f"({JS_ACTIVATE})({js_literal(selector)}, {js_literal(text)})")
    if not info:
        # 找不到就自动截一张回去：选择器写错、元素被弹窗挡住、要滚动才露出来，
        # 这些光靠文字猜不出来，看一眼现场最快。这是「验错」的主战场。
        return _snap(note=(f"页面上没找到能点的「{text or selector}」。"
                           "这就是当前画面，看看该点的是什么、是不是被挡住了：\n"))

    # 等页面反应：网址变了、或者开了新标签（target=_blank 很常见）
    t0, moved, new_tab = time.time(), False, False
    while time.time() - t0 < 8:
        time.sleep(0.4)
        try:
            now = cdp.eval("location.href") or ""
        except Exception:                       # noqa: BLE001  点新标签会把旧 ws 掐断
            S.drop()
            try:
                cdp = S.current()
            except Exception:                   # noqa: BLE001
                cdp = None
            if cdp is None:
                new_tab = True                  # 连不上了但不代表失败，按新标签处理
                break
            now = ""
        if now and now != before:
            moved = True
            break
        if n_before:
            try:
                if len(S.pages()) > n_before:
                    new_tab = True
                    break
            except Exception:                   # noqa: BLE001
                pass

    if new_tab:
        # 跟过去：按 URL 差集找新开的那一个（列表顺序不等于打开顺序）
        time.sleep(0.8)
        try:
            fresh = [p for p in S.pages() if p.get("id") not in before_ids]
            fresh = [p for p in fresh if not (p.get("url") or "").startswith("about:")]
            goal = fresh[-1] if fresh else (S.pages() or [None])[-1]
            if goal:
                cdp = S.attach(goal)
        except Exception as e:                   # noqa: BLE001
            log("跟新标签失败：", e)
            try:
                cdp = S.current()
            except Exception:                   # noqa: BLE001
                cdp = None

    title, after = "", ""
    if cdp is not None:
        try:
            title = cdp.eval(JS_TITLE) or ""
        except Exception:                       # noqa: BLE001
            pass
        try:
            after = cdp.eval("location.href") or ""
        except Exception:                       # noqa: BLE001
            pass
    if new_tab:
        where = ("（在新标签打开，已跟过去。原来那页还开着——要回去就 tabs 看编号、"
                 "switch_tab 切回去）")
    elif moved:
        where = ""
    else:
        where = "（网址没变，可能只是页面内变化，read 看看内容；也可能是在后台下载，用 downloads 看）"
    if hit:
        how = "真实鼠标"
    elif info.get("mode") == "href":
        how = "按链接直接跳"
    else:
        how = "JS click"
    out = (f"点了 <{str(info['tag']).lower()}>「{info['text']}」（{how}）\n"
           f"现在：{title or '(无标题)'}\n地址：{after or before}{where}"
           f"{(' 原链接：' + info['href']) if info.get('href') else ''}")
    sites.touch_by_selector(_host_of(cdp) if cdp is not None else "", selector)
    if not moved and not new_tab:
        # 没跳页也不一定是「没反应」：下载链接就是原地开始下的
        try:
            time.sleep(0.8)
            got = _dl_files(t_start)
            if got:
                out += (f"\n（同时下载到本地了：{got[0][0].name} {_human_size(got[0][1])}"
                        f" → {got[0][0]}；用 downloads 看全部）")
        except Exception:                       # noqa: BLE001
            pass
    if verify:
        # 模型主动要验：点对了没有，看画面最直接
        return _snap(note=out + "\n这是点完之后的画面，确认一下结果对不对：\n",
                     cdp=cdp if cdp is not None else None)
    return out


JS_ACTIVATE = """
((sel, txt) => {
  const vis = el => {
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0;
  };
  const norm = s => (s || '').trim().replace(/\\s+/g, ' ');
  let el = null;
  if (sel) el = document.querySelector(sel);
  if (!el && txt) {
    const prio = Array.from(document.querySelectorAll(
      'a,button,[role=button],input[type=submit],summary'));
    const rest = Array.from(document.querySelectorAll('label,li,span,div'));
    el = prio.find(e => norm(e.innerText) === txt && vis(e))
      || prio.find(e => norm(e.innerText).includes(txt) && vis(e))
      || prio.find(e => norm(e.value) === txt && vis(e))
      || rest.find(e => norm(e.innerText) === txt && vis(e))
      || rest.find(e => norm(e.innerText).includes(txt) && vis(e));
  }
  if (!el) return null;
  const out = {tag: el.tagName, text: norm(el.innerText || el.value).slice(0, 60),
               href: el.href || '', target: el.target || '', mode: 'click'};
  if (el.href && !el.href.startsWith('javascript:')) {
    out.mode = 'href';
    window.open(el.href, el.target || '_self');   // 尊重 target=_blank
    return out;
  }
  el.scrollIntoView({block: 'center', inline: 'center'});
  el.click();
  return out;
})
"""


def t_fill(selector: str = "", value: str = "", text: str = "",
           verify: bool = False):
    sel = selector or text
    if not sel:
        return "要告诉我填哪个输入框：selector（CSS）或 text（输入框的 placeholder/aria-label）。"
    cdp = S.ensure()
    r = cdp.eval(f"({JS_FILL})({js_literal(sel)}, {js_literal(value or '')})")
    if not r:
        # 填不进去很常见：选择器不对、框在折叠区里、同意弹窗挡着。看一眼现场。
        return _snap(note=(f"没找到输入框「{sel}」。这就是当前画面，"
                           "看看输入框长什么样、叫什么、是不是被挡住了：\n"), cdp=cdp)
    out = f"填好了：<{r.get('tag','').lower()}> 现在是「{r.get('value','')[:60]}」"
    if selector:
        sites.touch_by_selector(_host_of(cdp), selector)
    if verify:
        return _snap(note=out + "\n这是填完的画面，确认字进对框了没有：\n", cdp=cdp)
    return out


def t_search(keyword: str = "", limit: int = 8, engine: str = "bing") -> str:
    """复合：直接在搜索引擎结果页搜关键词，回前几条标题 / 链接 / 摘要。

    替代老路子：open 搜索站 → fill 关键词 → click 搜索 → links 挑结果，四步并一步。
    """
    kw = (keyword or "").strip()
    if not kw:
        return "要搜什么？给关键词。"
    cdp = S.ensure()
    q = urllib.parse.quote(kw)
    engines = {"bing": "https://www.bing.com/search?q="}
    url = engines.get(engine, engines["bing"]) + q
    try:
        cdp.call("Page.navigate", {"url": url}, timeout=45)
        _wait_ready(cdp)
    except Exception as e:                      # noqa: BLE001
        S.drop()
        return f"搜索页没打开：{type(e).__name__}: {e}"
    rows = cdp.eval(f"({JS_SEARCH_RESULTS})({max(1, min(int(limit or 8), 20))})") or []
    if not rows:
        return _snap(note="没在结果页认出结果列表（可能被验证码 / 弹窗挡住），这是当前画面：\n")
    lines = [f"{i+1}. {t} → {h}\n   {d}" for i, (t, h, d) in enumerate(rows)]
    return (f"搜到 {len(rows)} 条「{kw}」：\n" + "\n".join(lines)
            + "\n\n要打开哪条，把标题关键词给 follow_link（或直接 click 文字）。")


def t_follow_link(keyword: str = "", verify: bool = False):
    """复合：在当前页找含关键词的链接并点开（links + click 一步）。

    多条命中时先列候选，不瞎点；唯一命中才直接走 t_click 的点击 + 新标签跟随。
    """
    kw = (keyword or "").strip()
    if not kw:
        return "要找含哪个词的链接？给标题或网址里的关键词。"
    cdp = S.ensure()
    rows = cdp.eval(f"({JS_LINKS})(60)") or []
    k = kw.lower()
    hit = [r for r in rows
           if k in (r[0] or "").lower() or k in (r[1] or "").lower()]
    if not hit:
        return _snap(note=f"当前页没找到含「{kw}」的链接，看画面该点哪：\n")
    # 指向同一地址的重复链接算一条，别列一堆
    uniq, seen = [], set()
    for r in hit:
        if r[1] in seen:
            continue
        seen.add(r[1])
        uniq.append(r)
    if len(uniq) > 1:
        lines = [f"{i+1}. {t} → {h}" for i, (t, h) in enumerate(uniq[:6])]
        return (f"找到多条含「{kw}」的链接，说要点哪个（更完整的标题或编号）：\n"
                + "\n".join(lines))
    text = uniq[0][0]
    return t_click(text=text, verify=verify)


def t_fill_submit(selector: str = "", text: str = "", value: str = "",
                  submit_text: str = "", submit_selector: str = "",
                  verify: bool = False) -> str:
    """复合：填一个表单再点提交（fill + click 一步）。常见于登录 / 搜索 / 留言。

    提交按钮可以给文字（submit_text）或选择器（submit_selector）；都不给就只填不提交。
    """
    value = value or ""
    if not value:
        return "要填什么内容？给 value。"
    filled = t_fill(selector=selector, text=text, value=value)
    if filled.startswith("没找到"):
        return filled
    if not submit_text and not submit_selector:
        return filled + "\n（没指定提交按钮；要提交就再 click 一下按钮文字，或给 submit_text）"
    clicked = t_click(selector=submit_selector, text=submit_text, verify=verify)
    return filled + "\n---\n" + clicked


SHRINK_W = 1100      # 回传给模型的图最宽多少：视觉 token 跟像素面积走，缩这点省一大截


def _shrink(raw: bytes, max_w: int = SHRINK_W) -> bytes:
    """太大就等比缩小再给模型。原图照旧落盘给用户看，这里只管送给模型那份。

    注意判据是**尺寸**不是文件大小：视觉 token 按像素面积算，一张纯色页
    PNG 可能才 15 KB，但 1280×900 照样烧一千多 token。所以缩了就一定用缩的，
    别因为「JPEG 反而比 PNG 大」退回去——那样等于白缩。

    没有 Pillow 就原样返回——少了这道优化不该让截图功能挂掉。
    """
    try:
        import io

        from PIL import Image
        im = Image.open(io.BytesIO(raw))
        if im.width <= max_w:
            return raw
        h = round(im.height * max_w / im.width)
        im = im.convert("RGB").resize((max_w, h), Image.LANCZOS)
        buf = io.BytesIO()
        im.save(buf, "PNG", optimize=True)
        return buf.getvalue()
    except Exception:                    # noqa: BLE001
        return raw


def _snap(full_page: bool = False, show: bool = True, note: str = "", cdp=None):
    """截一张存盘，show=True 时把图一起回传。

    t_shot 和「操作失败自动取证」共用这一处——失败现场到底长什么样，
    让模型自己看一眼比任何文字描述都准（选择器错了、元素被遮了、弹窗挡着）。
    cdp 传进来就用它：点完跟过新标签时，S.current() 未必还是刚那个页。
    """
    cdp = cdp or S.ensure()
    out_dir = Path(S.profile).parent / "browser"
    out_dir.mkdir(parents=True, exist_ok=True)
    name = time.strftime("shot-%Y%m%d-%H%M%S.png")
    path = out_dir / name
    r = cdp.call("Page.captureScreenshot",
                 {"format": "png", "captureBeyondViewport": bool(full_page)}, timeout=30)
    data = r.get("data")
    if not data:
        return note + "（想截张图，但浏览器没给图）"
    raw = base64.b64decode(data)
    path.write_bytes(raw)                 # 原图落盘，用户点开是要看清楚细节的
    kb = len(raw) // 1024
    title = ""
    try:
        title = cdp.eval(JS_TITLE) or ""
    except Exception:                    # noqa: BLE001
        pass
    text = f"{note}截图已存：{path}（{kb} KB" + (f"，{title}" if title else "") + "）"
    if not show:
        return text + "\n（这次没把图回传给我，只给了路径）"
    # 送给模型的那份能缩就缩；mime 跟着实际格式走，别让 png 的壳装 jpeg 的身子
    small = _shrink(raw)
    if small is raw:
        return {"text": text, "images": [{"mime": "image/png", "data": data}]}
    return {"text": text, "images": [{"mime": "image/jpeg",
                                      "data": base64.b64encode(small).decode()}]}


def t_shot(full_page: bool = False, show: bool = True):
    """截屏。show=True 时把图当作 MCP image content 一并回传，
    模型下一轮就能真看见这页长什么样；False 只给路径，省 token。
    """
    return _snap(full_page, show)


def t_back() -> str:
    cdp = S.ensure()
    cdp.eval("history.back()")
    time.sleep(1.2)
    return f"退回上一页：{cdp.eval(JS_TITLE) or ''}\n地址：{cdp.eval('location.href') or ''}"


def t_js(code: str = "") -> str:
    if not code.strip():
        return "要执行什么 JS？"
    cdp = S.ensure()
    v = cdp.eval(code, timeout=30, await_promise=True)
    if v is None:
        return "（执行完了，没有返回值）"
    if isinstance(v, (dict, list)):
        return json.dumps(v, ensure_ascii=False)[:4000]
    return str(v)[:4000]


# ---------------------------------------------------------------- 标签

def _tab_label(p: dict, i: int) -> str:
    url = (p.get("url") or "")[:90]
    title = (p.get("title") or "").strip()[:40] or "(无标题)"
    tid = (p.get("id") or "")[:4]
    return f"{i}. {title} — {url}" + (f"  [{tid}]" if tid else "")


def _pick_tab(ps: list, spec: str):
    """按序号（1 起）或标题/网址关键词挑一个标签。
    返回 (page, 错误说明)。挑不准就返回 None 并说清楚候选有哪些——
    挑错标签比报错更糟，模型会以为在操作 A，其实点的是 B。"""
    spec = (spec or "").strip()
    if not spec:
        return None, "要切到哪个？用编号（先调 tabs 看）或标题/网址的关键词。"
    s = spec.lstrip("#")
    if s.isdigit():
        i = int(s)
        if 1 <= i <= len(ps):
            return ps[i - 1], ""
        return None, f"没有第 {i} 个标签，现在一共 {len(ps)} 个。"
    low = s.lower()
    hit = [p for p in ps
           if low in (p.get("title") or "").lower() or low in (p.get("url") or "").lower()]
    if len(hit) == 1:
        return hit[0], ""
    if not hit:
        return None, f"没有标题或网址含「{spec}」的标签。"
    # 好几个都指向同一个地址（同一页面开了两份），切哪个都一样，别为这个卡住
    if len({p.get("url") or "" for p in hit}) == 1:
        return hit[0], ""
    return None, (f"「{spec}」匹配到 {len(hit)} 个不同的页面，说清楚点："
                  + "；".join(_tab_label(p, ps.index(p) + 1) for p in hit[:4]))


def t_tabs() -> str:
    ps = S.pages()
    if not ps:
        return "现在没有打开的网页标签（浏览器可能还没起，调 open 开一个）。"
    cur = S.page_of()
    cur_url = (cur or {}).get("webSocketDebuggerUrl")
    lines = []
    for i, p in enumerate(ps, 1):
        lines.append(_tab_label(p, i) + ("   ▶ 当前" if p.get("webSocketDebuggerUrl") == cur_url else ""))
    return (f"共 {len(ps)} 个标签（follow 用 switch_tab，编号或关键词都行）：\n"
            + "\n".join(lines))


def t_switch_tab(tab: str = "") -> str:
    cdp = S.ensure()
    ps = S.pages()
    if not ps:
        return "现在一个网页标签都没有，调 open 开一个。"
    page, err = _pick_tab(ps, tab)
    if not page:
        return err + "\n" + t_tabs()
    cur = S.page_of()
    if cur and cur.get("webSocketDebuggerUrl") == page.get("webSocketDebuggerUrl"):
        return f"已经在「{(page.get('title') or '').strip() or '(无标题)'}」这个标签上了。"
    try:
        cdp = S.attach(page)
    except Exception as e:                  # noqa: BLE001
        S.drop()
        return f"连不上这个标签（{type(e).__name__}），可能刚被关掉了。\n" + t_tabs()
    time.sleep(0.2)
    title = cdp.eval(JS_TITLE) or ""
    url = cdp.eval("location.href") or page.get("url") or ""
    head = (cdp.eval(JS_READ) or "").strip()[:600]
    out = f"切到「{title or '(无标题)'}」\n地址：{url}"
    if head:
        out += f"\n---\n{head}"
    memo = sites.render(_host_of(cdp))
    if memo:
        out += "\n\n" + memo
    return out


# ---------------------------------------------------------------- 下载 / 上传

DL_PART = (".crdownload", ".tmp", ".part")     # 还在下的临时文件，别当成品报


def _dl_dir() -> Path:
    d = S.downloads if S and getattr(S, "downloads", None) else Path("data/downloads")
    try:
        d.mkdir(parents=True, exist_ok=True)
    except Exception:                          # noqa: BLE001
        pass
    return d


def _dl_files(since: float = 0.0) -> list:
    """下载目录里 since 之后动过、且已经下完的文件：[(path, size)]。"""
    out = []
    d = _dl_dir()
    try:
        for f in d.iterdir():
            if not f.is_file() or f.name.lower().endswith(DL_PART):
                continue
            try:
                st = f.stat()
            except OSError:
                continue
            if st.st_mtime >= since and st.st_size > 0:
                out.append((f, st.st_size))
    except Exception:                          # noqa: BLE001
        return []
    out.sort(key=lambda x: x[0].stat().st_mtime, reverse=True)
    return out


def _human_size(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024.0
    return f"{n:.1f} GB"


def _wait_dl(t0: float, wait: float):
    """等文件落盘。返回 (path, size) 或 None。
    先松后紧地轮询：下载大多几秒内完，别一上来就死等满 wait 秒。"""
    end = time.time() + max(3.0, min(float(wait or 30), 300))
    while time.time() < end:
        got = _dl_files(t0)
        if got:
            path, size = got[0]
            # 大小连续两次不变才算下完（有的站点不带 .crdownload 后缀）
            time.sleep(0.6)
            try:
                if path.stat().st_size == size:
                    return path, size
            except OSError:
                pass
            continue
        time.sleep(0.5)
    return None


def t_download(selector: str = "", text: str = "", wait: int = 30) -> str:
    """点下载链接/按钮，把文件接回来，告诉你存哪了。"""
    if not selector and not text:
        return "要给 selector 或 text，说明点哪个来下载。"
    cdp = S.ensure()
    t0 = time.time()
    if not getattr(S, "_dl_ok", None):
        S.set_downloads()
    before = {f.name for f, _ in _dl_files(0)}

    info = cdp.eval(f"({JS_ACTIVATE})({js_literal(selector)}, {js_literal(text)})")
    if not info:
        return _snap(note=(f"页面上没找到要点的「{text or selector}」。"
                           "要是下载是自动开始的就再等等；否则看看这页该点哪：\n"))
    got = _wait_dl(t0, wait)
    if not got:
        fresh = [f.name for f, _ in _dl_files(t0) if f.name not in before]
        if fresh:
            return (f"点了「{info.get('text') or text or selector}」，目录里出现了 "
                    f"{', '.join(fresh)}，但 {wait}s 内还没下完。稍后用 downloads 再看一眼。")
        return (f"点了「{info.get('text') or text or selector}」（<{info.get('tag')}>），"
                f"但 {wait} 秒内没看到文件落盘。可能：① 它其实开了新标签/弹窗（用 tabs 看）；"
                "② 要登录或点了才允许下载（shot 看现场）；③ 这个链接本来就不是下载。")
    path, size = got
    head = ""
    if size < 200_000 and path.suffix.lower() in (
            ".txt", ".csv", ".json", ".md", ".log", ".html", ".htm", ".xml"):
        try:
            head = "\n--- 开头 ---\n" + path.read_text("utf-8", "replace")[:600]
        except Exception:                      # noqa: BLE001
            pass
    return (f"下载好了：{path.name}（{_human_size(size)}）\n"
            f"路径：{path}\n（要读全文用 read_file；目录里还有别的就调 downloads 看）{head}")


def t_downloads(limit: int = 20) -> str:
    """看下载目录里有什么。"""
    got = _dl_files(0)
    if not got:
        return f"下载目录还是空的：{_dl_dir()}"
    lines = []
    for f, size in got[:max(1, min(int(limit or 20), 100))]:
        lines.append(f"· {f.name}　{_human_size(size)}　{f.stat().st_mtime and time.strftime('%m-%d %H:%M', time.localtime(f.stat().st_mtime))}")
    more = f"\n…共 {len(got)} 个，只列了前 {len(lines)} 个。" if len(got) > len(lines) else ""
    return f"下载目录：{_dl_dir()}\n" + "\n".join(lines) + more


def t_upload(selector: str = "", files: str = "", append: bool = False) -> str:
    """把本地文件塞进页面的上传框（<input type=file>）。"""
    if not selector:
        return "要给 selector，指出哪个 input 是上传框（如 input[type=file] 或 #upload）。"
    if not files:
        return "要给 files：本地文件路径，多个用 ; 或换行隔开。"
    raw = [s.strip().strip('"') for s in
           str(files).replace("\n", ";").split(";")]
    paths = []
    for s in raw:
        if not s:
            continue
        p = Path(os.path.expandvars(os.path.expanduser(s)))
        if not p.is_absolute():
            p = (getattr(S, "downloads", Path(".")).parent.parent / p)
        try:
            p = p.resolve()
        except Exception:                      # noqa: BLE001
            pass
        if not p.is_file():
            return f"这个文件不存在：{p}（要传的是本机上的绝对路径）"
        paths.append(p)
    if not paths:
        return "没给有效的文件路径。"

    cdp = S.ensure()
    try:
        doc = cdp.call("DOM.getDocument", {"depth": -1, "pierce": True}, timeout=10)
        root = (doc.get("root") or {}).get("nodeId")
        nid = cdp.call("DOM.querySelector",
                       {"nodeId": root, "selector": selector}, timeout=10).get("nodeId")
    except Exception as e:                     # noqa: BLE001
        return f"找上传框失败（{type(e).__name__}：{e}）。"
    if not nid:
        return _snap(note=(f"这页上没有匹配「{selector}」的元素。"
                           "上传框可能是隐藏的、在 iframe 里、或者要点了某个按钮才出现：\n"))
    try:
        # append=True 时保留页面上已选的（多选上传框）；默认覆盖，避免越传越多
        if not append:
            try:
                cdp.call("DOM.setFileInputFiles",
                         {"files": [], "nodeId": nid}, timeout=10)
            except Exception:                  # noqa: BLE001
                pass
        cdp.call("DOM.setFileInputFiles",
                 {"files": [str(p) for p in paths], "nodeId": nid}, timeout=15)
    except Exception as e:                     # noqa: BLE001
        return f"塞文件失败（{type(e).__name__}：{e}）。"
    try:
        names = "、".join(f"{p.name}（{_human_size(p.stat().st_size)}）" for p in paths)
    except Exception:                          # noqa: BLE001
        names = "、".join(p.name for p in paths)
    shown = ""
    try:
        shown = cdp.eval("(() => {const el=document.querySelector("
                         + js_literal(selector) + ");"
                         "return el && el.files ? [...el.files].map(f=>f.name).join(', ') : '';})()") or ""
    except Exception:                          # noqa: BLE001
        pass
    out = f"塞进「{selector}」了：{names}（{len(paths)} 个）"
    if shown:
        out += f"\n页面现在认到的是：{shown}"
    return out + "\n（多数站点还要再点一下「上传 / 提交」才真的开始传；传完 verify=true 看一眼结果）"


def t_close_tab(tab: str = "") -> str:
    S.ensure()
    ps = S.pages()
    if not ps:
        return "现在没有可关的标签。"
    page, err = _pick_tab(ps, tab)
    if not page:
        return err + "\n" + t_tabs()
    if len(ps) == 1:
        return "只剩这一个标签了，关了就没页面可用了。要换页直接 open 别的地址。"
    name = (page.get("title") or "").strip() or (page.get("url") or "")[:60] or "(无标题)"
    try:
        S.close_page(page)
    except Exception as e:                  # noqa: BLE001
        return f"没关掉（{type(e).__name__}：{e}）。"
    time.sleep(0.3)
    left = S.pages()
    now = S.page_of()
    if now:
        cur = now.get("title") or now.get("url") or ""
    elif left:
        cur = "（当前没有连着的页，下次调用会自动接上一个）"
    else:
        cur = "（一个都不剩了）"
    return f"关掉了「{name}」。还剩 {len(left)} 个标签，现在是：{cur}"


TOOLS = {
    "open": {
        "fn": t_open,
        "desc": "打开网址（或用 new_tab=true 开新标签）。返回标题、最终地址和正文前 1200 字。"
                "不传 url 就报告当前页是什么。",
        "schema": {
            "type": "object",
            "properties": {
                "url": {"type": "string", "description": "网址，不带 http 也行"},
                "new_tab": {"type": "boolean", "description": "在新标签打开，默认 false"},
            },
        },
    },
    "read": {
        "fn": t_read,
        "desc": "读当前页面正文（纯文本）。默认取 main/article/正文区，没有就取 body。"
                "内容长就分段读：用 offset 接着上次的位置。",
        "schema": {
            "type": "object",
            "properties": {
                "max_chars": {"type": "integer", "description": "这次读多少字，默认 4000，最多 20000"},
                "offset": {"type": "integer", "description": "从第几个字开始，默认 0"},
                "selector": {"type": "string", "description": "只读某个元素，CSS 选择器，可选"},
            },
        },
    },
    "links": {
        "fn": t_links,
        "desc": "列出当前页的可点链接（文字 → 地址），用来挑下一步点哪个。可以按关键词过滤。",
        "schema": {
            "type": "object",
            "properties": {
                "limit": {"type": "integer", "description": "最多几条，默认 30"},
                "keyword": {"type": "string", "description": "只看标题或网址含这个词的"},
            },
        },
    },
    "click": {
        "fn": t_click,
        "desc": "点击页面上某个东西：给 selector（CSS）或 text（按钮/链接上的文字）。"
                "点完告诉你跳到了哪。**点不到时会自动截一张当前画面给你看**，"
                "照着那张图改用对的选择器重试。要点完确认效果（登录成功没、"
                "弹窗对不对），加 verify=true 直接看图，别靠猜。",
        "schema": {
            "type": "object",
            "properties": {
                "selector": {"type": "string", "description": "CSS 选择器，如 #submit、a.more"},
                "text": {"type": "string", "description": "元素上的文字，如「登录」「下一页」"},
                "verify": {"type": "boolean",
                           "description": "点完截一张图给我看效果，默认 false（省 token）"},
            },
        },
    },
    "fill": {
        "fn": t_fill,
        "desc": "往输入框/文本域里填字（会触发 input/change 事件，React 页面也认）。"
                "selector 可以用 CSS，也可以直接给 placeholder 的文字。"
                "**找不到输入框时会自动截一张画面给你看**；要确认字进对了框，加 verify=true。",
        "schema": {
            "type": "object",
            "properties": {
                "selector": {"type": "string", "description": "CSS 选择器，如 input[name=q]"},
                "text": {"type": "string", "description": "用 placeholder 或 aria-label 定位时的文字"},
                "value": {"type": "string", "description": "要填的内容"},
                "verify": {"type": "boolean",
                           "description": "填完截一张图给我看，默认 false"},
            },
            "required": ["value"],
        },
    },
    "shot": {
        "fn": t_shot,
        "desc": "给当前页面截屏。默认会把截图回传给我看（我能真看到这页的样子），"
                "适合点完、跳转后确认结果对不对；show=false 只给路径省 token。",
        "schema": {
            "type": "object",
            "properties": {
                "full_page": {"type": "boolean", "description": "截整页（含滚动部分），默认只截视口"},
                "show": {"type": "boolean", "description": "把图回传给我看，默认 true"},
            },
        },
    },
    "back": {
        "fn": t_back,
        "desc": "后退一页。",
        "schema": {"type": "object", "properties": {}},
    },
    "tabs": {
        "fn": t_tabs,
        "desc": "列出现在开着的标签页（编号、标题、地址，标出当前那个）。"
                "用 open(new_tab=true) 开了新页、或者怀疑点错页了，先看这个。",
        "schema": {"type": "object", "properties": {}},
    },
    "switch_tab": {
        "fn": t_switch_tab,
        "desc": "切到另一个标签页：给编号（tabs 里的）或标题/网址的关键词。"
                "切过去会告诉你那页是什么、并带上该站笔记。"
                "**开新标签之后一定要切回来确认在哪页**，否则会在错误的页面上点。",
        "schema": {
            "type": "object",
            "properties": {
                "tab": {"type": "string", "description": "编号（如 2）或标题/网址关键词"},
            },
            "required": ["tab"],
        },
    },
    "close_tab": {
        "fn": t_close_tab,
        "desc": "关掉一个标签页（编号或关键词）。剩最后一个时不让关。",
        "schema": {
            "type": "object",
            "properties": {
                "tab": {"type": "string", "description": "编号（如 2）或标题/网址关键词"},
            },
            "required": ["tab"],
        },
    },
    "download": {
        "fn": t_download,
        "desc": "点一个下载链接/按钮，把文件接到本地（存进 data\\downloads），"
                "回报存到哪、多大、文本类还带开头几行。比 click 更合适——click 只管点，"
                "不管文件下没下来。文件下来后可以直接 read_file 读。",
        "schema": {
            "type": "object",
            "properties": {
                "selector": {"type": "string", "description": "下载链接/按钮的 CSS 选择器"},
                "text": {"type": "string", "description": "或者按文字找，如「下载」「导出 CSV」"},
                "wait": {"type": "integer", "description": "最多等几秒，默认 30"},
            },
        },
    },
    "downloads": {
        "fn": t_downloads,
        "desc": "看下载目录里有哪些文件（名字、大小、时间）。要读之前下的东西先看这里拿路径。",
        "schema": {
            "type": "object",
            "properties": {
                "limit": {"type": "integer", "description": "最多列几个，默认 20"},
            },
        },
    },
    "upload": {
        "fn": t_upload,
        "desc": "把本机文件塞进页面的上传框（<input type=file>），不需要弹文件选择框。"
                "塞完多数站点还要再点一下「上传/提交」按钮才真的开始传。",
        "schema": {
            "type": "object",
            "properties": {
                "selector": {"type": "string",
                             "description": "上传框的选择器，如 input[type=file] 或 #upload"},
                "files": {"type": "string",
                          "description": "本地文件的绝对路径，多个用 ; 隔开"},
                "append": {"type": "boolean",
                           "description": "保留页面上已选的再加，默认 false（替换）"},
            },
            "required": ["selector", "files"],
        },
    },
    "js": {
        "fn": t_js,
        "desc": "在当前页执行一段 JS 并拿返回值（能改页面，属执行级操作）。"
                "click/fill 都不够用时才用这个。",
        "schema": {
            "type": "object",
            "properties": {"code": {"type": "string", "description": "要执行的 JS 表达式"}},
            "required": ["code"],
        },
    },
    "note_site": {
        "fn": t_note_site,
        "desc": "把这个站点上某个东西怎么找记下来（选择器 / 一句提示），下次打开这个站会自动带上，"
                "省掉重新摸一遍。同一个 key 再记一次就是改它。值得记的：搜索框、"
                "登录按钮、需要滚动才出来的区域、按钮其实是个没文字的图标这种坑。"
                "别记会变的东西（价格、正文、账号）。",
        "schema": {
            "type": "object",
            "properties": {
                "key": {"type": "string", "description": "这是什么东西，如「搜索框」「提交按钮」"},
                "selector": {"type": "string", "description": "能定位它的 CSS 选择器"},
                "tip": {"type": "string", "description": "一句人话提示，如「按钮上只有箭头，没有文字」"},
                "host": {"type": "string", "description": "记到别的站点时才填，默认记到当前页"},
            },
            "required": ["key"],
        },
    },
    "site_notes": {
        "fn": t_site_notes,
        "desc": "看笔记：默认看当前站点的，host=\"all\" 列出所有记过的站点。",
        "schema": {
            "type": "object",
            "properties": {
                "host": {"type": "string", "description": "站点域名，或 all 看全部"},
            },
        },
    },
    "search": {
        "fn": t_search,
        "desc": "浏览器内搜关键词，直接给搜索引擎结果页的前几条（标题 / 链接 / 摘要）。"
                "一步替代「开搜索站 → 填词 → 点搜索 → 列链接」。要打开哪条再用 follow_link。",
        "schema": {
            "type": "object",
            "properties": {
                "keyword": {"type": "string", "description": "要搜的关键词"},
                "limit": {"type": "integer", "description": "最多几条，默认 8，最多 20"},
                "engine": {"type": "string", "description": "搜索引擎，默认 bing（目前只接 bing）"},
            },
            "required": ["keyword"],
        },
    },
    "follow_link": {
        "fn": t_follow_link,
        "desc": "在当前页按关键词找链接并点开（列链接 + 点击一步）。多条命中先列候选不瞎点；"
                "唯一命中才直接点开，新标签会跟过去。要点完确认效果加 verify=true。",
        "schema": {
            "type": "object",
            "properties": {
                "keyword": {"type": "string", "description": "链接标题或网址里的关键词"},
                "verify": {"type": "boolean", "description": "点完截一张图给我看，默认 false"},
            },
            "required": ["keyword"],
        },
    },
    "fill_submit": {
        "fn": t_fill_submit,
        "desc": "填表单并点提交（填框 + 点按钮一步），用于登录 / 搜索 / 留言这类。"
                "提交按钮给文字或选择器；都不给就只填不提交。",
        "schema": {
            "type": "object",
            "properties": {
                "selector": {"type": "string", "description": "输入框 CSS 选择器（与 text 二选一）"},
                "text": {"type": "string", "description": "用 placeholder / aria-label 定位输入框"},
                "value": {"type": "string", "description": "要填的内容"},
                "submit_text": {"type": "string", "description": "提交按钮上的文字，如「登录」「搜索」"},
                "submit_selector": {"type": "string", "description": "提交按钮的 CSS 选择器（与 submit_text 二选一）"},
                "verify": {"type": "boolean", "description": "提交后截一张图给我看，默认 false"},
            },
            "required": ["value"],
        },
    },
}


# ---------------------------------------------------------------- MCP 协议

PROTOCOL = "2025-06-18"
SERVER_INFO = {"name": "browser", "version": "0.1"}


def send(obj):
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def reply(mid, result=None, error=None):
    msg = {"jsonrpc": "2.0", "id": mid}
    if error is not None:
        msg["error"] = error
    else:
        msg["result"] = result
    send(msg)


def tool_list():
    return [{"name": k,
             "description": v["desc"],
             "inputSchema": v["schema"]} for k, v in TOOLS.items()]


def handle(msg):
    mid = msg.get("id")
    method = msg.get("method")

    if method == "initialize":
        reply(mid, {"protocolVersion": PROTOCOL,
                    "capabilities": {"tools": {}},
                    "serverInfo": SERVER_INFO})
        return
    if method == "notifications/initialized" or (method or "").startswith("notifications/"):
        return
    if method == "ping":
        reply(mid, {})
        return
    if method == "tools/list":
        reply(mid, {"tools": tool_list()})
        return
    if method == "tools/call":
        p = msg.get("params") or {}
        name = p.get("name")
        args = p.get("arguments") or {}
        t = TOOLS.get(name)
        if not t:
            reply(mid, {"content": [{"type": "text", "text": f"没有这个工具：{name}"}],
                        "isError": True})
            return
        try:
            out = t["fn"](**args)
            content = []
            if isinstance(out, dict) and "images" in out:
                content.append({"type": "text", "text": str(out.get("text") or "")})
                for im in out.get("images") or []:
                    content.append({"type": "image",
                                    "data": im.get("data") or "",
                                    "mimeType": im.get("mime") or "image/png"})
            else:
                content.append({"type": "text", "text": str(out)})
            reply(mid, {"content": content})
        except TypeError as e:
            reply(mid, {"content": [{"type": "text",
                                     "text": f"参数不对：{e}"}], "isError": True})
        except Exception as e:                  # noqa: BLE001
            log(traceback.format_exc())
            reply(mid, {"content": [{"type": "text",
                                     "text": f"{type(e).__name__}: {e}"}], "isError": True})
        return

    reply(mid, error={"code": -32601, "message": f"不支持的方法 {method}"})


def main():
    global S
    # Windows 上 sys.stdin / sys.stdout 默认走系统码页（GBK），而客户端
    # core/mcp.py 收发钉的是 UTF-8。不校对的话，工具描述里的中文到了界面
    # 和模型手里就是「♦♦♦♦�」——模型看得见工具名、读不懂它是干什么的。
    for _s in (sys.stdin, sys.stdout, sys.stderr):
        try:
            _s.reconfigure(encoding="utf-8")
        except Exception:                              # noqa: BLE001
            pass
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=9222)
    ap.add_argument("--profile", default=str(Path(__file__).resolve().parent.parent
                                            / "data" / "browser-profile"))
    ap.add_argument("--browser", default="")
    ap.add_argument("--headless", action="store_true")
    a = ap.parse_args()

    S = State(a.port, Path(a.profile), a.browser, a.headless)
    log(f"browser server 起来：端口 {a.port}，profile {a.profile}")

    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except Exception:                       # noqa: BLE001
            log("收到不是 JSON 的一行，丢掉：", line[:120])
            continue
        try:
            handle(msg)
        except Exception:                       # noqa: BLE001
            log(traceback.format_exc())
            if msg.get("id") is not None:
                reply(msg["id"], error={"code": -32603, "message": "内部错误"})

    S.drop()


if __name__ == "__main__":
    main()
