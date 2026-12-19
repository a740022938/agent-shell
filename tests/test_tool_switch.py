"""工具开关按服务商分档：老配置迁移、各档互不干扰、切模型自动换。

这一刀的来由：本地小模型工具少反而选得准，切到云端就该全开。
一份全局清单做不到这件事——用户得每次切模型手动点四十多个开关。
"""
import copy
import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import config  # noqa: E402
from core import tools  # noqa: E402
from core.tools import registry as treg  # noqa: E402
from core.tools.loader import load_builtin  # noqa: E402

load_builtin()

PASS = 0
FAIL = 0


def chk(name: str, cond: bool, extra: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ok  {name}")
    else:
        FAIL += 1
        print(f"  !!  {name}   {extra}")


def blank(provider="local", disabled=None):
    cfg = {"provider": provider, "providers": {"local": {}, "deepseek": {}}}
    if disabled is not None:
        cfg["tools"] = {"disabled": disabled}
    return cfg


def main() -> int:
    print("— 老配置迁移 —")
    c = blank("local", ["list_dir", "fs_batch"])
    config._migrate(c)
    chk("老的一份 list 归到当前这档",
        c["tools"]["disabled"] == {"local": ["list_dir", "fs_batch"]},
        c["tools"]["disabled"])
    chk("另一档没被顺手塞东西", "deepseek" not in c["tools"]["disabled"])

    c = blank("deepseek", ["web_search"])
    config._migrate(c)
    chk("当时在用云端，就归到云端那档",
        c["tools"]["disabled"] == {"deepseek": ["web_search"]}, c["tools"]["disabled"])

    c = blank("local", [])
    config._migrate(c)
    chk("空清单迁移成空表，不是 {'local': []}", c["tools"]["disabled"] == {},
        c["tools"]["disabled"])

    c = {"provider": "local", "providers": {"local": {}}, "tools": "坏了"}
    config._migrate(c)
    chk("tools 整个不是字典也不炸", c["tools"] == {"disabled": {}}, c["tools"])

    c = blank("local", {"local": ["a"]})
    config._migrate(c)
    chk("已经是新结构就原样留着", c["tools"]["disabled"] == {"local": ["a"]},
        c["tools"]["disabled"])

    c = blank("local", ["x", "x", "y"])
    config._migrate(c)
    chk("老的重复项不去重也不丢（读取时会 set 掉）",
        c["tools"]["disabled"]["local"] == ["x", "x", "y"])

    print("— 读某一档 —")
    c = {"provider": "local", "tools": {"disabled": {"local": ["a"], "deepseek": []}}}
    chk("读本地那档", config.tool_switch(c) == ["a"])
    chk("点名读云端那档（空）", config.tool_switch(c, "deepseek") == [])
    chk("点名叫一个没配过的档：全开", config.tool_switch(c, "openai") == [])
    chk("老结构也读得动",
        config.tool_switch({"provider": "local", "tools": {"disabled": ["z"]}}) == ["z"])
    chk("连 tools 都没有：全开", config.tool_switch({"provider": "local"}) == [])

    print("— 改某一档 —")
    c = {"provider": "local", "tools": {"disabled": {"local": ["a"], "deepseek": ["b"]}}}
    config.set_tool_switch(c, ["c", "c"], "local")
    chk("写进去是排序去重的", c["tools"]["disabled"]["local"] == ["c"],
        c["tools"]["disabled"]["local"])
    chk("云端那档一个字节都没动", c["tools"]["disabled"]["deepseek"] == ["b"])

    c = {"provider": "local", "tools": {"disabled": ["old"]}}
    config.set_tool_switch(c, ["new"], "deepseek")
    chk("从老结构写：老的归当前档，新的落到点名那档",
        c["tools"]["disabled"] == {"local": ["old"], "deepseek": ["new"]},
        c["tools"]["disabled"])

    print("— 内核真按这档走 —")
    c = blank("local", {"local": ["list_dir"], "deepseek": []})
    tools.configure(c)
    chk("本地档：list_dir 被关", not ("list_dir" not in treg.DISABLED))
    chk("本地档：read_file 开着", ("read_file" not in treg.DISABLED))

    c["provider"] = "deepseek"
    tools.configure(c)
    chk("切到云端：list_dir 自己回来了", ("list_dir" not in treg.DISABLED))

    c["provider"] = "local"
    tools.configure(c)
    chk("切回本地：又关上了", not ("list_dir" not in treg.DISABLED))

    tools.configure(blank("local", ["list_dir"]))
    chk("老结构 list 也照样生效", not ("list_dir" not in treg.DISABLED))

    print("— 界面提示写清在给谁设 —")
    from PySide6.QtWidgets import QApplication  # noqa: E402
    app = QApplication.instance() or QApplication([])
    from ui.panels.tool_settings import ToolSettingsPanel  # noqa: E402
    p = ToolSettingsPanel(provider_label="本地 llama.cpp")
    chk("提示里带档名", "本地 llama.cpp" in p.hint.text(), p.hint.text())
    chk("提示里说清各存各的", "各存一套" in p.hint.text())
    q = ToolSettingsPanel()
    chk("没给档名也说得通", "当前" in q.hint.text(), q.hint.text())

    # 还原，别把别的测试带歪
    tools.configure(copy.deepcopy(config.DEFAULTS))

    print(f"\n工具开关分档：{PASS} 通过 / {FAIL} 失败")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
