"""跑 Python：一段代码，或者一个 .py 文件。

这是干活的主力——批量改名、解析格式、算数据、调库，都比绕 PowerShell 顺手。
用的是**项目自己的 venv**，不是系统 python：pypdf / python-docx / openpyxl /
Pillow 都在里面，`run_shell` 里敲 `python` 敲到的可能是别的东西。

临时脚本写到 data\\tmp 里，跑完就删；要留证据的脚本让它写到工作目录去。
"""
import itertools
import os
import subprocess
import sys

from ... import config, execenv, execproc
from .. import registry
from ..registry import resolve, tool

_seq = itertools.count(1)
MAX_OUT = config.exec_cfg("max_out", 6000)
MAX_TIMEOUT = config.exec_cfg("max_timeout", 300)


@tool(
    "run_python",
    "跑一段 Python 代码或一个 .py 文件，返回输出（stdout 和报错一起）。"
    "环境是本项目自己的 venv，pypdf / python-docx / openpyxl / Pillow 都装好了。"
    "批量处理文件、解析格式、算数据、一次性的临时脚本都用它；临时脚本用 code 参数直接给，别落盘。"
    "当前目录是可访问目录的主目录。",
    {
        "type": "object",
        "properties": {
            "code": {"type": "string",
                     "description": "要跑的 Python 代码。和 file 二选一，两个都给就用 file"},
            "file": {"type": "string",
                     "description": "要跑的 .py 文件路径（在可访问目录里）"},
            "args": {"type": "string",
                     "description": "传给脚本的命令行参数，空格分隔。可选"},
            "timeout": {"type": "integer",
                        "description": f"最多跑几秒，默认 60，上限 {MAX_TIMEOUT}"},
        },
    },
    group="code",
    mode="exec",
)
def run_python(code: str = "", file: str = "", args: str = "",
               timeout: int = 60) -> str:
    try:
        limit = int(timeout)
    except (TypeError, ValueError):
        limit = 60
    limit = 5 if limit < 5 else (MAX_TIMEOUT if limit > MAX_TIMEOUT else limit)

    tmp = None
    if file:
        target = resolve(file)
        if not target.is_file():
            return f"文件不存在：{target}"
        if target.suffix.lower() != ".py":
            return f"这不是 .py 文件：{target.name}"
        script = target
    elif code.strip():
        tmpdir = config.DATA_DIR / "tmp"
        tmpdir.mkdir(parents=True, exist_ok=True)
        tmp = tmpdir / f"py-{os.getpid()}-{next(_seq)}.py"
        tmp.write_text(code, encoding="utf-8")
        script = tmp
    else:
        return "要么给 code，要么给 file——两个都空着没法跑。"

    cmd = [sys.executable, "-X", "utf8", str(script)]
    if args.strip():
        cmd += args.split()

    env = execenv.child_env(root=config.ROOT)
    env["PYTHONUTF8"] = "1"                     # 输出别按系统码页编，中文会乱
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONPATH"] = str(config.ROOT)        # 能在脚本里 import core.xxx

    p = None
    job = None
    try:
        p = subprocess.Popen(
            cmd, cwd=str(registry.WORK_DIR), env=env,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        job = execproc.attach_memory_limit(p, execproc.memory_limit_mb())
        out_b, err_b = p.communicate(timeout=limit)
        out = (out_b or b"").decode("utf-8", "replace")
        err = (err_b or b"").decode("utf-8", "replace")
        body = (out + err).strip()
        if not body:
            body = "(没有输出)"
        if len(body) > MAX_OUT:
            body = body[:MAX_OUT] + f"\n...（输出被截断，共 {len(body)} 字符）"
        head = f"exit={p.returncode}" + ("" if p.returncode == 0 else "  ← 有问题")
        return f"{head}\n{body}"
    except subprocess.TimeoutExpired:
        # communicate 超时不会自动收尸：先按进程树杀透（孙进程不漏网），再等主进程退出
        execproc.kill_tree(p.pid)
        try:
            p.wait(timeout=5)
        except subprocess.SubprocessError:
            pass
        return (f"跑了 {limit} 秒还没结束，已掐断。"
                "要么把 timeout 调大，要么把活儿拆小一点。")
    except Exception as e:                      # noqa: BLE001
        return f"启动失败：{type(e).__name__}: {e}"
    finally:
        execproc.close_job(job)
        if tmp is not None:
            try:
                tmp.unlink()
            except OSError:
                pass
