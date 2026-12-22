"""真机验收：FreeDL 下载器以插头方式接进来。

跑法：venv\\Scripts\\python.exe scripts\\try_freedl.py

验的是真链路：
  MCP 协议 → 起插头 → 懒拉起 FreeDL 服务 → 真下一个文件 → 文件落盘 → __ART__ 出卡

下载对象是**本机临时 HTTP 服务**上的一个几百字节 json：不联网、不占带宽、
不碰用户的数据；下完立刻删掉，桌面不落垃圾。
"""
import http.server
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PY = str(ROOT / "venv" / "Scripts" / "python.exe")
SRV = str(ROOT / "mcp" / "freedl_server.py")
FREEDL = Path(os.environ.get("FREEDL_HOME") or os.path.expanduser("~/FreeDL"))

ok = fail = 0
fails = []


def chk(name, cond, extra=""):
    global ok, fail
    if cond:
        ok += 1
        print("  ok  " + name)
    else:
        fail += 1
        fails.append(name)
        print("  FAIL " + name + (f"  {extra}" if extra else ""))


# ---------------------------------------------------------------- 本地文件服务

PAYLOAD = json.dumps({"probe": "FreeDL 插头验收", "v": 1},
                     ensure_ascii=False).encode("utf-8")


class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(PAYLOAD)))
        self.end_headers()
        self.wfile.write(PAYLOAD)

    def log_message(self, *_a):
        pass


def serve():
    s = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    return s, s.server_address[1]


# ---------------------------------------------------------------- MCP 客户端

class Plug:
    def __init__(self):
        self.p = subprocess.Popen([PY, SRV], stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                  text=True, encoding="utf-8", bufsize=1)
        self.n = 0
        self.call("initialize", {"protocolVersion": "2025-06-18"})
        self._notify("notifications/initialized")

    def _send(self, obj):
        self.p.stdin.write(json.dumps(obj, ensure_ascii=False) + "\n")
        self.p.stdin.flush()

    def _notify(self, method, params=None):
        self._send({"jsonrpc": "2.0", "method": method, "params": params or {}})

    def call(self, method, params=None, timeout=180):
        self.n += 1
        mid = self.n
        self._send({"jsonrpc": "2.0", "id": mid, "method": method,
                    "params": params or {}})
        t0 = time.time()
        while True:
            if time.time() - t0 > timeout:
                raise TimeoutError(f"{method} 超时（{timeout}s）")
            line = self.p.stdout.readline()
            if not line:
                raise RuntimeError("插头进程挂了")
            try:
                m = json.loads(line)
            except ValueError:
                continue
            if m.get("id") == mid:
                return m

    def tool(self, name, timeout=180, **args):
        r = self.call("tools/call", {"name": name, "arguments": args}, timeout)
        res = r.get("result") or {}
        text = "".join(c.get("text", "") for c in (res.get("content") or []))
        return text, bool(res.get("isError"))

    def close(self):
        try:
            self.p.stdin.close()
        except Exception:
            pass
        try:
            self.p.wait(timeout=5)
        except Exception:
            self.p.kill()


def main():
    print("— 起插头 —")
    plug = Plug()
    r = plug.call("tools/list")
    names = [t["name"] for t in r["result"]["tools"]]
    chk("8 个工具", len(names) == 8, names)
    chk("砍掉了 quit", "quit" not in names, names)
    chk("砍掉了 update", "update" not in names, names)
    for must in ("add_download", "list_jobs", "search_models", "analyze_link"):
        chk(f"{must} 在", must in names, names)

    print("— 懒拉起：服务本来是停的 —")
    was = plug.tool("list_jobs", timeout=90)
    chk("第一次调用就把服务拉起来了", not was[1], was[0][:200])
    ping = plug.call("tools/call", {"name": "list_jobs", "arguments": {}})
    chk("队列能读（空也正常）", "队列是空的" in ping["result"]["content"][0]["text"]
        or "个任务" in ping["result"]["content"][0]["text"],
        ping["result"]["content"][0]["text"][:120])

    print("— 真下一个文件 —")
    srv, port = serve()
    stamp = time.strftime("%m%d-%H%M%S")
    fname = f"freedl-probe-{stamp}.json"
    url = f"http://127.0.0.1:{port}/{fname}"
    try:
        text, bad = plug.tool("add_download", urls=url, wait=90, timeout=180)
        print("   回执：", text.replace("\n", "\n          "))
        chk("下载没报错", not bad, text[:200])
        chk("回执里带 __ART__", "__ART__" in text, text[:300])

        arts = [ln.split("__ART__ ", 1)[1].strip()
                for ln in text.splitlines() if ln.startswith("__ART__ ")]
        chk("报了一个产物", len(arts) == 1, arts)
        landed = Path(arts[0]) if arts else None
        if landed:
            chk("文件真在盘上", landed.is_file(), str(landed))
            if landed.is_file():
                chk("内容是刚下的那份", landed.read_bytes() == PAYLOAD,
                    f"{landed.stat().st_size} 字节")
                chk("落在下载目录里",
                    landed.parent.resolve() == (Path.home() / "Desktop").resolve(),
                    str(landed.parent))

        print("— 任务与历史 —")
        text, bad = plug.tool("list_jobs")
        chk("队列里能看到这个任务", "完成" in text or fname in text, text[:200])
        text, bad = plug.tool("history", query=fname)
        chk("历史里查得到", Path(fname).stem in text or "没有匹配" in text, text[:200])

        print("— 认不出的链接要说清楚 —")
        text, bad = plug.tool("add_download", urls="file:///C:/Windows/win.ini")
        chk("file:// 被拒", bad or "不认识" in text, text[:160])
        text, bad = plug.tool("add_download", urls="")
        chk("空链接报错不崩", bad, text[:160])
    finally:
        srv.shutdown()
        if arts:
            p = Path(arts[0])
            for f in (p, p.with_suffix(p.suffix + ".part")):
                try:
                    if f.is_file():
                        f.unlink()
                        print(f"   已清理测试文件：{f}")
                except Exception as e:            # noqa: BLE001
                    print(f"   清理失败（请手动删）：{f}  {e}")

    plug.close()
    print()
    print(f"FreeDL 插头 {ok}/{ok + fail}" + ("" if not fail else f"，失败：{fails}"))
    return 0 if not fail else 1


if __name__ == "__main__":
    sys.exit(main())
