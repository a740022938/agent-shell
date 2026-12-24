"""MCP 客户端：把外部的 MCP server 接成自家工具。

只实现真正用得上的三件事——**握手、列工具、调工具**。传输只做 stdio
（拉起子进程，每行一个 JSON-RPC），因为本机服务都是本地进程；HTTP 那套要会话、
要鉴权，个人自用没必要。

协议要点（MCP 2025-06-18）：
    → initialize            ← {protocolVersion, capabilities, serverInfo}
    → notifications/initialized   （通知，没有 id，不等回复）
    → tools/list            ← {tools: [{name, description, inputSchema}]}
    → tools/call            ← {content: [{type:"text", text}], isError}

为什么不引官方 SDK：stdio 分帧就是「一行一条 JSON」，一个读线程 + 一个 pending 表
就够了，比拉进 pydantic / anyio / httpx 一堆依赖划算，也符合本项目「内核纯标准库」。
"""
import base64
import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

PROTOCOL = "2025-06-18"
CLIENT_INFO = {"name": "agent-shell", "version": "0.1"}
DEFAULT_CALL_TIMEOUT = 120
HANDSHAKE_TIMEOUT = 30
NAME_MAX = 64

_SAFE = re.compile(r"[^A-Za-z0-9_-]")


class MCPError(Exception):
    pass


def wire_name(server: str, tool: str) -> str:
    """服务端工具名 → 能给模型看的函数名。

    OpenAI 的 function name 只允许 [A-Za-z0-9_-] 且不超 64 字，
    中文服务名/工具名会被压成下划线；原始对应关系存在 Tool.meta 里。
    """
    raw = f"mcp__{server}__{tool}"
    name = _SAFE.sub("_", raw)
    if len(name) > NAME_MAX:
        # 保头保尾，中间的哈希用时间戳没意义，用 index 更稳
        name = name[: NAME_MAX - 9] + "~" + str(abs(hash(raw)) % 100000).zfill(5)
    return name


