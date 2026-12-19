"""在活着的界面上点一下再截图，给验收留证。

用法：
  python scripts\\live_click.py 930 105 live-2.png            # 点 Agent Shell 的图上坐标
  python scripts\\live_click.py 930 105 live-2.png 看跑到哪了  # 换窗口
必须同一个进程里先 screen_shot 定原点，再 mouse_act——分两次调用坐标会错位。
"""
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.tools import loader, registry  # noqa: E402

cfg = json.loads((ROOT / "config" / "config.json").read_text(encoding="utf-8"))
registry.configure(cfg)
loader.load_all()

X, Y = int(sys.argv[1]), int(sys.argv[2])
name = sys.argv[3] if len(sys.argv) > 3 else "live-2.png"
WIN = sys.argv[4] if len(sys.argv) > 4 else "Agent Shell"

registry.call("screen_shot", {"window": WIN})            # 定原点
print(registry.call("mouse_act", {"action": "click", "x": X, "y": Y}), flush=True)
time.sleep(1.2)
out = registry.call("screen_shot", {"window": WIN})
print(out, flush=True)

tid = str(out).split("att://")[-1].split("]]")[0].strip()
(ROOT / name).write_bytes((ROOT / "data" / "attachments" / f"{tid}.png").read_bytes())
print("saved", name, flush=True)
