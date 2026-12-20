# -*- coding: utf-8 -*-
"""system_report 硬件报告工具。

守三件事：
1. 工具注册 / 中文名 / 分组都登记了（test_toolnames 那条护栏的补充）；
2. 显存三级兜底的纯函数：换算、名字匹配、无 N 卡时不炸；
3. 真机跑一次报告：分段齐全，显存不走 32 位截断的旧字段。

真机事故：旧链路用 WMI AdapterRAM 报显存，32 位字段超 4GB 截断，
12GB 的 RTX 3060 被说成 4GB。这个测试锁死新工具不再退回那个字段当真值。
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.tools import registry  # noqa: E402
from core.tools.builtin import system  # noqa: E402
from core.tools.loader import load_builtin  # noqa: E402

ok_n = bad_n = 0


def ok(cond, title):
    global ok_n, bad_n
    if cond:
        ok_n += 1
        print("  PASS ", title)
    else:
        bad_n += 1
        print("  FAIL ", title)


print("== 1. 注册与登记")
load_builtin()
ok("system_report" in registry.REGISTRY, "工具已注册")
t = registry.REGISTRY.get("system_report")
ok(t is not None and t.group == "system", "归到 system 组")
ok(t is not None and t.blocked_reason() is None, "只读工具在当前档位可用")

from core import toolnames  # noqa: E402
ok(toolnames.ZH.get("system_report") == "系统报告", "中文名已登记")
ok("system" in toolnames.GROUPS, "system 组标题已登记")

print("== 2. 纯函数：换算与匹配")
ok(system._gb(1024 ** 3) == "1.0 GB", "字节→GB 换算")
ok(system._gb(0) == "0", "0 字节不落错")
ok(system._gb(None) == "?", "采不到返回问号")

pool = [{"name": "NVIDIA GeForce RTX 3060", "vram_bytes": None}]
ok(system._match("RTX 3060", pool) is not None, "名字互相包含能匹配上")
ok(system._match("AMD Radeon", pool) is None, "对不上返回 None")
ok(system._match("", pool) is None, "空名字不匹配")

print("== 3. 兜底采集：没有 N 卡也不炸")
nv = system._nvidia_gpus()
ok(isinstance(nv, list), "nvidia-smi 返回列表（无 N 卡为空表）")
reg = system._registry_gpus()
ok(isinstance(reg, list), "注册表显存返回列表（非 Windows 为空表）")

print("== 4. 容错：脏输入不炸")
ok(system._fmt_net([], False) == ["  读不到网络适配器"], "空网卡给提示")
one = {"Description": "eth0", "IPAddress": ["192.168.1.2"],
       "DefaultIPGateway": ["192.168.1.1"], "MACAddress": "aa:bb"}
lines = system._fmt_net(one, False)
ok(lines and "192.168.1.2" in lines[0], "单条 dict 也能展开")
lines_d = system._fmt_net(one, True)
ok("aa:bb" in lines_d[0], "detail 模式带 MAC")

print("== 5. 真机报告")
report = system.system_report()
for section in ("【系统】", "【CPU】", "【内存】", "【显卡】", "【磁盘】", "【网络】"):
    ok(section in report, f"分段在：{section}")
ok("截断" not in report or "nvidia-smi" in report,
   "显存不是拿截断的 BIOS 字段当真值")
# 本机是 RTX 3060 12GB：nvidia-smi 路径应报出 12.0 GB
if "RTX 3060" in report:
    ok("12.0 GB" in report, "本机 3060 报出 12.0 GB（不是 4GB 截断）")
print("   报告正文：\n" + "\n".join("     " + x for x in report.splitlines()))

print(f"\nsystem_report 测试：{ok_n} 通过 / {bad_n} 失败")
sys.exit(1 if bad_n else 0)
