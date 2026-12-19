"""把 browser server 写进 config.json（先备份）。"""
import json
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
p = ROOT / "config" / "config.json"
cfg = json.loads(p.read_text(encoding="utf-8"))

bak = p.with_name(f"config.json.bak-browser-{time.strftime('%H%M%S')}")
shutil.copy2(p, bak)
print("备份：", bak.name)

cfg.setdefault("mcp", {}).setdefault("servers", {})["browser"] = {
    "command": str(ROOT / "venv" / "Scripts" / "python.exe"),
    "args": [str(ROOT / "mcp" / "browser_server.py"), "--port", "9222"],
    "enabled": True,
    "mode": "read",
    # 读页面是只读的，点按钮/填表单才改状态，执行 JS 风险最高
    "tool_modes": {"click": "write", "fill": "write", "back": "write", "js": "exec"},
    "timeout": 150,
    "desc": "浏览器自动化：开网页 / 读正文 / 点按钮 / 填表单 / 截图（本机 Edge，独立 profile）",
}

p.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
print("已写入 mcp.servers.browser")
print(json.dumps(cfg["mcp"]["servers"]["browser"], ensure_ascii=False, indent=2))
