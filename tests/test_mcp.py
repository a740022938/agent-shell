"""MCP 客户端测试：全程本地进程，不碰网络、不碰真配置。

用一个行为可控的假 server（MOCK_MODE=ok/slow/crash）把该炸的地方都炸一遍。
"""
import json
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, ".")
ROOT = Path(__file__).resolve().parent.parent

from core import mcp                                        # noqa: E402
from core import attach                                      # noqa: E402
import core.tools as tools                                  # noqa: E402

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


TMP = Path(tempfile.mkdtemp(prefix="mcptest-"))
SERVER = TMP / "mock_server.py"
SERVER.write_text('''
import json, os, sys, time

MODE = os.environ.get("MOCK_MODE", "ok")
TOOLS = [
    {"name": "echo", "description": "原样返回",
     "inputSchema": {"type": "object",
                     "properties": {"text": {"type": "string"}}, "required": ["text"]}},
    {"name": "boom", "description": "总是报错", "inputSchema": {"type": "object", "properties": {}}},
    {"name": "pic", "description": "回一张图（模拟截图）", "inputSchema": {"type": "object", "properties": {}}},
    {"name": "秘密工具", "description": "名字里带中文", "inputSchema": {"type": "object", "properties": {}}},
]

PNG = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="

def reply(mid, result=None, error=None):
    m = {"jsonrpc": "2.0", "id": mid}
    if error is not None: m["error"] = error
    else: m["result"] = result
    sys.stdout.write(json.dumps(m, ensure_ascii=False) + "\\n")
    sys.stdout.flush()

print("mock 起来了，模式", MODE, file=sys.stderr, flush=True)
for line in sys.stdin:
    line = line.strip()
    if not line: continue
    try: msg = json.loads(line)
    except json.JSONDecodeError: continue
    mid, method = msg.get("id"), msg.get("method")
    if method is None: continue
    if method == "initialize":
        reply(mid, {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}},
                    "serverInfo": {"name": "mock", "version": "9.9"}})
    elif method == "notifications/initialized":
        continue
    elif method == "tools/list":
        reply(mid, {"tools": TOOLS})
    elif method == "tools/call":
        p = msg.get("params") or {}
        name = p.get("name")
        if MODE == "slow":
            time.sleep(4)
        if MODE == "crash":
            sys.exit(7)
        if name == "echo":
            reply(mid, {"content": [{"type": "text",
                                     "text": "echo:" + str((p.get("arguments") or {}).get("text"))}],
                        "isError": False})
        elif name == "boom":
            reply(mid, {"content": [{"type": "text", "text": "炸了"}], "isError": True})
        elif name == "pic":
            reply(mid, {"content": [{"type": "text", "text": "截好了"},
                                    {"type": "image", "data": PNG, "mimeType": "image/png"}],
                        "isError": False})
        elif name == "秘密工具":
            reply(mid, {"content": [{"type": "text", "text": "中文名也能调"}], "isError": False})
        else:
            reply(mid, error={"code": -32602, "message": "没有这个工具"})
    else:
        reply(mid, error={"code": -32601, "message": "不支持"})
''', encoding="utf-8")

PY = sys.executable


def spec(mock="ok", **kw):
    """mock 是假 server 的行为；kw 里才放真实的 spec 字段（mode/timeout/enabled…）。"""
    s = {"command": PY, "args": [str(SERVER)], "env": {"MOCK_MODE": mock},
         "mode": "read", "timeout": 10}
    s.update(kw)
    return s


print("— 名字清洗 —")
chk("普通名直接拼", mcp.wire_name("demo", "now") == "mcp__demo__now")
cn = mcp.wire_name("本地", "秘密工具")
chk("中文被压成下划线", cn.startswith("mcp__") and set(cn[5:]) == {"_"}, cn)
long_wire = mcp.wire_name("x" * 40, "y" * 40)
chk("超长名被截到 64 以内", len(long_wire) <= 64, len(long_wire))
chk("截断后仍然带服务名前缀", long_wire.startswith("mcp__xxx"), long_wire[:12])
chk("名字里只剩合法字符",
    all(c.isalnum() or c in "_-~" for c in long_wire), long_wire)

