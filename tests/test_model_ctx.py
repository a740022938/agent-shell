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

from core import context
from core.infra import config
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
for key in ("deepseek", "openai", "ollama"):
    p = config.PRESETS[key]
    chk(f"{key} 带 model_ctx", isinstance(p.get("model_ctx"), dict) and p["model_ctx"])
_ds = config.PRESETS["deepseek"]
chk("deepseek 当前模型记了 128K",
    _ds["model_ctx"][_ds["model"]]["max_tokens"] == 128000)
# local 出厂不带模型名（2027-01-02 起）：以前这里写死 qwen4，每台新机器一装就多出
# 一条本机根本没有的模型，用户还得手工删。模型名归「探一下服务端」按实际报的填。
_loc = config.PRESETS["local"]
chk("local 出厂不预置模型",
    _loc.get("model") == "" and _loc.get("models") == [] and _loc.get("model_ctx") == {},
    {k: _loc.get(k) for k in ("model", "models", "model_ctx")})

print("— model_ctx / set / apply —")
LOC = "m-local"                 # 这一段验机制，不该依赖出厂值里有没有现成模型
cfg = copy.deepcopy(config.DEFAULTS)
cfg["provider"] = "local"
cfg["providers"]["local"]["model"] = LOC
config.set_model_ctx(cfg, "local", LOC, 32768, 4096)
rec = config.model_ctx(cfg)
chk("默认取当前模型的档", rec.get("max_tokens") == 32768, rec)
chk("没记过的模型返回空", config.model_ctx(cfg, "local", "没见过") == {})

cfg["context"]["max_tokens"] = 60000
cfg["context"]["reserve"] = 8000
applied = config.apply_model_ctx(cfg, "local", LOC)
chk("apply 成功", applied is True)
chk("窗口被套成 32K", cfg["context"]["max_tokens"] == 32768, cfg["context"])
chk("预留跟着缩到 4K", cfg["context"]["reserve"] == 4096, cfg["context"])
chk("没记过的模型 apply 不动窗口",
    config.apply_model_ctx(cfg, "local", "没见过") is False
    and cfg["context"]["max_tokens"] == 32768, cfg["context"])

config.set_model_ctx(cfg, "local", LOC, 16384, 20000)   # reserve 给得离谱
config.apply_model_ctx(cfg, "local", LOC)
chk("预留不会超过窗口-4K", cfg["context"]["reserve"] == 12384, cfg["context"])
config.set_model_ctx(cfg, "local", LOC, 32768, 4096)
chk("改回正常值", config.model_ctx(cfg, "local", LOC) ==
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

print("— 步数也按模型记，上限不再写死 —")
dlg2 = S.SettingsDialog(copy.deepcopy(config.DEFAULTS))
dlg2.combo.setCurrentIndex(dlg2.combo.findData("deepseek"))
chk("上限放开到 999（以前写死 30）", dlg2.max_steps.maximum() == 999,
    dlg2.max_steps.maximum())
chk("打开时按当前模型那档显示", dlg2.max_steps.value() == int(dlg2.cfg.get("max_steps", 8)),
    dlg2.max_steps.value())

dlg2.max_steps.setValue(180)
v2 = dlg2.values()
ms = v2["providers"]["deepseek"]["model_steps"]
chk("步数记到当前模型名下", ms.get(old_model) == 180, ms)
chk("全局 max_steps 跟着这档", v2["max_steps"] == 180, v2["max_steps"])

dlg2.model.setEditText(other_model)
chk("换模型先把上一个的步数记下",
    dlg2.cfg["providers"]["deepseek"]["model_steps"].get(old_model) == 180,
    dlg2.cfg["providers"]["deepseek"]["model_steps"])
chk("没记过的新模型沿用全局那份", dlg2.max_steps.value() == 180, dlg2.max_steps.value())

dlg2.max_steps.setValue(45)
dlg2.values()
chk("两档各记各的，互不覆盖",
    dlg2.cfg["providers"]["deepseek"]["model_steps"] == {old_model: 180, other_model: 45},
    dlg2.cfg["providers"]["deepseek"]["model_steps"])
dlg2.model.setEditText(old_model)
chk("切回来步数跟着回去", dlg2.max_steps.value() == 180, dlg2.max_steps.value())

print("— 换服务商不串档 —")
_p = copy.deepcopy(config.DEFAULTS)
config.set_model_steps(_p, "deepseek", old_model, 150)
config.set_model_steps(_p, "local", "qwen4", 12)
chk("A 档读 A 的", config.model_steps(_p, "deepseek", old_model) == 150)
chk("B 档读 B 的", config.model_steps(_p, "local", "qwen4") == 12)
_p["max_steps"] = 8
chk("套 A 档", config.apply_model_steps(_p, "deepseek", old_model) and _p["max_steps"] == 150)
chk("套 B 档", config.apply_model_steps(_p, "local", "qwen4") and _p["max_steps"] == 12)
chk("没记过的档不覆盖现有值",
    config.apply_model_steps(_p, "local", "没见过") is False and _p["max_steps"] == 12)
config.set_model_steps(_p, "local", "qwen4", 0)
chk("下界兜到 1", config.model_steps(_p, "local", "qwen4") == 1)

print("— 主窗口：控制条切模型自动套窗口 —")
from ui.shell.main_window import MainWindow                            # noqa: E402

saved = []
real_save = config.save
config.save = lambda c: saved.append(copy.deepcopy(c))
try:
    w = MainWindow()
    p = w._active()
    # 模型名的真身就是整条路径（本地 gguf），而 model_ctx 的键也用整条路径。
    # 顶栏只肯显示短名，真名得从配置里取——别从按钮文字反推。
    cands = [m for m in (p.get("models") or [])
             if m != p["model"]
             and config.model_ctx(w.cfg, p["name"], m).get("max_tokens")]
    if cands:
        target = cands[0]
        w.cfg["context"]["max_tokens"] = 11111        # 先弄个假值，看会不会被纠正
        w._pick_model(target)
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
print("— 敲字不留幽灵键（P2-2） —")
# 模型名输入框是逐字符写进 cfg 的：敲 `qwen9` 不能在 model_ctx 里留下
# `q` / `qw` / `qwe` 三个假名字（半截名字不落账）。
dlg3 = S.SettingsDialog(copy.deepcopy(config.DEFAULTS))
dlg3.combo.setCurrentIndex(dlg3.combo.findData("deepseek"))
for frag in ("q", "qw", "qwe", "qwen9"):
    dlg3.model.setEditText(frag)
mc3 = dlg3.cfg["providers"]["deepseek"].get("model_ctx") or {}
ghosts = [k for k in ("q", "qw", "qwe") if k in mc3]
chk("敲到底没有半截名字落账", not ghosts, ghosts)
chk("真敲的名字本身还是当前值", dlg3._model_value() == "qwen9", dlg3._model_value())

print()
print(f"{ok} 通过 / {len(bad)} 失败")
if bad:
    for b in bad:
        print("  ✗", b)
sys.exit(1 if bad else 0)
