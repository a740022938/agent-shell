# -*- coding: utf-8 -*-
"""run_shell 的解释器解析。

真机事故：本机只装了 Windows PowerShell 5.1，没有 PowerShell 7，
PATH 里根本没有 `pwsh`。而 run_shell 写死 `["pwsh", ...]`，
界面进程一调就 FileNotFoundError [WinError 2]，模型只看见
「系统找不到指定的文件」，连试 echo / cmd /c 三条白烧了 3 步。

这个测试锁三件事：
1. 候选挑选是纯函数，坏候选要跳过、全空也要落到存在的 5.1
2. 项目自带 runtime/pwsh 能被找到并真起得来
3. **PATH 里没有 pwsh 时仍然能干活**——这才是真机症状
"""
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.tools.builtin import shell as sh

ok_n = bad_n = 0


def ok(cond, title):
    global ok_n, bad_n
    if cond:
        ok_n += 1
        print("  PASS ", title)
    else:
        bad_n += 1
        print("  FAIL ", title)


print("== 1. 候选挑选（纯函数，不起进程）")
runtime = str(ROOT / "runtime" / "pwsh" / "pwsh.exe")
ok(Path(runtime).exists(), "项目自带 runtime/pwsh/pwsh.exe 在")
ok(sh._pick_shell([runtime]) == runtime, "给绝对路径就用它")
fb = sh._pick_shell([])
ok(Path(fb).exists(), f"全空时退到存在的东西：{fb}")
ok(fb.lower().endswith("powershell.exe"), "最后一个候选必然是系统自带 powershell.exe")
ok(sh._pick_shell([r"C:\no\such\pwsh.exe", runtime]) == runtime, "坏候选跳过，继续找下一个")
ok(sh._pick_shell([None, "", "  ", runtime]) == runtime, "None/空串/空白都跳过")

print("== 2. _shell_exe 真实返回")
exe = sh._shell_exe()
ok(Path(exe).exists(), f"返回的是存在的路径：{exe}")
ok(sh._pick_shell([exe]) == exe, "这个路径本身可被挑中")

print("== 3. 真起一个常驻 shell")
out = sh.run_shell("echo hi-hi")
ok("hi-hi" in out, "echo 的输出拿到了")
r = sh.run_shell("[math]::Round(1.2345,2)")
ok("1.23" in r or "1.2345" in r or "cwd=" in r, "表达式能算")
r2 = sh.run_shell("$PSVersionTable.PSVersion.Major")
ok("7" in r2 or "5" in r2, "能报出版本号")

print("== 4. PATH 里没有 pwsh —— 真机症状的复现与修复")
env = dict(os.environ)
env["PATH"] = r"C:\Windows\System32;C:\Windows"
code = (
    "import sys; sys.path.insert(0, r'{root}'); "
    "from core.tools.builtin import shell as s; "
    "e = s._shell_exe(); print('EXE=' + e); "
    "r = s.run_shell('echo no-path-ok'); "
    "print('HASOK=' + str('no-path-ok' in r)); "
    "print('BAD=' + str('起不了 shell' in r or 'WinError 2' in r)); "
    "s._shutdown()"
).format(root=ROOT)
p = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True,
                   text=True, encoding="utf-8", errors="replace", timeout=240)
so = p.stdout or ""
ok("HASOK=True" in so, "剥掉 PATH 里的 pwsh 后，run_shell 仍然跑得出 echo")
ok("BAD=False" in so, "没有退化成「起不了 shell / WinError 2」")
ok("EXE=" in so and "runtime" in so.lower(), "它挑中项目自带的 runtime/pwsh")
print("   子进程输出：", so.replace("\n", " | ")[:320])
if p.stderr:
    print("   子进程 stderr：", (p.stderr or "").replace("\n", " | ")[:200])

print("== 4.5 颜色码：喂模型和卡片的那一份必须是纯文本")
# 真机事故：DeepSeek 调 run_shell 数 .py 文件，回包里 `Get-ChildItem` 带着
# \x1b[32;1m；模型读得懂，聊天的工具卡片读不懂，用户看到一串「[32;1m」。
ok(sh.plain("\x1b[32;1mName\x1b[0m") == "Name", "剥掉颜色码只留字")
ok(sh.plain("a\x1b[0m\x1b[1;31mb") == "ab", "复位码和叠色都剥掉")
ok(sh.plain("普通中文\n第二行") == "普通中文\n第二行", "没有颜色码时原样不动")
ok(sh.plain("") == "", "空串不炸")
ok("\x1b" not in sh.run_shell("Get-ChildItem -Path . | Select-Object -First 3 Name"),
   "真跑一条 Get-ChildItem，回包里已经没有转义码")

print("== 4.6 超时不再白等：自动转后台")
import re         # noqa: E402
import tempfile   # noqa: E402
_tmp = tempfile.mkdtemp(prefix="shell-handoff-")
os.environ["AGENT_LOG_DIR"] = _tmp          # jobs 账本改道，绝不碰真账
from core import jobs as _jobs   # noqa: E402


def _script_of(cmd):
    """后台那条命令是 `pwsh -File "脚本.ps1"`，把脚本路径抠出来看内容。"""
    m = re.search(r'-File "([^"]+)"', str(cmd or ""))
    return m.group(1) if m else ""


s = sh._session()
r = s.run("Start-Sleep -Seconds 6; 'done'", timeout=2)
ok("转到后台" in r, f"超时后自动转后台（首行：{r.splitlines()[0][:46]}）")
ok("job_tail" in r, "回包里给了「查进度用 job_tail <id>」")
live = [j for j in _jobs.load() if j.get("kind") == "run"]
ok(len(live) == 1, f"账本里多出一条后台命令（{len(live)} 条）")
ok("jobs" in str(live[0].get("log") if live else ""), "日志落在 jobs 目录下")
# 真机翻过车：原样交给 cmd.exe，Start-Sleep 被判成「不是内部或外部命令」。
# 所以必须落成 .ps1、用 pwsh -File 跑——这里就锁这一条。
sc1 = _script_of(live[0].get("cmd") if live else "")
ok(bool(sc1) and Path(sc1).exists(), f"交给后台的是 pwsh -File 脚本（{sc1}）")
ok("Start-Sleep" in (Path(sc1).read_text(encoding="utf-8-sig") if sc1 and Path(sc1).exists() else ""),
   "脚本里就是原来那条命令（PowerShell 语法没被 cmd 吃掉）")

r2 = s.run("$a = 1\nStart-Sleep -Seconds 6\n$a", timeout=2)
ok("转到后台" in r2, "多行命令超时也转后台")
live = [j for j in _jobs.load() if j.get("kind") == "run"]
ok(len(live) == 2, f"第二条也进账（{len(live)} 条）")
sc2 = _script_of(live[1].get("cmd") if len(live) > 1 else "")
ok(bool(sc2) and "$a = 1" in (Path(sc2).read_text(encoding="utf-8-sig")
                              if sc2 and Path(sc2).exists() else ""),
   "多行命令整段落进脚本")
for j in list(_jobs.load()):
    _jobs.remove(j.get("id"))
ok(_jobs.load() == [], "测完把测试账清干净")

print("== 5. 收摊")
sh._shutdown()
print(f"\nrun_shell 测试：{ok_n} 通过 / {bad_n} 失败")
sys.exit(1 if bad_n else 0)