print("— 握手与列工具 —")
srv = mcp.Server("mock", spec(), TMP)
info = srv.handshake()
chk("拿到 serverInfo", info.get("serverInfo", {}).get("name") == "mock", info)
chk("协议版本对上", info.get("protocolVersion") == "2025-06-18", info)
tools_list = srv.list_tools()
chk("工具数量对", len(tools_list) == 4, len(tools_list))
chk("inputSchema 原样保留",
    tools_list[0]["inputSchema"]["properties"]["text"]["type"] == "string")

print("— 调用 —")
text, is_err, imgs = srv.call("echo", {"text": "你好"})
chk("正常返回", text == "echo:你好" and is_err is False, (text, is_err))
chk("纯文字调用没有图", imgs == [], imgs)
text, is_err, _ = srv.call("boom", {})
chk("工具报错被标出来", is_err is True and "炸了" in text, (text, is_err))

print("— 图片内容 —")
text, is_err, imgs = srv.call("pic", {})
chk("图被存成附件", len(imgs) == 1 and len(imgs[0]) == 16, imgs)
chk("文本保留 server 的原话", "截好了" in text, text)
chk("文本里带 attach 标记", f"[[attach:att://{imgs[0]}]]" in text, text)
chk("附件文件真的落盘", attach.path_of(imgs[0]) is not None)
_, _, again = srv.call("pic", {})
chk("同一张图去重成同一个 id", again == imgs, (imgs, again))
try:
    srv.call("不存在", {})
    chk("调不存在的工具会抛", False)
except mcp.MCPError as e:
    chk("调不存在的工具会抛", "没有这个工具" in str(e), str(e))

print("— 超时 —")
slow = mcp.Server("slow", spec("slow", timeout=1), TMP)
slow.handshake()
t0 = time.time()
try:
    slow.call("echo", {"text": "x"})
    chk("超时会抛错", False)
except mcp.MCPError as e:
    chk("超时会抛错", "超时" in str(e), str(e))
chk("超时没等太久", time.time() - t0 < 3.5, time.time() - t0)
slow.close()

print("— 进程崩了 —")
crash = mcp.Server("crash", spec("crash"), TMP)
crash.handshake()
try:
    crash.call("echo", {"text": "x"})
    chk("崩了会抛错", False)
except mcp.MCPError as e:
    chk("崩了会抛错", "退出" in str(e) or "没在跑" in str(e), str(e))
time.sleep(0.3)
chk("崩了以后进程确实没了", crash.alive() is False)
# 这个假 server 是「每次 tools/call 都自杀」，所以重启只能验握手和列工具
chk("崩了以后能自己重启并重新握手",
    crash.alive() is False and len(crash.list_tools()) == 4)
crash.close()

print("— 命令不存在 —")
bad = mcp.Server("bad", {"command": str(TMP / "没有这个.exe"), "args": []}, TMP)
try:
    bad.handshake()
    chk("找不到命令会抛", False)
except mcp.MCPError as e:
    chk("找不到命令会抛", "找不到命令" in str(e), str(e))

print("— 注册进工具表 —")
tools.load_builtin()
cfg = {"work_dir": ".", "access": "standard",
       "mcp": {"servers": {
           "mk": spec(),
           "off": spec(enabled=False),
           "only": spec(allow=["echo"]),
           "notme": spec(deny=["boom"]),
       }}}
tools.configure(cfg)
mgr = mcp.Manager()
errs = mgr.load(cfg, TMP)
chk("加载没报错", errs == [], errs)
chk("三个工具都注册了",
    all(n in tools.REGISTRY for n in ("mcp__mk__echo", "mcp__mk__boom")), list(tools.REGISTRY))
chk("中文名工具也能注册", "mcp__mk________" in tools.REGISTRY or
    any(t.meta.get("tool") == "秘密工具" for t in tools.REGISTRY.values()))
chk("禁用掉的 server 没注册",
    not any(t.meta.get("server") == "off" for t in tools.REGISTRY.values()))
chk("allow 只放行一个",
    [t.meta["tool"] for t in tools.REGISTRY.values() if t.meta.get("server") == "only"] == ["echo"])
chk("deny 排掉一个",
    [t.meta["tool"] for t in tools.REGISTRY.values() if t.meta.get("server") == "notme"] == ["echo", "pic", "秘密工具"],
    [t.meta["tool"] for t in tools.REGISTRY.values() if t.meta.get("server") == "notme"])
