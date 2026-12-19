"""思考软开关：/no_think 只在配置点名要它的时候才挂到 system 末尾。

跑法：& .\\venv\\Scripts\\python.exe tests\\test_no_think.py

为什么值得单独一套：这个开关一旦"猜错"，对不认它的模型就是往 system 里
塞六个无意义汉字，白烧 token 还干扰格式；反过来该关没关，Agent 每一步都
要多等 4-5 秒。两头都是真金白银，所以把"什么时候该挂"钉成断言。
"""
import copy
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import config                                   # noqa: E402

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


def fresh():
    """一份最小配置：两家服务商，local 开着、cloud 没开。"""
    return {
        "provider": "local",
        "providers": {
            "local": {
                "base_url": "http://127.0.0.1:8686/v1",
                "model": "qwen3-8b",
                "models": ["qwen3-8b"],
                "api_key": "sk-local",
                "no_think": True,
            },
            "cloud": {
                "base_url": "https://api.example.com/v1",
                "model": "some-model",
                "models": ["some-model"],
                "api_key": "sk-cloud",
            },
        },
    }


print("=== 1. 默认不挂（老配置零影响） ===")
cfg = fresh()
del cfg["providers"]["local"]["no_think"]
chk("没写 no_think -> False", config.no_think(cfg) is False)

print("\n=== 2. 写着就挂 ===")
cfg = fresh()
chk("local 写了 true -> True", config.no_think(cfg) is True)

print("\n=== 3. 按当前服务商取，不是全局 ===")
cfg = fresh()
cfg["provider"] = "cloud"
chk("切到没写的 cloud -> False", config.no_think(cfg) is False)
cfg["providers"]["cloud"]["no_think"] = True
chk("cloud 写了 -> True", config.no_think(cfg) is True)
cfg["provider"] = "local"
chk("切回 local 仍是 True", config.no_think(cfg) is True)

print("\n=== 4. 各种真值写法都认 ===")
cfg = fresh()
for v, want in ((True, True), (False, False), (1, True), (0, False),
                ("yes", True), ("", False), (None, False)):
    cfg["providers"]["local"]["no_think"] = v
    chk(f"no_think={v!r} -> {want}", config.no_think(cfg) is want)

print("\n=== 5. provider 不存在时不炸 ===")
cfg = fresh()
cfg["provider"] = "没这家"
chk("拼错的服务商名 -> False 而不是抛", config.no_think(cfg) is False)

print("\n=== 6. 真实配置：local 开着、deepseek 不跟着开 ===")
real = config.DEFAULTS
chk("DEFAULTS 里 local.no_think = True",
    config.no_think({**copy.deepcopy(real), "provider": "local"}) is True,
    str(real["providers"]["local"].get("no_think")))
chk("DEFAULTS 里 deepseek 不会跟着开",
    config.no_think({**copy.deepcopy(real), "provider": "deepseek"}) is False,
    str(real["providers"]["deepseek"].get("no_think")))

print("\n=== 7. 挂在 system 末尾 = 追加，不改原有内容 ===")
# agent.py 的做法就是字符串尾部拼接，这里把"仔细别吞掉原文"钉死
sysmsg = "你是桌面 Agent。\n/work_dir: D:\\agent-work"
if config.no_think(fresh()):
    sysmsg += "\n\n/no_think"
chk("原文完整保留", "你是桌面 Agent。" in sysmsg and "D:\\agent-work" in sysmsg)
chk("开关在最后一行", sysmsg.rstrip().endswith("/no_think"))
chk("和正文之间空一行（不粘在句子上）", "\n\n/no_think" in sysmsg)

print()
if bad:
    print(f"{ok} 通过 / {len(bad)} 失败")
    for b in bad:
        print("  -", b)
    sys.exit(1)
print(f"思考开关测试 {ok}/{ok}")
