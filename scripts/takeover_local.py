"""对真在跑的本地 llama.cpp 跑一遍一键接管，报告先打印，写盘前用的是同一套逻辑。"""
import copy
import sys

sys.path.insert(0, ".")

from core import config, discover                            # noqa: E402

cfg = config.load()
prov = cfg["providers"]["local"]

rep = discover.survey(
    prov["base_url"], prov.get("api_key") or "",
    probe_ctx=True,
    probe_tool_for=discover.list_models(prov["base_url"], prov.get("api_key") or ""),
    timeout=8,
    on_step=lambda m: print("   ·", m))

print()
print("发现的模型：")
for m in rep["models"]:
    name = m if len(m) < 60 else "…" + m[-56:]
    print(f"· {name}")
    print(f"  窗口 {rep['ctx'][m] // 1024}K · 来源 {rep['ctx_src'][m]}")
    caps = rep["caps"][m]
    why = caps.get("_why") or ""
    print(f"  工具 {'能' if caps['tools'] else '不能'} · 看图 "
          f"{'能' if caps['vision'] else '不能'}（{rep['vis_src'][m]}）"
          + (f"\n  工具实测：{why}" if why else ""))
    print()

print("当前配置里的模型名：", prov.get("model"))
print("在清单里吗：", prov.get("model") in rep["models"])
