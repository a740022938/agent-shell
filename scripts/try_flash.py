"""一次性：拿真 key 对 deepseek-flash 走一遍我们的 client（含 thinking 参数、工具 schema）。"""
import copy
import json
import sys

sys.path.insert(0, ".")

from core import config                                  # noqa: E402
from core.client import LLMClient                        # noqa: E402

cfg = config.load()
cfg["provider"] = "deepseek"                             # active() 靠这个键选家

TOOLS = [{
    "type": "function",
    "function": {
        "name": "get_time",
        "description": "查当前时间",
        "parameters": {"type": "object", "properties": {}},
    },
}]

for name in ("deepseek-flash",):
    one = copy.deepcopy(cfg)
    one["providers"]["deepseek"]["model"] = name
    c = LLMClient(one)
    for thinking in (False, True):
        try:
            text, calls = c.stream(
                [{"role": "user", "content": "现在几点了？必须调用 get_time 工具，别猜。"}],
                TOOLS, thinking=thinking)
            names = [(x.get("function") or {}).get("name") for x in (calls or [])]
            print(f"{name:18s} thinking={str(thinking):5s} → "
                  f"工具 {names or '无'} · 文本 {len(text)} 字")
        except Exception as e:                            # noqa: BLE001
            print(f"{name:18s} thinking={str(thinking):5s} → 失败：{e}")
