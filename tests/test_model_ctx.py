"""每个模型一档上下文窗口 + 估算比例按「服务商/模型」记。

跑法：& .\\venv\\Scripts\\python.exe tests\\test_model_ctx.py
"""
import copy
import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PySide6.QtWidgets import QApplication                      # noqa: E402

from core import config, context                                # noqa: E402
import ui.dialogs.settings as S                                 # noqa: E402

ok = 0
bad = []


def chk(name, cond, extra=""):
    global ok
    if cond:
        ok += 1
        print(f"  ok  {name}")
    else:
        bad.append(name)
        print(f" FAIL {name}  {extra}")


app = QApplication.instance() or QApplication([])

print("— 预设里的窗口 —")
for key in ("deepseek", "openai", "ollama", "local"):
    p = config.PRESETS[key]
    chk(f"{key} 带 model_ctx", isinstance(p.get("model_ctx"), dict) and p["model_ctx"])
_ds = config.PRESETS["deepseek"]
chk("deepseek 当前模型记了 128K",
    _ds["model_ctx"][_ds["model"]]["max_tokens"] == 128000)
chk("local qwen4 记的是 32K",
    config.PRESETS["local"]["model_ctx"]["qwen4"]["max_tokens"] == 32768)

print("— model_ctx / set / apply —")
cfg = copy.deepcopy(config.DEFAULTS)
cfg["provider"] = "local"
rec = config.model_ctx(cfg)
chk("默认取当前模型的档", rec.get("max_tokens") == 32768, rec)
chk("没记过的模型返回空", config.model_ctx(cfg, "local", "没见过") == {})

cfg["context"]["max_tokens"] = 60000
cfg["context"]["reserve"] = 8000
applied = config.apply_model_ctx(cfg, "local", "qwen4")
chk("apply 成功", applied is True)
chk("窗口被套成 32K", cfg["context"]["max_tokens"] == 32768, cfg["context"])
chk("预留跟着缩到 4K", cfg["context"]["reserve"] == 4096, cfg["context"])
chk("没记过的模型 apply 不动窗口",
    config.apply_model_ctx(cfg, "local", "没见过") is False
    and cfg["context"]["max_tokens"] == 32768, cfg["context"])

config.set_model_ctx(cfg, "local", "qwen4", 16384, 20000)   # reserve 给得离谱
config.apply_model_ctx(cfg, "local", "qwen4")
chk("预留不会超过窗口-4K", cfg["context"]["reserve"] == 12384, cfg["context"])
config.set_model_ctx(cfg, "local", "qwen4", 32768, 4096)
chk("改回正常值", config.model_ctx(cfg, "local", "qwen4") ==
    {"max_tokens": 32768, "reserve": 4096})

print("— 设置对话框：切模型换窗口 —")
old_model = config.PRESETS["deepseek"]["model"]                 # deepseek-flash
other_model = config.PRESETS["deepseek"]["models"][1]           # deepseek-v4-pro

dlg = S.SettingsDialog(copy.deepcopy(config.DEFAULTS))
dlg.combo.setCurrentIndex(dlg.combo.findData("deepseek"))
chk("打开就是当前模型那档", dlg.ctx_max.value() == 128, dlg.ctx_max.value())
chk("提示说明已记着", "128K" in dlg.ctx_hint.text(), dlg.ctx_hint.text())

dlg.model.setEditText(other_model)
chk("换模型后窗口还是 128K", dlg.ctx_max.value() == 128, dlg.ctx_max.value())
chk("提示换成了新模型名", other_model in dlg.ctx_hint.text(), dlg.ctx_hint.text())

dlg.ctx_max.setValue(96)
dlg.ctx_reserve.setValue(12)
v = dlg.values()
mc = v["providers"]["deepseek"]["model_ctx"]
chk("改的窗口记到新模型名下", mc[other_model] ==
    {"max_tokens": 96000, "reserve": 12000}, mc)
chk("原模型那一档没被改", mc[old_model] ==
    {"max_tokens": 128000, "reserve": 8000}, mc)

dlg.model.setEditText(old_model)
chk("切回原模型窗口跟着回去", dlg.ctx_max.value() == 128, dlg.ctx_max.value())

dlg.model.setEditText("brand-new-model")
chk("没记过的模型显示全局值", dlg.ctx_max.value() == 60, dlg.ctx_max.value())
chk("提示说明暂用全局", "还没记过" in dlg.ctx_hint.text(), dlg.ctx_hint.text())

# 改了窗口没保存就切走，再切回来不能丢
dlg.ctx_max.setValue(24)
dlg.model.setEditText(old_model)
chk("切走时把改动记下了",
    dlg.cfg["providers"]["deepseek"]["model_ctx"]["brand-new-model"]["max_tokens"] == 24000,
    dlg.cfg["providers"]["deepseek"]["model_ctx"])
dlg.model.setEditText("brand-new-model")
chk("切回来值还在", dlg.ctx_max.value() == 24, dlg.ctx_max.value())

print("— 主窗口：控制条切模型自动套窗口 —")
from ui.main_window import MainWindow                            # noqa: E402

saved = []
real_save = config.save
config.save = lambda c: saved.append(copy.deepcopy(c))
try:
    w = MainWindow()
    if w.model_box.count() > 1:
        # 下拉里显示短名，真名在 itemData 里（本地 gguf 的模型名就是整条路径，
        # 而 model_ctx 的键也用整条路径）。这里必须按界面同一个约定取真名，
        # 否则查表查空、后面 rec["max_tokens"] 直接 KeyError。
        shown = w.model_box.itemText(1)
        target = w.model_box.itemData(1) or shown
        chk("下拉显示短名、itemData 是真名",
            shown != target or "/" not in target or "\\" in target, (shown, target))
        w.cfg["context"]["max_tokens"] = 11111        # 先弄个假值，看会不会被纠正
        w.model_box.setCurrentIndex(1)
        rec = config.model_ctx(w.cfg, w._active()["name"], target)
        chk("切完套到该模型的窗口",
            w.cfg["context"]["max_tokens"] == rec["max_tokens"], w.cfg["context"])
        chk("提示里带窗口大小",
            "K" in w.composer_hint.text() and "窗口" in w.composer_hint.text(),
            w.composer_hint.text())
        chk("估算比例的键是 服务商/模型",
            w.agent._pname == f"{w._active()['name']}/{target}", w.agent._pname)
        chk("切完存过一次盘", len(saved) == 1, len(saved))
        chk("盘上也有 model_ctx",
            bool(saved[0]["providers"][w._active()["name"]].get("model_ctx")))
    else:
        chk("只有一个模型时跳过主窗口切换", True)
    w.close()
finally:
    config.save = real_save

print("— 估算比例按 服务商/模型 记，老数据还能读 —")
tmp = Path(tempfile.mkdtemp())
real_dir = config.DATA_DIR
config.DATA_DIR = tmp
try:
    context.save_ratio("deepseek/deepseek-chat", 1.37)
    chk("新键能读回", abs(context.load_ratio("deepseek/deepseek-chat") - 1.37) < 1e-6)
    chk("别的模型读不到它的值",
        context.load_ratio("deepseek/deepseek-reasoner", "deepseek") == 1.0)
    context.save_ratio("local", 0.85)                  # 老格式：只按服务商
    chk("老键带 fallback 能读到",
        abs(context.load_ratio("local/qwen4", "local") - 0.85) < 1e-6)
finally:
    config.DATA_DIR = real_dir

print()
print(f"{ok} 通过 / {len(bad)} 失败")
if bad:
    for b in bad:
        print("  ✗", b)
sys.exit(1 if bad else 0)