class Server:
    """一个 MCP server 进程。懒启动：第一次真要用了才拉。"""

    def __init__(self, name: str, spec: dict, log_dir: Path = None):
        self.name = name
        self.spec = dict(spec or {})
        self.log_dir = Path(log_dir) if log_dir else None
        self.proc = None
        self.info = {}
        self.tools = []                 # 服务端原样的工具清单
        self.last_error = ""
        self._id = 0
        self._pending = {}
        self._lock = threading.Lock()
        self._reader = None
        self._dead = threading.Event()
        self._gen = 0                    # 第几代进程：旧进程的读线程不许碰新进程的请求

    # ---------- 配置读取 ----------

    @property
    def command(self) -> str:
        return self.spec.get("command") or ""

    @property
    def args(self) -> list:
        return list(self.spec.get("args") or [])

    @property
    def timeout(self) -> float:
        try:
            return float(self.spec.get("timeout") or DEFAULT_CALL_TIMEOUT)
        except (TypeError, ValueError):
            return DEFAULT_CALL_TIMEOUT

    def _log_path(self) -> Path:
        d = self.log_dir or Path(".")
        d.mkdir(parents=True, exist_ok=True)
        return d / f"mcp-{_SAFE.sub('_', self.name)}.log"

    # ---------- 进程 ----------

    def alive(self) -> bool:
        return bool(self.proc) and self.proc.poll() is None

    def start(self) -> None:
        if self.alive():
            return
        if not self.command:
            raise MCPError(f"server「{self.name}」没配 command")
        env = dict(os.environ)
        env.update({str(k): str(v) for k, v in (self.spec.get("env") or {}).items()})
        kwargs = {
            "stdin": subprocess.PIPE,
            "stdout": subprocess.PIPE,
            "stderr": subprocess.PIPE,
            "env": env,
            "cwd": self.spec.get("cwd") or None,
        }
        if sys.platform == "win32":
            kwargs["creationflags"] = 0x08000000          # 不弹黑框
        try:
            self.proc = subprocess.Popen([self.command, *self.args], **kwargs)
        except FileNotFoundError:
            raise MCPError(f"找不到命令：{self.command}")
        except Exception as e:                            # noqa: BLE001
            raise MCPError(f"拉不起来：{type(e).__name__}: {e}")

        self._dead.clear()
        self._pending.clear()
        self._gen += 1
        gen = self._gen
        self._reader = threading.Thread(target=self._read_loop, args=(gen, self.proc),
                                        daemon=True)
        self._reader.start()
        threading.Thread(target=self._err_loop, args=(self.proc,), daemon=True).start()

    def _read_loop(self, gen: int, proc) -> None:
        out = proc.stdout
        while True:
            try:
                line = out.readline()
            except Exception:                             # noqa: BLE001
                break
            if not line:
                break
            s = line.decode("utf-8", "replace").strip()
            if not s:
                continue
            try:
                msg = json.loads(s)
            except json.JSONDecodeError:
                continue                                  # 服务端往 stdout 打日志的，忽略
            if not isinstance(msg, dict):
                continue
            if "id" in msg and ("result" in msg or "error" in msg):
                q = self._pending.pop(msg.get("id"), None)
                if q is not None:
                    q.put(msg)
            # 服务端发来的请求/通知（sampling、logging 之类）一律不应答：
            # 我们没声明这些能力，正常实现不会真发。
        if gen != self._gen:
            return                                        # 旧那一代退出了，别管现在的事
        self._dead.set()
        for rid, q in list(self._pending.items()):
            q.put({"id": rid, "error": {"message": "server 进程已退出"}})
        self._pending.clear()

    def _err_loop(self, proc) -> None:
        path = self._log_path()
        try:
            with path.open("ab") as f:
                f.write(f"\n===== {time.strftime('%Y-%m-%d %H:%M:%S')} start "
                        f"{self.command} {' '.join(self.args)} =====\n".encode("utf-8"))
                for line in proc.stderr:
                    f.write(line)
                    f.flush()
        except Exception:                                 # noqa: BLE001
            pass

    def close(self) -> None:
        p = self.proc
        self.proc = None
        self._gen += 1                                    # 让旧读线程失效
        if not p:
            return
        pid = p.pid
        try:
            p.terminate()
            p.wait(timeout=3)
        except Exception:                                 # noqa: BLE001
            try:
                p.kill()
            except Exception:                             # noqa: BLE001
                pass
        # 优雅退出后仍没散：按进程树杀透，别留孙进程孤儿
        try:
            if p.poll() is None:
                from . import execproc
                execproc.kill_tree(pid)
        except Exception:                                 # noqa: BLE001
            pass

    # ---------- JSON-RPC ----------

    def _write(self, msg: dict) -> None:
        if not self.alive():
            raise MCPError(f"server「{self.name}」没在跑")
        line = json.dumps(msg, ensure_ascii=False) + "\n"
        try:
            self.proc.stdin.write(line.encode("utf-8"))
            self.proc.stdin.flush()
        except Exception as e:                            # noqa: BLE001
            raise MCPError(f"写不进 server：{e}")

    def _next_id(self) -> int:
        with self._lock:
            self._id += 1
            return self._id

    def request(self, method: str, params: dict = None, timeout: float = None) -> dict:
        rid = self._next_id()
        q = queue.Queue(maxsize=1)
        self._pending[rid] = q
        self._write({"jsonrpc": "2.0", "id": rid, "method": method, "params": params or {}})
        try:
            msg = q.get(timeout=timeout or self.timeout)
        except queue.Empty:
            self._pending.pop(rid, None)
            raise MCPError(f"{method} 超时（{timeout or self.timeout:.0f}s）")
        if "error" in msg:
            err = msg.get("error") or {}
            raise MCPError(f"{method} 失败：{err.get('message') or err}")
        return msg.get("result") or {}

    def notify(self, method: str, params: dict = None) -> None:
        self._write({"jsonrpc": "2.0", "method": method, "params": params or {}})

    # ---------- 协议动作 ----------

    def handshake(self) -> dict:
        if not self.alive():
            self.start()
        res = self.request("initialize", {
            "protocolVersion": PROTOCOL,
            "capabilities": {},                            # 我们不给 sampling / roots
            "clientInfo": CLIENT_INFO,
        }, timeout=HANDSHAKE_TIMEOUT)
        self.info = res or {}
        self.notify("notifications/initialized")
        return self.info

    def ensure(self) -> None:
        """要用之前调：没跑就拉起来并握手。"""
        if self.alive() and self.info:
            return
        if self.alive():
            self.close()
        self.handshake()

    def list_tools(self) -> list:
        self.ensure()
        res = self.request("tools/list", {}, timeout=HANDSHAKE_TIMEOUT)
        self.tools = res.get("tools") or []
        return self.tools

    def call(self, tool: str, arguments: dict = None, timeout: float = None) -> tuple:
        """返回 (文本, 是否错误, 图片附件 id 列表)。

        图片走 attach 仓库：这里只把 id 塞进文本，真正展开成 data URI 是
        client 发请求那一刻的事（见 attach.expand）。否则一张截图几 MB 的
        base64 会一路躺在消息里，会话文件和上下文估算全被拖垮。
        """
        self.ensure()
        res = self.request("tools/call", {"name": tool, "arguments": arguments or {}},
                           timeout=timeout or self.timeout)
        is_err = bool(res.get("isError"))
        texts, images = [], []
        for item in res.get("content") or []:
            if not isinstance(item, dict):
                continue
            t = item.get("type")
            if t == "text":
                texts.append(item.get("text") or "")
            elif t == "image":
                att = _save_image(item)
                if att:
                    images.append(att)
                    # 光给标记模型不知道自己拿到了图，会反复重截；把话说白
                    texts.append(f"[[attach:att://{att}]]（这张图已经附在你这边了，能直接看）")
                else:
                    texts.append("[图片存不下来，跳过]")
            elif t == "resource":
                r = item.get("resource") or {}
                texts.append(f"[资源 {r.get('uri') or ''}]")
            else:
                texts.append(f"[{t or '未知内容'}]")
        text = ("\n".join(texts).strip() or "(server 没返回文字)")
        return (text, is_err, images)


