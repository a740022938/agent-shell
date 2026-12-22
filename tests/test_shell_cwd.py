# -*- coding: utf-8 -*-
"""K4 shell cwd 围栏：命令只能落在工作目录及已授权目录内。

两层闸门：
1. 命令文本里显式 cd 到未授权绝对路径 → 前置拒绝（不起进程）
2. 一次性进程的 cwd 越界 → 拒绝；常驻终端跑完回读 cwd 越界 → 拉回工作目录
"""
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import config, tools  # noqa: E402
from core.tools import registry  # noqa: E402
from core.tools.builtin import shell as sh  # noqa: E402

ok_n = bad_n = 0


def ok(cond, title, extra=""):
    global ok_n, bad_n
    if cond:
        ok_n += 1
        print("  PASS ", title)
    else:
        bad_n += 1
        print("  FAIL ", title, extra)


tmp = Path(tempfile.mkdtemp(prefix="agent-shell-cwd-"))
cfg = config.load()
cfg["work_dir"] = str(tmp)
cfg["enable_shell"] = True
tools.configure(cfg)

print("== 1. 纯函数：识别显式切目录")
ok(sh._outside_cd_target("cd C:\\Windows") == "C:\\Windows",
   "cd 到系统目录被认出", sh._outside_cd_target("cd C:\\Windows"))
ok(sh._outside_cd_target("Set-Location D:\\no\\such") == "D:\\no\\such",
   "Set-Location 也认", sh._outside_cd_target("Set-Location D:\\no\\such"))
ok(sh._outside_cd_target("Push-Location C:\\Windows\\System32") == "C:\\Windows\\System32",
   "Push-Location 也认")
ok(sh._outside_cd_target("echo hi") == "", "没有切目录返回空")
ok(sh._outside_cd_target("cd subdir") == "", "相对路径不前置拦（交给回读闸门）")
# 工作目录内的绝对路径放行
inside = str(tmp)
ok(sh._outside_cd_target(f"cd {inside}") == "", "工作目录内路径放行",
   sh._outside_cd_target(f"cd {inside}"))

print("== 2. exec_once cwd 围栏")
r = sh.exec_once("echo hi-cwd", cwd=str(tmp))
ok(r["code"] == 0 and "hi-cwd" in r["out"], "工作目录内命令能跑", r["out"][:80])
r = sh.exec_once("echo hi", cwd=r"C:\Windows")
ok(r["code"] == -1 and "越界" in r["out"], "cwd 指向系统目录被拒", r["out"][:80])
r = sh.exec_once("cd C:\\Windows; echo hi")
ok(r["code"] == -1 and "未授权目录" in r["out"], "命令里 cd 到系统目录被拒", r["out"][:80])

print("== 3. run_shell 前置拒绝（不起常驻终端）")
out = sh.run_shell("cd C:\\Windows\\System32")
ok("未授权目录" in out, "run_shell 切到系统目录被拒", out[:80])
out2 = sh.run_shell("echo back-in-workdir")
ok("back-in-workdir" in out2, "回到工作目录仍能正常跑", out2[:80])

sh._shutdown()
print(f"\nshell cwd 围栏测试：{ok_n} 通过 / {bad_n} 失败")
sys.exit(1 if bad_n else 0)
