"""执行资源阈值收口测试：tools.exec 缺省回落现有硬编码，读不到配置不炸。

跑法：venv\\Scripts\\python.exe tests\\test_exec_cfg.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import config  # noqa: E402

OK = 0
BAD = 0


def chk(name, cond, detail=""):
    global OK, BAD
    if cond:
        OK += 1
        print(f"  ok  {name}")
    else:
        BAD += 1
        print(f"  FAIL {name}  {detail}")


print("— 缺省回落值与现有硬编码一致 —")
chk("默认超时 120", config.exec_cfg("default_timeout") == 120, config.exec_cfg("default_timeout"))
chk("超时上限 300", config.exec_cfg("max_timeout") == 300, config.exec_cfg("max_timeout"))
chk("前台截断 6000", config.exec_cfg("max_out") == 6000, config.exec_cfg("max_out"))
chk("后台默认超时 3600", config.exec_cfg("background_timeout") == 3600,
    config.exec_cfg("background_timeout"))
chk("回执截断 600", config.exec_cfg("text_keep") == 600, config.exec_cfg("text_keep"))

print("— 未知键回落 fallback / 0，不炸 —")
chk("未知键回落 fallback", config.exec_cfg("nope", 77) == 77, config.exec_cfg("nope", 77))
chk("未知键无 fallback 回落 0", config.exec_cfg("nope") == 0)

print("— 执行链路常量对齐配置 —")
from core.tools.builtin import shell, pyexec  # noqa: E402
chk("shell MAX_OUT 对齐 max_out", shell.MAX_OUT == config.exec_cfg("max_out", 6000), shell.MAX_OUT)
chk("pyexec MAX_OUT 对齐 max_out", pyexec.MAX_OUT == config.exec_cfg("max_out", 6000))
chk("pyexec MAX_TIMEOUT 对齐 max_timeout", pyexec.MAX_TIMEOUT == config.exec_cfg("max_timeout", 300))

from core import jobs  # noqa: E402
chk("jobs TEXT_KEEP 对齐 text_keep", jobs.TEXT_KEEP == config.exec_cfg("text_keep", 600), jobs.TEXT_KEEP)
chk("jobs 后台超时对齐 background_timeout", jobs.BG_TIMEOUT == config.exec_cfg("background_timeout", 3600))

print()
print(f"执行配置测试 {OK}/{OK + BAD}" + ("" if not BAD else f"，失败 {BAD}"))
sys.exit(0 if not BAD else 1)
