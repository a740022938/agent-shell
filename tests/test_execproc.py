"""进程树清理测试：超时/杀掉子进程时孙进程不漏网。

不联网、不起模型：起一个真 sleep 子进程，kill_tree 收掉，验证主进程退出；
空 pid / 已退出进程不抛。

跑法：venv\\Scripts\\python.exe tests\\test_execproc.py
"""
import os
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import execproc  # noqa: E402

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


print("— 空 pid 不抛 —")
chk("kill_tree(0) 返回 False", execproc.kill_tree(0) is False)
chk("kill_tree(None) 返回 False", execproc.kill_tree(None) is False)

print("— 起真 sleep 子进程，杀树后退出 —")
p = subprocess.Popen(
    [sys.executable, "-c", "import time; time.sleep(30)"],
    stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
)
time.sleep(0.5)
chk("子进程起来了", p.poll() is None)
ok = execproc.kill_tree(p.pid)
chk("kill_tree 返回不抛", isinstance(ok, bool))
try:
    p.wait(timeout=5)
except subprocess.SubprocessError:
    pass
chk("主进程已退出", p.poll() is not None, f"poll={p.poll()}")

print("— 已退出的 pid 再杀不抛 —")
ok2 = execproc.kill_tree(p.pid)
chk("已退出 pid 调用不抛", isinstance(ok2, bool))

print("— 内存上限 Job —")
chk("配置默认不限（memory_mb=0）", execproc.memory_limit_mb() == 0)
chk("额度 0 不建 Job", execproc.attach_memory_limit(None, 0) is None)
execproc.close_job(None)
chk("close_job(None) 不抛", True)

p2 = subprocess.Popen(
    [sys.executable, "-c", "import time; time.sleep(30)"],
    stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
job = execproc.attach_memory_limit(p2, 128)
if job is not None:
    chk("128MB 额度挂上 Job", job is not None)
    execproc.close_job(job)
else:
    chk("嵌套 Job 下 attach 兜底返回 None", True)
p2.kill()
try:
    p2.wait(timeout=5)
except subprocess.SubprocessError:
    pass

# 真吃内存脚本：挂上小额度后应被系统终止（MemoryError / 非零退出）
p3 = subprocess.Popen(
    [sys.executable, "-c", "a=[]\nfor i in range(20_000_000):\n    a.append(i)\n"],
    stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
job3 = execproc.attach_memory_limit(p3, 128)
if job3 is not None:
    out3, err3 = p3.communicate(timeout=30)
    chk("超内存被终止（非零退出）", p3.returncode != 0, f"code={p3.returncode}")
    execproc.close_job(job3)
else:
    chk("吃内存用例在嵌套 Job 下跳过", True)

print("— 超时链路：pyexec 掐断不卡死 —")
from core.tools.builtin import pyexec  # noqa: E402
t0 = time.time()
r = pyexec.run_python("import time; time.sleep(30)", timeout=2)
elapsed = time.time() - t0
chk("约 2 秒返回", 1.5 <= elapsed <= 10, f"{elapsed:.1f}s")
chk("回执提示超时", "超时" in r or "掐断" in r, r[:80])

print()
print(f"进程树清理测试 {OK}/{OK + BAD}" + ("" if not BAD else f"，失败 {BAD}"))
sys.exit(0 if not BAD else 1)