_MIME_EXT = {"image/png": ".png", "image/jpeg": ".jpg", "image/jpg": ".jpg",
             "image/webp": ".webp", "image/gif": ".gif", "image/bmp": ".bmp"}


def _save_image(item: dict) -> str:
    """MCP 的 image content（base64）落进附件仓库，返回附件 id。

    存不下来就当没有——一张图片存不下不该让整轮任务崩掉。
    """
    try:
        raw = item.get("data") or ""
        if not raw:
            return ""
        ext = _MIME_EXT.get(str(item.get("mimeType") or "").lower(), ".png")
        data = base64.b64decode(raw)
        if len(data) < 64:                 # 空图或坏图，别当附件塞进去
            return ""
        from . import attach
        return attach.save_bytes(data, ext)
    except Exception:
        return ""


class Manager:
    """一串 server 的统一入口：加载、注册工具、关掉。"""

    def __init__(self):
        self.servers = {}
        self.errors = []

    def load(self, cfg: dict, log_dir: Path = None) -> list:
        """按配置建 server 对象并尽量握手。返回错误列表（不抛）。"""
        from .tools import registry

        spec_all = (cfg.get("mcp") or {}).get("servers") or {}
        self.errors = []
        for name, spec in spec_all.items():
            if not isinstance(spec, dict):
                continue
            srv = Server(name, spec, log_dir)
            self.servers[name] = srv
            if not spec.get("enabled", True):
                continue
            try:
                srv.handshake()
                srv.list_tools()
            except MCPError as e:
                srv.last_error = str(e)
                self.errors.append(f"{name}: {e}")
                srv.close()
                continue
            except Exception as e:                        # noqa: BLE001
                srv.last_error = f"{type(e).__name__}: {e}"
                self.errors.append(f"{name}: {srv.last_error}")
                srv.close()
                continue
            self._register(name, srv, spec, registry)
        return self.errors

    def _register(self, name: str, srv: Server, spec: dict, registry) -> None:
        allow = set(spec.get("allow") or [])
        deny = set(spec.get("deny") or [])
        mode = spec.get("mode") or "read"
        # 个别工具单独提权：{"browser_click": "write"}。整台 server 提权太粗，
        # 读页面和点按钮的风险差得远，按工具分开更实在。
        per_tool = {str(k): str(v) for k, v in (spec.get("tool_modes") or {}).items()}
        per_tool_to = {str(k): float(v) for k, v in (spec.get("tool_timeouts") or {}).items()}
        for t in srv.tools:
            tname = t.get("name")
            if not tname:
                continue
            if allow and tname not in allow:
                continue
            if tname in deny:
                continue
            wire = wire_name(name, tname)
            desc = (t.get("description") or "").strip() or f"{name} 提供的 {tname}"
            if len(desc) > 900:
                desc = desc[:900] + "…"
            schema = t.get("inputSchema") or {"type": "object", "properties": {}}
            tmode = per_tool.get(tname) or per_tool.get(wire) or mode
            t_timeout = (per_tool_to.get(tname) or per_tool_to.get(wire)
                         or getattr(srv, "timeout", None))
            registry.register_remote(
                name=wire,
                description=desc,
                parameters=schema,
                func=self._caller(srv, tname),
                mode=tmode,
                group=f"mcp:{name}",
                meta={"server": name, "tool": tname, "wire": wire},
                timeout=t_timeout,
            )

    @staticmethod
    def _caller(srv: Server, tool_name: str):
        def call(**kwargs):
            text, is_err, _imgs = srv.call(tool_name, kwargs)
            return text if not is_err else f"（工具报错）{text}"
        return call

    def close(self) -> None:
        for s in self.servers.values():
            s.close()
        self.servers = {}
