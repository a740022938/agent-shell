"""服务商多模型 + 新建/删除 + 模型下拉：离线回归。

跑法：& .\\venv\\Scripts\\python.exe tests\\test_providers.py
"""
import copy
import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PySide6.QtWidgets import QApplication, QMessageBox   # noqa: E402

from core import config                                   # noqa: E402
import ui.dialogs.settings as S                           # noqa: E402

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

print("— 预设 —")
for key in ("deepseek", "openai", "ollama", "local", "custom"):
    p = config.PRESETS.get(key)
    chk(f"预设存在 {key}", isinstance(p, dict))
    if p:
        chk(f"{key} 有 label/model/temperature",
            bool(p.get("label")) and "model" in p and "temperature" in p)
        if key != "custom":
            chk(f"{key} 有 base_url", p["base_url"].startswith("http"), p.get("base_url"))
            chk(f"{key} models 里有当前 model", p["model"] in (p.get("models") or []))

print("— active() 归一化 —")
cfg = {"provider": "d", "providers": {"d": {
    "label": "D", "model": "b", "models": ["a", "b", "c"]}}}
act = config.active(cfg)
chk("当前模型排第一", act["models"][0] == "b", act["models"])
chk("其余保持原序", act["models"] == ["b", "a", "c"], act["models"])

cfg2 = {"provider": "d", "providers": {"d": {"model": "only"}}}
chk("没 models 时回落成 [model]",
    config.active(cfg2)["models"] == ["only"], config.active(cfg2)["models"])

cfg3 = {"provider": "d", "providers": {"d": {}}}
chk("空服务商不炸", config.active(cfg3)["models"] == [])

print("— DEFAULTS 的两家都带 models —")
for name in ("local", "deepseek"):
    chk(f"defaults.{name}.models 非空",
        bool(config.DEFAULTS["providers"][name].get("models")))
chk("DEFAULTS 之间没共享同一个 list 对象",
    config.DEFAULTS["providers"]["local"]["models"] is not config.PRESETS["local"]["models"])

print("— 设置对话框 —")
dlg = S.SettingsDialog(copy.deepcopy(config.DEFAULTS))
chk("服务商下拉项数对", dlg.combo.count() == len(config.DEFAULTS["providers"]), dlg.combo.count())
chk("默认选中 provider",
    dlg.combo.currentData() == config.DEFAULTS["provider"], dlg.combo.currentData())
chk("模型名是可编辑下拉", dlg.model.isEditable())
chk("模型下拉有候选", dlg.model.count() >= 1, dlg.model.count())
chk("候选里含当前模型",
    dlg.model.currentText() == config.DEFAULTS["providers"][config.DEFAULTS["provider"]]["model"],
    dlg.model.currentText())

# 切到 deepseek，字段要跟着变
dlg.combo.setCurrentIndex(dlg.combo.findData("deepseek"))
chk("切服务商后地址变", dlg.base.text() == "https://api.deepseek.com/v1", dlg.base.text())
chk("切服务商后模型变",
    dlg.model.currentText() == config.PRESETS["deepseek"]["model"], dlg.model.currentText())
chk("deepseek 有两个候选", dlg.model.count() == len(config.PRESETS["deepseek"]["models"]),
    dlg.model.count())

print("— 新建服务商（伪造对话框）—")


class FakeNew:
    def __init__(self, names, parent=None):
        self.names = set(names)

    def exec(self):
        return True

    def provider_name(self):
        return "kimi"

    def provider_data(self):
        d = copy.deepcopy(config.PRESETS["openai"])
        d["label"] = "Kimi"
        return d


real_new = S.NewProviderDialog
S.NewProviderDialog = FakeNew
try:
    before = dlg.combo.count()
    dlg._new_provider()
    chk("新建后 providers 里有 kimi", "kimi" in dlg.cfg["providers"])
    chk("新建后下拉多一项", dlg.combo.count() == before + 1, dlg.combo.count())
    chk("新建后选中它", dlg.combo.currentData() == "kimi", dlg.combo.currentData())
    chk("模板地址填进去了", dlg.base.text().startswith("https://api.openai.com"), dlg.base.text())
    chk("模板模型填进去了", dlg.model.currentText() == "gpt-4o-mini", dlg.model.currentText())
    chk("模板 thinking=false", dlg.cfg["providers"]["kimi"]["thinking"] is False)
    chk("新建不污染 PRESETS",
        config.PRESETS["openai"]["label"] == "OpenAI", config.PRESETS["openai"]["label"])
