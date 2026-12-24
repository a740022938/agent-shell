"""跨会话记忆的开关测试：三档语义、按服务商分存、设置页写回。

不碰真实数据：把 DATA_DIR 指到 data/test-memmode，自己造两条会话。
"""
import copy
import os
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from core import agent, config, store  # noqa: E402
from core.session import Session  # noqa: E402

checks = []


def check(name, ok, detail=""):
    checks.append(ok)
    print(("  OK  " if ok else "  FAIL") + f" {name}" + (f" — {detail}" if detail else ""))


BASE = {
    "provider": "local",
    "providers": {
        "local": {"label": "本地 Qwen", "model": "qwen.gguf", "base_url": "http://127.0.0.1:8686/v1"},
        "cloud": {"label": "DeepSeek", "model": "deepseek-chat", "base_url": "https://api.deepseek.com/v1"},
    },
}


def main():
    tmp = ROOT / "data" / "test-memmode"
    shutil.rmtree(tmp, ignore_errors=True)
    config.DATA_DIR = tmp
    store._dir()

    s = Session()
    s.add_user("上次那个活做到哪了，接着干")
    s.add_assistant("改完 store 的检索，卡在 gist 切点上。")
    sid = store.save(s)

    print("\n[1] 默认与老结构")
    check("没配过就是 full", config.memory_mode({}) == "full")
    check("老的单字符串也认", config.memory_mode({"memory": {"inject": "off"}}) == "off")
    check("乱填退回 full", config.memory_mode({"memory": {"inject": "半开"}}) == "full")
    check("memory 段是裸字符串也认", config.memory_mode({"memory": "facts"}) == "facts")

    print("\n[2] 按服务商分档")
    cfg = copy.deepcopy(BASE)
    cfg["memory"] = {"inject": {"local": "off", "cloud": "full"}}
    check("local 读 off", config.memory_mode(cfg) == "off")
    check("cloud 读 full", config.memory_mode(cfg, "cloud") == "full")
    check("没配的档退回 full", config.memory_mode(cfg, "other") == "full")
    m = config.set_memory_mode(cfg, "facts")
    check("写回只动自己那档", m["inject"] == {"local": "facts", "cloud": "full"}, m["inject"])
    cfg2 = copy.deepcopy(BASE)
    cfg2["memory"] = {"inject": "off"}
    m2 = config.set_memory_mode(cfg2, "full", name="cloud")
    check("裸字符串迁移成按档字典", m2["inject"] == {"cloud": "full"}, m2["inject"])

    print("\n[3] 注入内容按档变")
    full_cfg = copy.deepcopy(BASE)
    off_cfg = copy.deepcopy(BASE)
    off_cfg["memory"] = {"inject": {"local": "off"}}
    facts_cfg = copy.deepcopy(BASE)
    facts_cfg["memory"] = {"inject": {"local": "facts"}}

    off = agent.memory_digest(sid, off_cfg)
    facts = agent.memory_digest(sid, facts_cfg)
    full = agent.memory_digest(sid, full_cfg)

    check("off 不含会话索引", "最近的会话" not in off, off[:30])
    check("off 写了怎么打开", "设置" in off and "recall" in off)
    check("facts 不含会话索引", "最近的会话" not in facts, facts[:30])
    check("full 带会话索引", "最近的会话" in full)
    check("full 里能看到刚存的会话", sid.name in full or "接着干" in full, sid.name)
    check("facts 比 full 短", len(facts) < len(full), f"{len(facts)} < {len(full)}")
    check("三档都不为空（别把提示也关没了）", all(x.strip() for x in (off, facts, full)))

    print("\n[3b] 出口总长收口（裁剪顺序：索引 → 待定候选 → 项目卡 → 记忆结论）")
    # 四段都撑过 limit：先丢最近会话索引，再丢待定候选，再丢项目卡，最后才截记忆结论。
    text = "记忆结论" * 30
    proj = "项目卡" * 30
    recent = "最近会话索引" * 30
    pend = "待定候选" * 30
    capped = agent._cap_digest(text, proj, recent, pend, 60)
    check("收口后接近上限（省略号占一字）", len(capped) <= 61, len(capped))
    check("先砍最近会话索引", "最近会话索引" not in capped, capped)
    check("其次保住记忆结论", "记忆结论" in capped, capped)

    # 只超长一点点：项目卡先被剥离，记忆结论完整。
    capped2 = agent._cap_digest("记忆结论完整一段话", "项目卡" * 20, "", "", 60)
    check("项目卡先于记忆结论被剥", "项目卡" not in capped2 and "记忆结论" in capped2, capped2)

    # 记忆结论本身就超上限：兜底尾部截断带省略号。
    capped3 = agent._cap_digest("啊" * 200, "", "", "", 60)
    check("记忆结论兜底截断带省略号", capped3.rstrip().endswith("…"), capped3[-20:])

    print("\n[4] 设置页写回")
    try:
        from PySide6.QtWidgets import QApplication

        from ui.dialogs.settings import SettingsDialog
    except Exception as e:  # noqa: BLE001
        check("导入设置页", False, repr(e))
    else:
        app = QApplication.instance() or QApplication([])  # noqa: F841
        d = SettingsDialog(copy.deepcopy(BASE))
        check("下拉默认跟配置走", d.mem_mode.currentData() == "full", d.mem_mode.currentData())
        d.mem_mode.setCurrentIndex(d.mem_mode.findData("off"))
        v = d.values()
        check("values 带回 memory", (v.get("memory") or {}).get("inject", {}).get("local") == "off",
              v.get("memory"))
        check("别的档没被冲掉", "cloud" not in (v["memory"]["inject"]))
        merged = copy.deepcopy(BASE)
        merged.update(v)
        check("落盘后这一档变 off", config.memory_mode(merged) == "off")
        d2 = SettingsDialog(merged)
        check("再打开还是 off", d2.mem_mode.currentData() == "off")

    shutil.rmtree(tmp, ignore_errors=True)
    bad = checks.count(False)
    print(f"\n{len(checks) - bad}/{len(checks)} PASS，FAIL {bad}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
