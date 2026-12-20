"""长模型 id：llama.cpp 的模型名是整条 gguf 路径，界面上必须显示短名、存的全名。

这条线错了会很难查——下拉里出现一条八十字符的路径，或者存进配置的是
截断后的短名，表现都是"模型明明在，就是发不出去"。
"""
import copy
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import config                                    # noqa: E402

PASS = FAIL = 0


def chk(name, ok, extra=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  ok  {name}")
    else:
        FAIL += 1
        print(f" FAIL {name}  {extra}")


FULL = (r"D:\AI-Models\unsloth__Qwen4-35B-A3B-GGUF\UD-Q4_K_M"
        r"\Qwen4-35B-A3B-UD-Q4_K_M-00001-of-00002.gguf")

print("— 短名 —")
chk("路径取文件名、去掉分片号和后缀",
    config.short_model(FULL) == "Qwen4-35B-A3B-UD-Q4_K_M", config.short_model(FULL))
chk("短名不会太长", len(config.short_model(FULL)) <= 28, len(config.short_model(FULL)))
chk("普通名字原样返回", config.short_model("qwen4") == "qwen4")
chk("云端名字原样返回", config.short_model("deepseek-flash") == "deepseek-flash")
chk("空值返回空", config.short_model("") == "")
chk("斜杠路径也认", config.short_model("/models/x/y.gguf") == "y")
chk("超长非路径名会被截",
    len(config.short_model("a" * 60)) == 27, config.short_model("a" * 60))

print("— active() 保留真名 —")
cfg = copy.deepcopy(config.DEFAULTS)
cfg["provider"] = "local"
cfg["providers"]["local"]["model"] = FULL
cfg["providers"]["local"]["models"] = [FULL]
a = config.active(cfg)
chk("当前模型排第一且是真名", a["models"][0] == FULL, a["models"])

print("— 设置对话框 —")
from PySide6.QtWidgets import QApplication               # noqa: E402

app = QApplication.instance() or QApplication([])

import ui.dialogs.settings as S                            # noqa: E402

cfg2 = copy.deepcopy(config.DEFAULTS)
cfg2["provider"] = "local"
cfg2["providers"]["local"]["model"] = FULL
cfg2["providers"]["local"]["models"] = [FULL, "qwen4"]
dlg = S.SettingsDialog(cfg2)
dlg.combo.setCurrentIndex(dlg.combo.findData("local"))

chk("下拉里显示短名", dlg.model.currentText() == "Qwen4-35B-A3B-UD-Q4_K_M",
    dlg.model.currentText())
chk("下拉项的 data 是真名",
    any(dlg.model.itemData(i) == FULL for i in range(dlg.model.count())),
    [dlg.model.itemData(i) for i in range(dlg.model.count())])
chk("取值拿回真名", dlg._model_value() == FULL, dlg._model_value())

dlg._store_provider()
p = dlg.cfg["providers"]["local"]
chk("写回配置的是真名", p["model"] == FULL, p["model"])
chk("候选里没有混进短名", "Qwen4-35B-A3B-UD-Q4_K_M" not in p["models"], p["models"])

# 用户手敲一个服务端还没有的名字
dlg.model.setEditText("my-own-alias")
chk("手敲的名字按敲的算", dlg._model_value() == "my-own-alias", dlg._model_value())

print("— 控制条 —")
import ui.main_window as MW                                # noqa: E402

MW.AgentWorker = lambda *a, **k: None
w = MW.MainWindow()
w.cfg["provider"] = "local"
w.cfg["providers"]["local"]["model"] = FULL
w.cfg["providers"]["local"]["models"] = [FULL, "qwen4"]
w._sync_bar()
chk("顶栏显示短名（长文件名在按钮上会被挤成一截）",
    w.topbar.model.text().startswith("Qwen4-35B-A3B"), w.topbar.model.text())
chk("并且标清是本地还是云端", w.topbar.model.text().endswith("本地"),
    w.topbar.model.text())
chk("全名留在 tooltip 里，想看随时看",
    FULL in w.topbar.model.toolTip(), w.topbar.model.toolTip())
chk("状态栏不显示整条路径",
    FULL not in w.status.text(), w.status.text())

saved = []
real_save = config.save
config.save = lambda c: saved.append(copy.deepcopy(c))
try:
    # 换模型只换名字、不动进程：落盘要存真名，不许存短名
    w._pick_model("qwen4")
finally:
    config.save = real_save
chk("换模型存的是真名",
    (saved and saved[-1]["providers"]["local"]["model"] == "qwen4"),
    saved[-1]["providers"]["local"]["model"] if saved else "没存盘")

w.close()
print(f"\n{PASS} 通过 / {FAIL} 失败")
sys.exit(1 if FAIL else 0)