finally:
    S.NewProviderDialog = real_new

print("— 模型名手填 → 进候选并落盘 —")
dlg.model.setEditText("gpt-4o")
v = dlg.values()
p = v["providers"]["kimi"]
chk("手填的模型成为当前", p["model"] == "gpt-4o", p["model"])
chk("手填的模型排候选第一", p["models"][0] == "gpt-4o", p["models"])
chk("老候选还在", "gpt-4o-mini" in p["models"], p["models"])
chk("候选不重复", len(p["models"]) == len(set(p["models"])), p["models"])
chk("values 带回 provider", v["provider"] in v["providers"], v["provider"])

print("— 删除服务商 —")
asked = []
real_q = QMessageBox.question
real_i = QMessageBox.information
QMessageBox.question = staticmethod(lambda *a, **k: asked.append(a) or QMessageBox.Yes)
QMessageBox.information = staticmethod(lambda *a, **k: asked.append(a) or QMessageBox.Ok)
try:
    dlg.combo.setCurrentIndex(dlg.combo.findData("kimi"))
    n_before = dlg.combo.count()
    dlg._del_provider()
    chk("删掉了 kimi", "kimi" not in dlg.cfg["providers"])
    chk("下拉少一项", dlg.combo.count() == n_before - 1, dlg.combo.count())
    chk("自动选到别的服务商", dlg.combo.currentData() in dlg.cfg["providers"],
        dlg.combo.currentData())
    chk("删的是当前用的就改指过去",
        dlg.cfg["provider"] in dlg.cfg["providers"], dlg.cfg["provider"])

    # 只剩一个时不许删
    while dlg.combo.count() > 1:
        dlg.combo.setCurrentIndex(0)
        dlg._del_provider()
    asked.clear()
    dlg._del_provider()
    chk("只剩一个时拒绝删除", dlg.combo.count() == 1, dlg.combo.count())
    chk("拒绝时给了提示", len(asked) == 1, asked)
finally:
    QMessageBox.question = real_q
    QMessageBox.information = real_i

print("— 老配置兼容 —")
old = {"provider": "deepseek", "providers": {"deepseek": {
    "label": "DeepSeek", "base_url": "https://api.deepseek.com/v1",
    "model": "deepseek-reasoner", "api_key": "sk-x",
    "temperature": 0.3, "request_timeout": 120, "thinking": True}}}
merged = {**copy.deepcopy(config.DEFAULTS)}
for name, item in old["providers"].items():
    merged["providers"][name] = {**merged["providers"].get(name, {}), **item}
a = config.active({**merged, "provider": "deepseek"})
chk("老配置补上 models",
    a["models"][0] == "deepseek-reasoner"
    and a["models"][1:] == config.PRESETS["deepseek"]["models"], a["models"])
chk("老配置的 key 没丢", a["api_key"] == "sk-x")

print("— 输入区切模型 —")
from ui.main_window import MainWindow                        # noqa: E402
import ui.main_window as MW                                  # noqa: E402

saved = []
real_save = config.save
config.save = lambda c: saved.append(copy.deepcopy(c))       # 别写用户真配置
try:
    w = MainWindow()
    p0 = w.cfg["providers"][w.cfg["provider"]]
    p0["models"] = list(dict.fromkeys([p0["model"], "备选-1"]))   # 造第二个候选
    w._sync_bar()
    chk("控制条上有模型下拉", w.model_box.count() >= 1, w.model_box.count())
    chk("下拉当前项就是当前模型（看 data，显示的是短名）",
        (w.model_box.currentData() or w.model_box.currentText()) == w._active()["model"],
        w.model_box.currentData())
    if w.model_box.count() > 1:
        target = w.model_box.itemData(1) or w.model_box.itemText(1)
        w.model_box.setCurrentIndex(1)
        p = w.cfg["providers"][w.cfg["provider"]]
        chk("切换后 cfg 里的 model 跟着变", p["model"] == target, p["model"])
        chk("切换会存盘", len(saved) == 1, len(saved))
        chk("切换后状态栏更新", config.short_model(target) in w.status.text(),
            w.status.text())
        chk("切换后 agent 拿到新 cfg",
            w.agent.client.cfg["providers"][w.cfg["provider"]]["model"] == target)
    else:
        chk("只有一个模型时下拉禁用", not w.model_box.isEnabled())
    w.close()
finally:
    config.save = real_save

print()
print(f"{ok} 通过 / {len(bad)} 失败")
if bad:
    for b in bad:
        print("  ✗", b)
sys.exit(1 if bad else 0)
