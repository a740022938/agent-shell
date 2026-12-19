"""另存为整条链的长跑：开记事本 → 写字 → 另存为 → 核对文件真的落盘。

为什么单独压这一条：它是「点 + 填 + 核对 + 提交 + 结果验证」五个环节连在一起，
前面几刀每一刀只验了其中一环。长跑能暴露的是**跨轮的状态污染**——
上一轮的对话框没关干净、焦点跑偏、记事本实例残留、文件名越攒越长。

每轮都换一个文件名，避免撞上「确认另存为」的覆盖提示。

跑法（项目根）：
    venv\\Scripts\\python.exe scripts\\stress_save_as.py
    set N=5 & venv\\Scripts\\python.exe scripts\\stress_save_as.py
"""
from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core import desktop, flows                    # noqa: E402

N = int(os.environ.get("N", "20"))
OUT = Path(r"D:\agent-work")
LOG = ROOT / "data" / "save-as-stress.log"
FLOW = "另存为整条链"

STEPS = [
    {"do": "focus", "window": "记事本"},
    {"do": "key", "keys": "ctrl+a"},
    {"do": "type", "text": "{{content}}"},
    {"do": "key", "keys": "ctrl+s"},
    {"do": "wait", "seconds": 1.2},
    {"do": "expect_window", "window": "另存为"},
    {"do": "type_ui", "window": "另存为", "name": "文件名:", "text": "{{save_path}}"},
    {"do": "expect_value", "window": "另存为", "name": "文件名:", "equals": "{{save_path}}"},
    {"do": "click_ui", "window": "另存为", "name": "保存(S)"},
    {"do": "wait", "seconds": 1.2},
    {"do": "expect_window", "window": "{{stem}}"},
]


def kill_notepad() -> None:
    """强杀记事本。

    用 WM_CLOSE 的话，万一上一轮没保存成功，会弹出「是否保存」把下一轮卡死。
    测试里不需要那份数据，杀干净最省事。
    """
    subprocess.run(["taskkill", "/IM", "notepad.exe", "/F"],
                   capture_output=True, shell=True)
    time.sleep(0.4)


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    flows.save(FLOW, STEPS, note="带变量：{{save_path}} {{content}} {{stem}}")
    rows = [f"# 另存为长跑 {time.strftime('%Y-%m-%d %H:%M:%S')}  N={N}"]
    ok_n = bad_n = 0
    t_all = time.time()

    for i in range(1, N + 1):
        stem = f"另存为长跑{i}"
        save_path = str(OUT / f"{stem}.txt")
        content = f"第 {i} 轮：流程自己写字、自己另存、自己核对"
        if os.path.exists(save_path):
            os.remove(save_path)

        t0 = time.time()
        kill_notepad()
        subprocess.run(["cmd", "/c", "start", "", "notepad.exe"], shell=True)

        # 等记事本窗口出来
        for _ in range(50):
            if desktop.find_window("记事本"):
                break
            time.sleep(0.1)
        time.sleep(0.5)

        out = flows.run(FLOW, {"save_path": save_path, "content": content, "stem": stem})
        good = "✗" not in out

        # 流程说成了不算数：磁盘上真有没有、内容对不对，自己再核一遍
        disk_ok = False
        disk_say = "文件不在"
        if os.path.exists(save_path):
            raw = Path(save_path).read_text(encoding="utf-8", errors="replace")
            disk_ok = content in raw
            disk_say = f"{len(raw)} 字{'对得上' if disk_ok else '对不上'}"

        dt = time.time() - t0
        finals = [ln.strip() for ln in out.splitlines() if "✗" in ln]
        rows.append("\t".join([
            str(i), "OK" if (good and disk_ok) else "FAIL", f"{dt:.1f}s",
            "流程全成" if good else ("卡在：" + (finals[0][:60] if finals else "?")),
            disk_say,
        ]))
        if good and disk_ok:
            ok_n += 1
        else:
            bad_n += 1
        print(f"{i:>2}/{N} {'✓' if good and disk_ok else '✗'} {dt:.1f}s  "
              f"流程={'全成' if good else '有败'}  磁盘={disk_say}")

    cost = time.time() - t_all
    rows.append(f"# 合计 {ok_n} 成 {bad_n} 败，用时 {cost:.0f} 秒")
    LOG.write_text("\n".join(rows) + "\n", encoding="utf-8")
    print(f"\n合计 {ok_n} 成 {bad_n} 败，{cost:.0f} 秒；账本 {LOG}")
    kill_notepad()
    return 0 if bad_n == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
