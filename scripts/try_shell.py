"""真机验证常驻 PowerShell：cd / 变量留着，cwd 会回传，卡住能自愈。

只读不写你的配置，跑完不留痕。
"""
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import config, tools  # noqa: E402

checks = []


def chk(name, ok, detail=""):
    checks.append(bool(ok))
    print(("  ok  " if ok else "  NG  ") + name + (f"   [{detail}]" if detail else ""))


def main():
    cfg = config.load()
    cfg["enable_shell"] = True
    cfg["access"] = "full"
    tools.configure(cfg)
    tools.load_builtin()

    wd = str(tools.WORK_DIR)
    print(f"工作目录 {wd}\n")

    print("— 基本执行 —")
    out = tools.call("run_shell", {"command": "echo hi"})
    chk("返回带 cwd 和成败", "cwd=" in out and "ok=" in out, out.splitlines()[0])
    chk("输出对", "hi" in out)

    print("— cd 留着（这是关键）—")
    r1 = tools.call("run_shell", {"command": "cd .."})
    cwd1 = r1.split("cwd=")[1].split()[0] if "cwd=" in r1 else ""
    chk("cd 之后 cwd 变了", cwd1 and cwd1.rstrip("\\") != wd.rstrip("\\"), cwd1)
    r2 = tools.call("run_shell", {"command": "(Get-Location).Path"})
    chk("下一条还在新目录", cwd1.strip() in r2, r2.splitlines()[-1][:60])
    tools.call("run_shell", {"command": f"cd '{wd}'"})
    r3 = tools.call("run_shell", {"command": "(Get-Location).Path"})
    chk("能切回来", wd.rstrip("\\") in r3, r3.splitlines()[-1][:60])

    print("— 变量留着 —")
    tools.call("run_shell", {"command": "$agentTest = 42"})
    r = tools.call("run_shell", {"command": "$agentTest + 1"})
    chk("上一句的变量还在", "43" in r, r.splitlines()[-1])

    print("— 中文不乱码 —")
    r = tools.call("run_shell", {"command": 'Write-Output "中文测试 abc"'})
    chk("中文原样回来", "中文测试" in r, r.splitlines()[-1])

    print("— 出错也不炸 —")
    r = tools.call("run_shell", {"command": "Get-Item C:\\definitely-not-here-xyz"})
    chk("报错有反馈", ("找不到" in r or "not" in r.lower()
                       or "Cannot" in r or "Error" in r),
        r.splitlines()[-1][:70])
    r = tools.call("run_shell", {"command": "echo still-alive"})
    chk("报错之后 shell 还活着", "still-alive" in r)

    print("— 卡住会自愈 —")
    t0 = time.time()
    r = tools.call("run_shell", {"command": "Start-Sleep -Seconds 10", "timeout": 2})
    cost = time.time() - t0
    chk("超时被掐断", "超时" in r, f"{cost:.1f}s")
    chk("真按 timeout 掐的", cost < 8, f"{cost:.1f}s")
    r = tools.call("run_shell", {"command": "echo back"})
    chk("掐断后自动重开", "back" in r and "ok=True" in r, r.splitlines()[0])

    print("— reset 回工作目录 —")
    tools.call("run_shell", {"command": "cd C:\\Windows"})
    r = tools.call("run_shell", {"command": "(Get-Location).Path", "reset": True})
    chk("reset 之后回工作目录", wd.rstrip("\\") in r, r.splitlines()[-1][:60])

    print("— 多行命令 —")
    cmd = "foreach ($i in 1..3) {\n  Write-Output \"行$i\"\n}"
    r = tools.call("run_shell", {"command": cmd})
    chk("多行块能跑完", r.count("行") >= 3, r.splitlines()[:4])

    print(f"\n常驻 shell 验证 {sum(checks)}/{len(checks)}:",
          "通过" if all(checks) else "失败")
    return 0 if all(checks) else 1


if __name__ == "__main__":
    sys.exit(main())
