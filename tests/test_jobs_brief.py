# -*- coding: utf-8 -*-
"""后台任务跑完之后，怎么把结论讲给模型听（core.agent.jobs_brief）。

真机症状：模型用 job_run 把活丢到后台，跑完了界面插一条 ✅ 给人看，
模型下一轮**不知道**——只能等人再问一句「它跑完了吗」才去 job_tail。
这段就是补那一条：一条一行、只说结论、给出去哪拉细节。

跑法：venv\\Scripts\\python.exe tests\\test_jobs_brief.py
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.agent import jobs_brief   # noqa: E402

ok_n = bad_n = 0


def ok(title, cond, detail=""):
    """注意参数顺序：标题在前、判断在后（本文件统一这么调用）。"""
    global ok_n, bad_n
    if cond:
        ok_n += 1
        print("  PASS ", title)
    else:
        bad_n += 1
        print("  FAIL ", title, f"\n        {detail}")


print("== 1. 成功和失败各一条，都讲清楚")
ev = [
    {"kind": "run", "id": "j7", "title": "压 4K",
     "text": "$ ffmpeg -i a.mp4\nframe= 900\n完成，用时 3 分 20 秒"},
    {"kind": "fail", "id": "j8", "title": "装 A",
     "text": "$ msiexec /i a.msi\n错误 1603：致命错误"},
]
txt = jobs_brief(ev)
ok("成功那条带 id 和名字", "j7" in txt and "压 4K" in txt, txt)
ok("说成「跑完了」", "跑完了" in txt, txt)
ok("失败那条也在", "j8" in txt and "装 A" in txt, txt)
ok("失败说成「跑失败了」", "跑失败了" in txt, txt)
ok("没把 `$ 命令` 回显抄给模型（浪费上下文）", "ffmpeg -i" not in txt, txt)
ok("结尾那行结论留住了", "3 分 20 秒" in txt, txt)
ok("给了自己拉细节的办法", "job_tail" in txt, txt)
ok("明确让它别再等", "不用再等" in txt or "别再等它" in txt, txt)

print("== 2. 边界")
ok("空表返回空串（不硬造一段）", jobs_brief([]) == "", jobs_brief([]))
ok("None 也不炸", jobs_brief(None) == "", jobs_brief(None))
seven = [{"kind": "run", "id": f"j{i}", "title": f"活{i}", "text": "ok"}
         for i in range(1, 8)]
many = jobs_brief(seven)
ok("最多只带 5 条（上下文要省）", many.count("\n- ") + many.startswith("- ") == 5,
   many)
ok("留的是最近 5 条", "活7" in many and "活2" not in many, many)
long = jobs_brief([{"kind": "run", "id": "j1", "title": "长", "text": "字" * 2000}])
ok("单条正文截到 300 字内", len(long) < 500, f"长度 {len(long)}")
ok("只记 run/fail/flow（watch 传进来也不当结果）",
   "盯窗口" not in jobs_brief([{"kind": "watch", "id": "j2", "title": "盯窗口",
                               "text": "变了"}]), "watch 混进来了")

print(f"\njobs_brief 测试：{ok_n} 通过 / {bad_n} 失败")
sys.exit(1 if bad_n else 0)
