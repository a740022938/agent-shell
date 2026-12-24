"""模型菜单：外部本机端点要出现在切换列表里，没跑的不许切过去。

跑法：& .\\venv\\Scripts\\python.exe tests\\test_menu_external.py
"""
import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import SIGNAL
from PySide6.QtWidgets import QApplication, QMenu   # noqa: E402

from core import config                              # noqa: E402
from ui.main_window import MainWindow                # noqa: E402

ok = 0
bad = []


def chk(name, cond, got=""):
    global ok
    if cond:
        ok += 1
        print(f"  ok  {name}")
    else:
        bad.append(name)
        print(f"  BAD {name}  {got}")


def make_cfg():
    cfg = config.load()
    cfg.setdefault("providers", {})["strata"] = {
        "label": "Strata（本机 8080）", "managed": False, "engine": "external",
        "base_url": "http://127.0.0.1:8080/v1",
        "model": "qwen4-35b-a3b-compact",
        "models": ["qwen4-35b-a3b-compact"],
        "model_ctx": {"qwen4-35b-a3b-compact": {"max_tokens": 131072, "reserve": 16384}},
        "model_caps": {"qwen4-35b-a3b-compact": {"tools": True, "json": True, "vision": True}},
        "api_key": "", "temperature": 0.6, "request_timeout": 600, "thinking": True,
    }
    cfg["provider"] = "local"
    return cfg


app = QApplication.instance() or QApplication([])

try:
    w = MainWindow()
    cfg = make_cfg()
    w.apply_config(cfg)
    w._save_cfg = lambda quiet=False: True   # 测试不落真配置盘

    print("— 菜单条目 —")
    m = w._build_model_menu()
    joined = "\n".join(x.text() for x in m.actions())
    print(joined)
    chk("没有「llama.cpp 档位」分组了（启停已拆）", "llama.cpp 档位" not in joined)
    chk("没有「换档要重启引擎」这种话", "重启引擎" not in joined)
    chk("有「其他本机端点」分组", "其他本机端点" in joined)
    chk("Strata 出现在菜单里", "Strata" in joined)
    chk("外部端点写明了不启停", "不启停进程" in joined)
    chk("换档那套方法已经不在了", not hasattr(w, "_pick_profile")
        and not hasattr(w, "_srv_switch"))

    print("— 顶栏模型按钮接线：picked → 菜单 —")
    n = w.topbar.receivers(SIGNAL("picked()"))
    chk("点模型名弹菜单（picked 已接）", n > 0, n)

    print("— 后台验活：回来再决策切不切 —")
    w.cfg["provider"] = "local"
    w.cfg["providers"]["strata"]["base_url"] = "http://127.0.0.1:9/v1"

    w._ext_pending = "strata"
    w._on_external_ready("strata", {"state": "down"})
    chk("没监听时没切过去", w.cfg.get("provider") == "local", w.cfg.get("provider"))

    w._ext_pending = "strata"
    w._on_external_ready("strata", {"state": "loading"})
    chk("加载中没切过去", w.cfg.get("provider") == "local", w.cfg.get("provider"))

    w._ext_pending = "strata"
    w._on_external_ready("strata", {"state": "ok"})
    chk("探活通过切到 strata", w.cfg.get("provider") == "strata", w.cfg.get("provider"))

    w.cfg["provider"] = "local"
    w._ext_pending = "deepseek"          # 等待期间已经选了别的端点
    w._on_external_ready("strata", {"state": "ok"})
    chk("旧结果过期作废", w.cfg.get("provider") == "local", w.cfg.get("provider"))

    print("— 接口探测清单并入菜单（手写 ∪ 探测） —")
    w.cfg["provider"] = "deepseek"
    ds = w.cfg["providers"]["deepseek"]
    ds["models"] = ["deepseek-flash"]
    w._probe_models = {"deepseek": ["deepseek-flash", "deepseek-v4-pro"]}
    m2 = w._build_model_menu()
    joined2 = "\n".join(x.text() for x in m2.actions())
    chk("探测到的 v4-pro 进菜单", "deepseek-v4-pro" in joined2, joined2)
    chk("新模型标 ·新",
        any("v4-pro" in line and "·新" in line for line in joined2.splitlines()))
    chk("有刷新接口可用模型动作", "刷新接口可用模型" in joined2)

    w._pick_model("deepseek-v4-pro")
    chk("选中后并入手写 models", "deepseek-v4-pro" in ds["models"], ds["models"])
    chk("当前模型切到 v4-pro", ds["model"] == "deepseek-v4-pro", ds["model"])
finally:
    pass

print()
print(f"全部 {ok} 项通过" if not bad else f"失败 {len(bad)} 项：{bad}")
sys.exit(1 if bad else 0)