chk("分组带 server 名", tools.REGISTRY["mcp__mk__echo"].group == "mcp:mk")
chk("默认按只读处理", tools.REGISTRY["mcp__mk__echo"].mode == "read")
chk("meta 记着原名", tools.REGISTRY["mcp__mk__echo"].meta["tool"] == "echo")
chk("走 registry.call 也能用",
    tools.call("mcp__mk__echo", {"text": "走闸门"}) == "echo:走闸门")
chk("工具报错时前缀标明",
    tools.call("mcp__mk__boom", {}).startswith("（工具报错）"))

print("— 拔插与缺失降级 —")
cfg2 = {"work_dir": ".", "access": "standard",
        "mcp": {"servers": {
            "ok2": spec(),
            "broken": {"command": str(TMP / "nope.exe"), "args": [], "mode": "read"},
            "off2": spec(enabled=False),
        }}}
mgr2 = mcp.Manager()
errs = mgr2.load(cfg2, TMP)
chk("加载不抛、坏 server 的错误被记下", len(errs) == 1 and "broken" in errs[0], errs)
chk("坏 server 没注册任何工具",
    not any(t.meta.get("server") == "broken" for t in tools.REGISTRY.values()))
chk("停用 server 没注册任何工具",
    not any(t.meta.get("server") == "off2" for t in tools.REGISTRY.values()))
chk("好 server 工具正常在册",
    any(t.meta.get("server") == "ok2" for t in tools.REGISTRY.values()))

from core.tools import dispatch  # noqa: E402
res = dispatch.run("mcp__broken__echo", {"text": "x"})
chk("缺失 server 上的工具调用结构化失败、不抛崩",
    res["ok"] is False and bool(res["output"]), (res["ok"], res["output"][:60]))
mgr2.close()

print("— 权限档 —")
tools.configure({**cfg, "access": "read"})
chk("只读档也能用 MCP 只读工具",
    tools.REGISTRY["mcp__mk__echo"].blocked_reason() is None)
tools.configure({**cfg, "tools": {"disabled": ["mcp__mk__echo"]}})
chk("被禁用的 MCP 工具会被挡",
    tools.REGISTRY["mcp__mk__echo"].blocked_reason() is not None)
tools.configure({**cfg, "mcp": {"servers": {"w": spec(mode="write")}}})
mgr.close()
mgr.load({**cfg, "mcp": {"servers": {"w": spec(mode="write")}}}, TMP)
chk("配成 write 就按 write 处理", tools.REGISTRY["mcp__w__echo"].mode == "write")
tools.configure({**cfg, "access": "read"})
chk("只读档挡得住 write 类 MCP 工具",
    tools.REGISTRY["mcp__w__echo"].blocked_reason() is not None)

print("— 收尾 —")
mgr.close()
time.sleep(0.4)
chk("close 之后进程都没了", all(not s.alive() for s in mgr.servers.values()) or not mgr.servers)
chk("日志里记下了 stderr", any(TMP.glob("mcp-*.log")))

print("— 中文描述（真起 demo server）—")
# 真机症状：MCP 工具的中文描述在设置页和模型手里全是「♦♦♦♦�」。
# 客户端 pinned UTF-8，server 却用 sys.stdin/stdout 的默认系统码页（GBK）。
_demo = mcp.Server("demo", {
    "command": sys.executable,
    "args": [str(ROOT / "mcp" / "demo_server.py")],
    "enabled": True, "mode": "read", "timeout": 60,
}, TMP)
try:
    _demo.start()
    _demo.handshake()
    _dts = _demo.request("tools/list", {}).get("tools") or []
    _desc = " ".join((t.get("description") or "") for t in _dts)
    chk("demo server 起得来、有工具", len(_dts) >= 3, len(_dts))
    chk("描述里没有乱码替换符", "\ufffd" not in _desc, _desc[:80])
    chk("描述里没有 ♦ 这类碎字节", "♦" not in _desc, _desc[:80])
    chk("描述是真中文", "磁盘" in _desc or "时间" in _desc, _desc[:80])
finally:
    _demo.close()
time.sleep(0.3)

print(f"\nMCP 测试 {OK}/{OK + BAD}: {'通过' if BAD == 0 else '有失败'}")
sys.exit(1 if BAD else 0)
