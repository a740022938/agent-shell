"""一次性：把 deepseek-flash / deepseek-v4-pro 追加进线上配置的候选，不切换当前模型。"""
import json
import os
import shutil

P = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                 "config", "config.json")

with open(P, encoding="utf-8") as f:
    cfg = json.load(f)

d = cfg["providers"]["deepseek"]
print("切换前  model =", d.get("model"), " models =", d.get("models"))

NEW_CTX = {
    "deepseek-flash": {"max_tokens": 128000, "reserve": 8000},
    "deepseek-v4-pro": {"max_tokens": 128000, "reserve": 16000},
}
NEW_CAPS = {
    "deepseek-flash": {"tools": True, "json": True, "vision": True},
    "deepseek-v4-pro": {"tools": True, "json": True, "vision": False},
}

models = d.setdefault("models", [])
for name in NEW_CTX:
    if name not in models:
        models.append(name)
d.setdefault("model_ctx", {}).update(NEW_CTX)
d.setdefault("model_caps", {}).update(NEW_CAPS)
d.setdefault("label", "DeepSeek")
d.setdefault("thinking", True)

shutil.copy2(P, P + ".bak")
with open(P, "w", encoding="utf-8") as f:
    json.dump(cfg, f, ensure_ascii=False, indent=2)

print("切换后  model =", d["model"], "（未改动）")
print("候选     =", d["models"])
print("已有窗口 =", list(d["model_ctx"]))
