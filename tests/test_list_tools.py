# -*- coding: utf-8 -*-
"""list_tools：模型问「我有什么工具」时拿到的必须是准的。

来由：让 35B 自己 grep 源码拼目录，花 14 次 run_shell，数字四处打架
（62 / 17 / 14 / 15），还漏了 downloads。这个工具的存在价值就是「准」，
所以这里重点验计数和状态，不验长相。
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import core.tools as tools                                  # noqa: E402
from core import config                                     # noqa: E402
from core.tools import registry as treg                      # noqa: E402
from core.tools.loader import load_builtin                   # noqa: E402

load_builtin()

PASS = 0
FAIL = 0


def chk(name, cond, extra=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ok  {name}")
    else:
        FAIL += 1
        print(f"  !!  {name}   {extra}")


def fresh(**kw):
    cfg = {"provider": "local", "access": "standard", "enable_shell": True,
           "work_dir": str(ROOT), "tools": {"disabled": {}}, "web": {}}
    cfg.update(kw)
    tools.configure(cfg)
    return cfg


print("— 注册与位置 —")
fresh()
t = treg.REGISTRY.get("list_tools")
chk("注册上了", t is not None)
chk("归在 meta 组", t is not None and t.group == "meta", t.group if t else "")
chk("是只读工具，不会弹确认", t is not None and t.mode == "read", t.mode if t else "")
chk("read 档也不挡它", t is not None and t.blocked_reason() is None,
    t.blocked_reason() if t else "")

print("— 计数要跟注册表对得上 —")
out = tools.call("list_tools", {})
total = len(treg.REGISTRY)
chk(f"总数等于注册表（{total}）", f"共 {total} 个工具" in out, out.split("\n")[0])
chk("全开时说能用全了", f"共 {total} 个工具 · 能用 {total}" in out, out.split("\n")[0])
chk("自己的名字在里面", "list_tools（看工具）" in out)

print("— 关了要标出来，而且只标那一个 —")
cfg = fresh()
config.set_tool_switch(cfg, ["list_dir", "write_file"], "local")
tools.configure(cfg)
out = tools.call("list_tools", {})
_fs_lines = [ln for ln in out.split("\n") if ln.strip().startswith("list_dir")]
chk("统计少了两个", f"共 {total} 个工具 · 能用 {total - 2} · 关 2" in out, out.split("\n")[0])
chk("list_dir 被标 [关]", bool(_fs_lines) and "[关]" in _fs_lines[0], _fs_lines)
chk("write_file 也被标", "[关]" in out and out.count("[关]") == 2, out.count("[关]"))

print("— 权限挡住的和「自己关的」不能混 —")
# read 档：write_file 是 write 类，用不了但不是用户关的
cfg = {"provider": "local", "access": "read", "enable_shell": True,
       "work_dir": str(ROOT), "tools": {"disabled": {}}, "web": {}}
tools.configure(cfg)
out = tools.call("list_tools", {})
chk("write_file 标的是 [用不了]", "write_file（写文件）" in out and "[用不了]" in out)
chk("没有把权限挡的算成「关」", "· 关 " not in out.split("\n")[0], out.split("\n")[0])
chk("被挡的单列成「挡住」", "挡住 " in out.split("\n")[0], out.split("\n")[0])
chk("末尾有说明", "[用不了] 是权限不够" in out)

print("— 筛选 —")
fresh()
fs = tools.call("list_tools", {"group": "fs"})
chk("只看文件组：有 list_dir", "list_dir" in fs)
chk("只看文件组：没有 run_shell", "run_shell" not in fs)
chk("筛选后头上写明", "（筛选后）" in fs.split("\n")[0], fs.split("\n")[0])

kw = tools.call("list_tools", {"keyword": "截屏"})
chk("搜「截屏」命中截屏", "screen_shot" in kw, kw[:80])
chk("搜「截屏」不夹带文件工具", "write_file" not in kw)

# 「截图」不认是刻意的：只按名字筛。翻描述会误伤——read_clipboard 的描述里
# 提过「截图」，一搜就把它顶出来，模型还以为它是截图工具。
shot_word = tools.call("list_tools", {"keyword": "截图"})
chk("搜同义词「截图」不乱命中别人", "read_clipboard" not in shot_word)

en = tools.call("list_tools", {"keyword": "grep"})
chk("按英文名也搜得到", "grep（搜内容）" in en)

none = tools.call("list_tools", {"keyword": "不存在的工具名xyz"})
chk("搜不到时给话不炸", "没有符合条件的工具" in none)

print("— 排版 —")
fresh()
out = tools.call("list_tools", {})
chk("没有 markdown 星号", "**" not in out)
chk("没有反引号", "`" not in out)
chk("描述跟中文名重复的不再写一遍", "key_input（敲键盘）  敲键盘" not in out)
chk("行首不带多余空白以外的怪字符", all(ln == ln.strip() or ln.startswith("  ")
                                    for ln in out.split("\n")), "")
chk("长度可控（<4000 字，卡片不会被截断）", len(out) < 4000, len(out))

print("— MCP 工具算进来（模拟注册一个远端） —")
treg.register_remote("mcp__fake__hello", "示例：打个招呼。",
                     {"type": "object", "properties": {}},
                     lambda a: "hi", mode="read", group="mcp:fake")
try:
    out = tools.call("list_tools", {})
    chk("远端工具出现在目录里", "mcp__fake__hello" in out)
    chk("组标题写成 MCP · fake", "MCP · fake" in out, [ln for ln in out.split("\n") if "fake" in ln][:2])
    chk("总数跟着变", f"共 {total + 1} 个工具" in out)
finally:
    treg.REGISTRY.pop("mcp__fake__hello", None)

fresh()
print(f"\nlist_tools 测试：{PASS} 通过 / {FAIL} 失败")
sys.exit(1 if FAIL else 0)
