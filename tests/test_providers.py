"""服务商多模型 + 新建/删除 + 模型下拉：离线回归。

跑法：& .\\venv\\Scripts\\python.exe tests\\test_providers.py
"""
import copy
import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PySide6.QtWidgets import QApplication, QMessageBox   # noqa: E402

from core.infra import config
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
            if key == "local":
                # 本机引擎出厂不带模型名（2027-01-02 起）：名字归「探一下服务端」
                # 按 llama-server 实际报的填。以前写死 qwen4，每台新机器都多一条幽灵模型。
                chk("local 出厂不预置模型",
                    p.get("model") == "" and p.get("models") == [], p.get("model"))
            else:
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

print("— DEFAULTS：deepseek 带 models，local 出厂空 —")
chk("defaults.deepseek.models 非空",
    bool(config.DEFAULTS["providers"]["deepseek"].get("models")))
chk("defaults.local 出厂不预置模型",
    not config.DEFAULTS["providers"]["local"].get("model")
    and not config.DEFAULTS["providers"]["local"].get("models"))
chk("DEFAULTS 之间没共享同一个 list 对象",
    config.DEFAULTS["providers"]["local"]["models"] is not config.PRESETS["local"]["models"])

print("— 设置对话框 —")
dlg = S.SettingsDialog(copy.deepcopy(config.DEFAULTS))
chk("服务商下拉项数对", dlg.combo.count() == len(config.DEFAULTS["providers"]), dlg.combo.count())
chk("默认选中 provider",
    dlg.combo.currentData() == config.DEFAULTS["provider"], dlg.combo.currentData())
chk("模型名是可编辑下拉", dlg.model.isEditable())
# 出厂态 local 没有模型名，候选当然是空的；但框子可编辑，敲得进去。
chk("出厂 local 下拉空着（不摆幽灵模型）",
    dlg.model.count() == 0
    and dlg.model.currentText() == config.DEFAULTS["providers"]["local"]["model"],
    (dlg.model.count(), dlg.model.currentText()))

# 给这台机登记过模型之后，下拉就该有候选了
_own = copy.deepcopy(config.DEFAULTS)
_own["providers"]["local"]["model"] = "qwen3-4b"
_own["providers"]["local"]["models"] = ["qwen3-4b", "别的档"]
dlg0 = S.SettingsDialog(_own)
chk("登记过的模型进候选", dlg0.model.count() == 2, dlg0.model.count())
chk("候选里含当前模型", dlg0.model.currentText() == "qwen3-4b", dlg0.model.currentText())

# 切到 deepseek，字段要跟着变
dlg.combo.setCurrentIndex(dlg.combo.findData("deepseek"))
chk("切服务商后地址变", dlg.base.text() == "https://api.deepseek.com/v1", dlg.base.text())
chk("切服务商后模型变",
    dlg.model.currentText() == config.PRESETS["deepseek"]["model"], dlg.model.currentText())
chk("deepseek 有两个候选", dlg.model.count() == len(config.PRESETS["deepseek"]["models"]),
    dlg.model.count())

print("— 新建服务商（伪造对话框）—")


class FakeNew:
    """假的新建服务商窗。除了 exec()，还要装成 QWidget 的样子——#49 之后弹窗统一走
    kit.exec_modal()/settle()，它会在离屏状态下量一遍尺寸（testAttribute / setAttribute /
    adjustSize / size / resize / minimumSize），桩少一样就 AttributeError。"""

    def __init__(self, names, parent=None):
        self.names = set(names)
        self._attrs = {}
        self._w = self._h = 0

    def exec(self):
        return True

    def testAttribute(self, a):
        return bool(self._attrs.get(a))

    def setAttribute(self, a, on):
        self._attrs[a] = bool(on)

    def adjustSize(self):
        pass

    def resize(self, w, h):
        self._w, self._h = int(w), int(h)

    def minimumSize(self):
        return self.size()

    def size(self):
        w, h = self._w, self._h

        class _Size:
            def width(self):
                return w

            def height(self):
                return h

        return _Size()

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
from ui.shell.main_window import MainWindow                        # noqa: E402
import ui.shell.main_window as MW                                  # noqa: E402

saved = []
real_save = config.save
config.save = lambda c: saved.append(copy.deepcopy(c))       # 别写用户真配置
try:
    w = MainWindow()
    p0 = w.cfg["providers"][w.cfg["provider"]]
    p0["models"] = list(dict.fromkeys([p0["model"], "备选-1"]))   # 造第二个候选
    w._sync_bar()
    chk("顶栏有换模型入口", bool(w.topbar.model.text()), w.topbar.model.text())
    # 2027-01-03：本机这一侧不再只有 local 一家（内置 strata 也走「本机」），
    # 判据改成「是不是本机那一家」：本机显示 `<引擎> · 本地`，云端显示短模型名。
    _eng = str(p0.get("engine") or "")
    _local_side = w.cfg["provider"] == "local" or (_eng and _eng != "external")
    _txt = w.topbar.model.text()
    chk("本地顶栏显示引擎名、云端显示短名（#46）",
        (_local_side and _txt.endswith(" · 本地"))
        or config.short_model(p0["model"]).startswith(_txt.split(" · ")[0]),
        _txt)
    target = "备选-1"
    w._pick_model(target)
    p = w.cfg["providers"][w.cfg["provider"]]
    chk("切换后 cfg 里的 model 跟着变", p["model"] == target, p["model"])
    chk("切换会存盘", len(saved) == 1, len(saved))
    chk("换完顶栏跟着变（本机仍是引擎名，云端换短名；状态栏不再重复写模型名）",
        (_local_side and w.topbar.model.text().endswith(" · 本地"))
        or config.short_model(target).startswith(
            w.topbar.model.text().split(" · ")[0]), w.topbar.model.text())
    chk("切换后 agent 拿到新 cfg",
        w.agent.client.cfg["providers"][w.cfg["provider"]]["model"] == target)
    chk("换模型之后底栏那句提示会亮", not w.composer_hint.isHidden(),
        w.composer_hint.text())
    w.close()
finally:
    config.save = real_save

print()
print(f"{ok} 通过 / {len(bad)} 失败")
if bad:
    for b in bad:
        print("  ✗", b)
sys.exit(1 if bad else 0)
