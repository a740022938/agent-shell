"""一个示例 MCP server：告诉你怎么自己造一个，也用来给 Agent Shell 做真机验证。

它只做三件无害的事（看信息，不改任何东西）。要加自己的工具，照抄 TOOLS 那一段，
在 call_tool() 里加一个分支就行。

启动方式（Agent Shell 的 config.json → mcp.servers.demo）：
    D:\\agent-shell\\venv\\Scripts\\python.exe D:\\agent-shell\\mcp\\demo_server.py

协议：stdio，每行一个 JSON-RPC 2.0 消息。日志一律走 stderr，
stdout 只许放协议消息，否则客户端解析会乱。
"""
import json
import platform
import shutil
import sys
import time


TOOLS = [
    {
        "name": "sys_info",
        "description": "报一下这台机器的基本情况：系统、Python 版本、CPU 核数、内存和磁盘余量。",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "disk_free",
        "description": "查某个盘还剩多少空间。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "drive": {"type": "string", "description": "盘符，如 D: 或 D:\\，默认 C:"}
            },
        },
    },
    {
        "name": "now",
        "description": "服务器进程自己的当前时间（带时区偏移和 Unix 时间戳）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "fmt": {"type": "string", "description": "strftime 格式，默认 %Y-%m-%d %H:%M:%S"}
            },
        },
    },
]


def call_tool(name, args):
    args = args or {}
    if name == "sys_info":
        total, used, free = shutil.disk_usage("C:\\")
        return (f"系统：{platform.system()} {platform.release()} {platform.machine()}\n"
                f"Python：{platform.python_version()}\n"
                f"CPU 核数：{__import__('os').cpu_count()}\n"
                f"C 盘：共 {total // 2**30} GB，剩 {free // 2**30} GB")
    if name == "disk_free":
        drive = (args.get("drive") or "C:").strip()
        if not drive.endswith("\\"):
            drive += "\\"
        try:
            total, used, free = shutil.disk_usage(drive)
        except OSError as e:
            return f"读不到 {drive}：{e}"
        return f"{drive} 共 {total // 2**30} GB，已用 {used // 2**30} GB，剩 {free // 2**30} GB"
    if name == "now":
        fmt = args.get("fmt") or "%Y-%m-%d %H:%M:%S"
        try:
            s = time.strftime(fmt)
        except Exception:                                  # noqa: BLE001
            s = time.strftime("%Y-%m-%d %H:%M:%S")
        off = -time.timezone // 3600
        return f"{s}（UTC{off:+d}，Unix {int(time.time())}）"
    raise KeyError(name)


def reply(mid, result=None, error=None):
    msg = {"jsonrpc": "2.0", "id": mid}
    if error is not None:
        msg["error"] = error
    else:
        msg["result"] = result
    sys.stdout.write(json.dumps(msg, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def main():
    # Windows 上 sys.stdin / sys.stdout 默认走系统码页（GBK），而客户端
    # core/mcp.py 收发钉的是 UTF-8。不校对的话，工具描述里的中文到了界面
    # 和模型手里就是「♦♦♦♦�」——模型看得见工具名、读不懂它是干什么的。
    for _s in (sys.stdin, sys.stdout):
        try:
            _s.reconfigure(encoding="utf-8")
        except Exception:                              # noqa: BLE001
            pass
    print("demo MCP server 起来了", file=sys.stderr, flush=True)
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue
        mid = msg.get("id")
        method = msg.get("method")
        if method is None:                                 # 客户端发来的响应，不关我们事
            continue

        if method == "initialize":
            reply(mid, {
                "protocolVersion": msg.get("params", {}).get("protocolVersion")
                                   or "2025-06-18",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "demo", "version": "0.1"},
            })
        elif method == "notifications/initialized":
            continue
        elif method == "ping":
            reply(mid, {})
        elif method == "tools/list":
            reply(mid, {"tools": TOOLS})
        elif method == "tools/call":
            p = msg.get("params") or {}
            name = p.get("name")
            try:
                text = call_tool(name, p.get("arguments") or {})
            except KeyError:
                reply(mid, error={"code": -32602, "message": f"没有这个工具：{name}"})
            except Exception as e:                         # noqa: BLE001
                reply(mid, {"content": [{"type": "text", "text": f"{type(e).__name__}: {e}"}],
                            "isError": True})
            else:
                reply(mid, {"content": [{"type": "text", "text": text}], "isError": False})
        else:
            reply(mid, error={"code": -32601, "message": f"不支持的方法：{method}"})


if __name__ == "__main__":
    main()
