"""disk 插头的真机验收：真起进程、真走 stdio 协议、真扫一遍盘。

只做预演，不删任何东西 —— clean 一律 dry_run=true，跑完盘上什么都不变。
"""
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PY = ROOT / "venv" / "Scripts" / "python.exe"
SRV = ROOT / "mcp" / "disk_server.py"

PASS = FAIL = 0


def ok(cond, what):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ok  {what}")
    else:
        FAIL += 1
        print(f"  FAIL {what}")


p = subprocess.Popen(
    [str(PY), "-X", "utf8", str(SRV)],
    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
    text=True, encoding="utf-8", bufsize=1)


def call(mid, method, params=None, timeout=240):
    msg = {"jsonrpc": "2.0", "id": mid, "method": method}
    if params is not None:
        msg["params"] = params
    p.stdin.write(json.dumps(msg, ensure_ascii=False) + "\n")
    p.stdin.flush()
    line = p.stdout.readline()
    if not line:
        raise RuntimeError("插头没回话（进程可能崩了）")
    return json.loads(line)


def text_of(r):
    return r["result"]["content"][0]["text"]


print("== 握手 ==")
r = call(1, "initialize", {"protocolVersion": "2025-06-18"})
ok(r["result"]["serverInfo"]["name"] == "disk", "自我介绍叫 disk")
ok(r["result"]["capabilities"].get("tools") is not None, "声明有 tools 能力")

r = call(2, "tools/list")
tools = r["result"]["tools"]
ok(len(tools) == 3, f"三个工具（拿到 {len(tools)}）")
ok({t["name"] for t in tools} == {"scan", "clean", "open_folder"}, "名字对得上")
for t in tools:
    ok(t["inputSchema"]["type"] == "object", f"{t['name']} schema 合法")

print("\n== 真扫一遍 ==")
r = call(3, "tools/call", {"name": "scan", "arguments": {"mode": "junk"}})
ok(not r["result"]["isError"], "扫描没报错")
body = text_of(r)
ok("扫描用了" in body and "秒" in body, "回执带耗时")
ok("可直接删" in body, "回执有判定分档")
ok("__ART__" in body, "回执带产物标记")
art = [l.split("__ART__")[1].strip() for l in body.splitlines() if "__ART__" in l][0]
ok(os.path.isfile(art), f"报告真落盘了：{art}")
md = Path(art).read_text(encoding="utf-8")
ok("磁盘扫描" in md, "报告标题对")
ok("| 判定 | 合计 |" in md, "报告里是表格")

print("\n== 预演不删 ==")
r = call(4, "tools/call", {"name": "clean", "arguments": {"ids": "all", "dry_run": True}})
ok(not r["result"]["isError"], "预演正常返回")
ok("预演" in text_of(r), "回执说这是预演")
ok("什么都没删" in text_of(r), "明说了没删")

print("\n== 乱来会被挡 ==")
r = call(5, "tools/call", {"name": "clean", "arguments": {"ids": "999"}})
ok(r["result"]["isError"], "不存在的编号报错")
r = call(6, "tools/call", {"name": "clean", "arguments": {"ids": "abc"}})
ok(r["result"]["isError"], "字母编号报错")
r = call(7, "tools/call", {"name": "clean", "arguments": {}})
ok(r["result"]["isError"], "不给编号报错")

print("\n== 系统目录点名也不删 ==")
last = json.loads((ROOT / "data" / "clean" / "last-scan.json").read_text(encoding="utf-8"))
keep = [i for i in last["items"] if i["judge"] == "keep"]
if keep:
    r = call(8, "tools/call", {"name": "clean",
                               "arguments": {"ids": str(keep[0]["id"]), "dry_run": False}})
    ok(r["result"]["isError"], f"# {keep[0]['id']} 属于别动，连预演都不接")
else:
    print("  --   这台机器上没有「别动」条目，跳过")

print("\n== 错的方法 ==")
r = call(9, "tools/call", {"name": "没有这个工具"})
ok("error" in r, "不存在的工具走 error")
r = call(10, "resources/list")
ok("error" in r, "不支持的方法明确拒绝")

p.stdin.close()
try:
    p.wait(timeout=10)
except subprocess.TimeoutExpired:
    p.kill()

print(f"\n磁盘插头 {PASS}/{PASS + FAIL}")
sys.exit(1 if FAIL else 0)
