"""在活着的那个界面上截图（不改代码、不起第二个窗口）。

用法：python scripts\\live_shot.py [窗口名] [存成什么.png]
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.tools import loader, registry  # noqa: E402

cfg = json.loads((ROOT / "config" / "config.json").read_text(encoding="utf-8"))
registry.configure(cfg)
loader.load_all()

win = sys.argv[1] if len(sys.argv) > 1 else "Agent Shell"
name = sys.argv[2] if len(sys.argv) > 2 else "live-shot.png"
out = registry.call("screen_shot", {"window": win})
print(out, flush=True)

# 返回形如 [[attach:att://abc123]]
tid = str(out).split("att://")[-1].split("]]")[0].strip()
src = ROOT / "data" / "attachments" / f"{tid}.png"
if src.exists():
    dst = ROOT / name
    dst.write_bytes(src.read_bytes())
    print("saved", dst, dst.stat().st_size, "bytes", flush=True)
else:
    print("没找到图：", src, flush=True)
