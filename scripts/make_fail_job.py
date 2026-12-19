"""造一条**真的**会失败的后台任务：真命令、真报错、真日志。

不是手写一条假账：脚本先落一个真会 import 失败的 装依赖.py，
用 Scheduler 的 _do_run 原路跑一遍（和界面里点「跑」走的是同一段代码），
退出码、耗时、日志全是真跑出来的。跑完账本里就有这条，界面重启即可看到。
"""
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import jobs  # noqa: E402

WORK = Path(r"D:\agent-work")
WORK.mkdir(parents=True, exist_ok=True)
script = WORK / "装依赖.py"
script.write_text(
    "import sys\n"
    "print('开始装依赖…')\n"
    "print('读 requirements.txt')\n"
    "print('装 numpy … ok')\n"
    "print('装 nosuchmodule_xyz …')\n"
    "import nosuchmodule_xyz          # 故意不存在的包\n"
    "print('全装好了')\n", "utf-8")

# 先把上一轮脚本留下的假条目清掉（j5/j6 是我造的，不是真跑的）
for j in jobs.load():
    jobs.remove(j.get("id"))
print("账本清空 →", len(jobs.load()), "条", flush=True)

evts = []
sch = jobs.Scheduler(on_event=lambda kind, title, text: evts.append((kind, title, text)))

j = jobs.add("run", cmd="python -X utf8 装依赖.py", cwd=str(WORK),
             timeout=120, title="装依赖（故意的坑）")
jid = j["id"]
print("起任务", jid, flush=True)

sch._run_cmd({"id": jid, "kind": "run", "cmd": "python -X utf8 装依赖.py",
              "cwd": str(WORK), "timeout": 120, "title": "装依赖（故意的坑）"}, time.time())
t = sch._runs.get(jid)
if t is not None:
    t.join(180)

cur = [x for x in jobs.load() if x.get("id") == jid]
print("账本里现在是：", cur[0].get("state"), "code=", cur[0].get("code"),
      "seconds=", round(float(cur[0].get("seconds") or 0), 1), flush=True)
print("日志：", cur[0].get("log"), flush=True)
print("通知：", evts, flush=True)

print("---- 日志原文 ----", flush=True)
print(Path(cur[0]["log"]).read_text(encoding="utf-8", errors="replace"), flush=True)
print("---- 它会怎么说 ----", flush=True)
print(jobs.explain_error(jobs.scan_error(cur[0].get("log"))), flush=True)
