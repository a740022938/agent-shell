"""真机验证：浏览器自动化闭环（打开 → 读 → 点 → 填 → 截图）。

直接调 mcp/browser_server.py 的工具函数，不经过 MCP 协议那层，
这样出问题能看清是哪一段。
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, ".")
sys.path.insert(0, "mcp")

import browser_server as bs                                  # noqa: E402

bs.S = bs.State(port=9222, profile=Path("data/browser-profile"))

t0 = time.time()
print("=== 1. 打开百度 ===")
print(bs.t_open("https://www.baidu.com")[:500])
print(f"（{time.time() - t0:.1f}s）\n")

print("=== 2. 填搜索框 ===")
print(bs.t_fill(selector="#kw", value="PySide6"))
print()

print("=== 3. 点「百度一下」 ===")
print(bs.t_click(selector="#su")[:400])
print()

time.sleep(1.5)
print("=== 4. 读结果页 ===")
print(bs.t_read(max_chars=800))
print()

print("=== 5. 列前 8 条链接 ===")
print(bs.t_links(limit=8))
print()

print("=== 6. 截图 ===")
print(bs.t_shot())
print(f"\n总计 {time.time() - t0:.1f}s")
bs.S.drop()
