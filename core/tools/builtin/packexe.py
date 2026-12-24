"""把一个 Python 脚本打包成 Windows exe（PyInstaller）。

前面的工具都是「跑一下脚本」，缺的是把脚本做成一个能独立双击运行的 exe：
- 入口脚本必须在可访问目录内（走 resolve 沙箱闸门，越界拒）；
- 产物 exe 落到工作目录 `dist/`；打包中间产物（build、.spec）放临时目录，跑完清掉；
- 只负责打包成 exe，不负责启动它——exe 能不能跑由验收判据（build_exe 的冒烟）核。

打包期依赖 PyInstaller，装在项目自己的 venv 里；用 `sys.executable` 调，
绑的就是当前这个解释器，被打包脚本 import 到的第三方库也得在同一个 venv 里。
"""
import itertools
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

from ... import config
from ...readers import size_text
from .. import registry
from ..registry import resolve, tool

_seq = itertools.count(1)
MAX_TIMEOUT = 600
MAX_OUT = 6000
# 文件名里的 Windows 非法字符
_BAD_NAME = re.compile(r'[\\/:*?"<>|\r\n\t]')


def _clean_name(name: str, fallback: str) -> str:
    """把 exe 名清理成合法文件名；空了就退回 fallback。"""
    n = _BAD_NAME.sub("", (name or "").strip()).strip()
    n = n.strip(" .")
    return n or fallback


def _tmp_dir() -> Path:
    d = config.DATA_DIR / "tmp" / f"pkgexe-{os.getpid()}-{next(_seq)}"
    d.mkdir(parents=True, exist_ok=True)
    return d


@tool(
    "package_exe",
    "把一个 Python 脚本用 PyInstaller 打包成 Windows 可执行文件（.exe）。"
    "默认打成单文件 exe，产物落到工作目录 dist/ 下。入口脚本在可访问目录内；"
    "脚本依赖的第三方库必须和本项目 venv 在同一环境里才能被打进去。"
    "这个工具只负责打包，不启动 exe；能不能运行由后续验收/冒烟判据核。",
    {
        "type": "object",
        "properties": {
            "entry": {"type": "string",
                      "description": "入口 .py 脚本路径（可访问目录内），如 main.py"},
            "name": {"type": "string",
                     "description": "生成的 exe 名（不含扩展名）；不给就用入口脚本名"},
            "onefile": {"type": "boolean",
                        "description": "打成单个独立 exe（默认 true）；false 打成一个目录包"},
            "console": {"type": "boolean",
                        "description": "保留控制台窗口（默认 true）；false 为无窗口的后台/图形程序"},
            "hidden": {"type": "string",
                       "description": "额外隐藏导入的模块名，逗号分隔（PyInstaller 没自动扫到时用），可选"},
            "timeout": {"type": "integer",
                        "description": f"打包最多跑几秒，默认 300，上限 {MAX_TIMEOUT}"},
        },
        "required": ["entry"],
    },
    group="code",
    mode="exec",
    timeout=MAX_TIMEOUT,
)
def package_exe(entry: str, name: str = "", onefile: bool = True,
                console: bool = True, hidden: str = "", timeout: int = 300) -> str:
    # ── 入口校验 ──
    try:
        script = resolve(entry)
    except PermissionError as e:
        return f"入口路径越界：{e}"
    if not script.is_file():
        return f"入口脚本不存在：{script}"
    if script.suffix.lower() != ".py":
        return f"入口不是 .py 文件：{script.name}"

    try:
        limit = int(timeout)
    except (TypeError, ValueError):
        limit = 300
    limit = 30 if limit < 30 else (MAX_TIMEOUT if limit > MAX_TIMEOUT else limit)

    base = script.stem
    exe_name = _clean_name(name, base)

    # dist 固定在工作目录下；中间产物（build、.spec）走临时目录，跑完清掉。
    dist = registry.WORK_DIR / "dist"
    dist.mkdir(parents=True, exist_ok=True)
    tmp = _tmp_dir()
    work = tmp / "build"
    spec = tmp

    cmd = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm", "--clean",
        "--onefile" if onefile else "--onedir",
        "--console" if console else "--windowed",
        "--name", exe_name,
        "--distpath", str(dist),
        "--workpath", str(work),
        "--specpath", str(spec),
    ]
    for mod in [m.strip() for m in (hidden or "").split(",") if m.strip()]:
        cmd += ["--hidden-import", mod]
    cmd.append(str(script))

    env = dict(os.environ)
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"

    t0 = time.time()
    try:
        p = subprocess.run(cmd, cwd=str(registry.WORK_DIR), env=env,
                           capture_output=True, timeout=limit,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired:
        return (f"打包跑了 {limit} 秒还没结束，已掐断。把脚本拆小一点，或调大 timeout。")
    except Exception as e:  # noqa: BLE001
        return f"打包进程起不来：{type(e).__name__}: {e}"

    out = (p.stdout or b"").decode("utf-8", "replace")
    err = (p.stderr or b"").decode("utf-8", "replace")
    body = (out + err).strip()

    # ── 找产物：单文件 dist/<name>.exe；目录包 dist/<name>/<name>.exe ──
    exe: Path | None = None
    cand = dist / f"{exe_name}.exe"
    if cand.is_file():
        exe = cand
    else:
        inner = dist / exe_name / f"{exe_name}.exe"
        if inner.is_file():
            exe = inner

    elapsed = time.time() - t0

    if p.returncode != 0 or exe is None:
        tail = "\n".join(body.splitlines()[-30:])
        reason = f"退出码 {p.returncode}" if p.returncode != 0 else "没找到生成的 exe"
        return (f"打包失败（{reason}，{elapsed:.1f}s）：\n{tail or '(无输出)'}")

    size = exe.stat().st_size
    head = (f"已打包 → {exe}（{size_text(size)}，{elapsed:.1f}s）"
            f"{'单文件' if onefile else '目录包'}")
    if size == 0:
        return f"打包出的 exe 是空文件：{exe}"
    # __ART__ 标记行：登记进产物账 / 界面卡，不回灌给模型（strip 会剥掉）。
    return f"{head}\n__ART__ {exe}"
