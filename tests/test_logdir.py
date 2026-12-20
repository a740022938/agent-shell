"""日志改道 测试：`AGENT_LOG_DIR` 说了算，测试别往用户的真日志里记账。

为什么专门测这个：回归脚本里有一堆**故意造错**的用例（模型返 500、命令失败、
收尾落盘失败），它们以前一句不落地写进 `data\\logs\\agent-YYYYMMDD.log`。
真出问题时翻日志，半屏是 mock 造的假账——排障先得扒一遍垃圾。
"""
import os
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import config, logging as logmod, batch, fsbatch, jobs  # noqa: E402

ok = 0
bad = 0


def chk(name, cond, extra=""):
    global ok, bad
    if cond:
        ok += 1
        print("  ok ", name)
    else:
        bad += 1
        print("  FAIL", name, extra)


print("— 没设环境变量时：还是老地方 data\\logs —")
os.environ.pop("AGENT_LOG_DIR", None)
chk("默认指回 data\\logs", logmod.log_dir() == config.data_dir("logs"), logmod.log_dir())
# jobs.FILE 是导入时定的：本进程可能带着回归脚本的环境变量起来，所以这条放到
# 子进程里验（下面「不设的时候照样在原处」那一段），别在这儿假设自己是干净的。

print("— 设了 AGENT_LOG_DIR：日志一个字都不许落到真目录 —")
tmp = Path(tempfile.mkdtemp(prefix="logtest-"))
os.environ["AGENT_LOG_DIR"] = str(tmp)
try:
    d = logmod.log_dir()
    chk("目录听环境变量的", d == tmp, d)
    chk("目录不存在会自己建", d.is_dir())

    mark = "测试标记-" + uuid.uuid4().hex[:8]
    logmod.log(mark)
    today = d / f"agent-{time.strftime('%Y%m%d')}.log"
    chk("写进了临时目录那份", today.exists() and mark in today.read_text(encoding="utf-8"))

    real = config.data_dir("logs") / f"agent-{time.strftime('%Y%m%d')}.log"
    leaked = real.exists() and mark in real.read_text(encoding="utf-8", errors="replace")
    chk("真日志里一个字都没多", not leaked, str(real))

    print("— 跑批产物 / 任务账也跟着走 —")
    code = (
        "import sys;sys.path.insert(0,r'%s');"
        "from core import jobs,fsbatch,batch;"
        "print(jobs.LOG_DIR);print(jobs.FILE);print(fsbatch._undo_path().parent);"
        "print(batch.log_dir())" % ROOT
    )
    env = {**os.environ, "AGENT_LOG_DIR": str(tmp), "PYTHONIOENCODING": "utf-8"}
    out = subprocess.run([sys.executable, "-X", "utf8", "-c", code], env=env,
                         capture_output=True, text=True, encoding="utf-8", timeout=60)
    lines = [x.strip() for x in (out.stdout or "").splitlines() if x.strip()]
    chk("子进程跑得动", out.returncode == 0 and len(lines) == 4, (out.returncode, out.stderr[-200:]))
    if len(lines) == 4:
        base = str(tmp).lower()
        chk("jobs 日志目录改道了", lines[0].lower().startswith(base), lines[0])
        chk("jobs.json 也改道了", lines[1].lower().startswith(base), lines[1])
        chk("fsbatch 撤销账改道了", lines[2].lower().startswith(base), lines[2])
        chk("batch 日志改道了", lines[3].lower().startswith(base), lines[3])

    # 函数是按「调用时」的环境算的，不是导入时定死——所以本进程也听
    chk("本进程调用时也听环境", batch.log_dir() == tmp, batch.log_dir())

    print("— 不设的时候照样在原处 —")
    clean = {k: v for k, v in os.environ.items() if k != "AGENT_LOG_DIR"}
    clean["PYTHONIOENCODING"] = "utf-8"
    code2 = "import sys;sys.path.insert(0,r'%s');from core import jobs;print(jobs.FILE);print(jobs.LOG_DIR)" % ROOT
    out2 = subprocess.run([sys.executable, "-X", "utf8", "-c", code2], env=clean,
                          capture_output=True, text=True, encoding="utf-8", timeout=60)
    got = [x.strip() for x in (out2.stdout or "").splitlines() if x.strip()]
    chk("干净环境子进程跑得动", out2.returncode == 0 and len(got) == 2, (out2.returncode, out2.stderr[-200:]))
    if len(got) == 2:
        chk("jobs 账回到 data\\jobs.json", Path(got[0]) == ROOT / "data" / "jobs.json", got[0])
        chk("任务日志回到 data\\jobs", Path(got[1]) == ROOT / "data" / "jobs", got[1])

    print("— 空环境变量当没设 —")
    os.environ["AGENT_LOG_DIR"] = "   "
    chk("空白值不生效", logmod.log_dir() == config.data_dir("logs"), logmod.log_dir())
finally:
    os.environ.pop("AGENT_LOG_DIR", None)
    shutil.rmtree(tmp, ignore_errors=True)

print()
print(f"日志改道测试 {ok}/{ok + bad}" + ("" if not bad else f"，失败 {bad}"))
sys.exit(0 if not bad else 1)
