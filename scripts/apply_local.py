"""把一键接管的报告落到 local 这家配置上（和设置里点「保存」走同一套逻辑）。"""
import copy
import json
import shutil
import sys

sys.path.insert(0, ".")

from core import config, discover                            # noqa: E402

P = "config/config.json"
cfg = config.load()
prov = cfg["providers"]["local"]
base, key = prov["base_url"], prov.get("api_key") or ""

names = discover.list_models(base, key, 8)
rep = discover.survey(base, key, probe_ctx=True, probe_tool_for=names, timeout=8)

name = "local"
p = cfg.setdefault("providers", {}).setdefault(name, {})
before = {"model": p.get("model"), "models": list(p.get("models") or [])}

p["models"] = list(rep["models"])[:40]
for m in rep["models"]:
    ctx = int(rep["ctx"][m])
    config.set_model_ctx(cfg, name, m, ctx, max(1024, min(ctx // 8, 16384)))
    config.set_model_caps(cfg, name, m, rep["caps"][m])
if p.get("model") not in p["models"]:
    p["model"] = p["models"][0]

# 只在当前就在用这家时才动全局 context，别把 deepseek 的窗口改成 128K
if cfg.get("provider") == name:
    config.apply_model_ctx(cfg, name, p["model"])

shutil.copy2(P, P + ".bak")
config.save(cfg)

print("改前 model :", before["model"])
print("改后 model :", p["model"])
print("候选       :", p["models"])
print("窗口档     :", json.dumps(p.get("model_ctx"), ensure_ascii=False))
print("能力档     :", json.dumps(p.get("model_caps"), ensure_ascii=False))
print("全局 context（当前 provider =", cfg.get("provider"), "）:",
      json.dumps(cfg.get("context"), ensure_ascii=False))
print("当前 provider 的模型名还在吗：",
      cfg["providers"][cfg["provider"]]["model"]
      in (cfg["providers"][cfg["provider"]].get("models") or ["deepseek-chat"]))
