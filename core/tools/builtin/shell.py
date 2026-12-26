"""命令执行工具。默认禁用，必须显式放行才会出现在模型可用的工具里。

默认走**常驻会话**：同一个 PowerShell 进程连着用，`cd`、变量、函数都留着，
像你自己开着终端。每次执行完把当前目录回传，模型不至于忘了自己在哪。

串行加锁（一个终端不能两个人抢着敲），一条卡住就杀掉重建——
宁可丢状态，也不能把整个 agent 卡死。
嫌常驻有副作用时，设环境变量 `AGENT_SHELL_EPHEMERAL=1` 就退回「每条新进程」。
"""
import atexit
import io
import itertools
import os
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path

from ... import config, execenv, execproc
from .. import registry
from ..registry import tool

MARK = "__DOUBAO_SHELL_END__"
MAX_OUT = config.exec_cfg("max_out", 6000)
_seq = itertools.count(1)

# ANSI 转义：颜色（\x1b[32;1m）、复位、光标控制，都在这个形状里
_ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")

# 显式切目录的动词：cd / chdir / Set-Location / Push-Location。只拦命令文本里
# 写明的**绝对路径**越界；相对路径跟着当前目录走，交给跑完回读 cwd 的闸门。
_CD_VERB = re.compile(
    r'(?:^|;|&|\n)\s*(?:cd|chdir|Set-Location|Push-Location)\s+["\']?([^"\';&\n]+)',
    re.IGNORECASE)


def _outside_cd_target(command: str) -> str:
    """命令里显式 cd 到未授权绝对路径时返回该路径；否则空串。"""
    for m in _CD_VERB.finditer(command or ""):
        target = m.group(1).strip().strip('"').strip("'")
        if len(target) >= 2 and target[1] == ":" and not registry.is_inside(target):
            return target
    return ""


def plain(s: str) -> str:
    """剥掉 ANSI 颜色和光标控制码。

    pwsh 的输出被管道接走时仍可能按 Host 渲染（实测 `Get-ChildItem` 会带
    `\\x1b[32;1m`），git / pip / pytest 这类程序更是自己上色。模型读得懂，
    聊天里的工具卡片读不懂——用户看到的会是「[32;1m」这种乱码。
    """
    return _ANSI.sub("", s) if "\x1b" in s else s


def _ephemeral() -> bool:
    return os.environ.get("AGENT_SHELL_EPHEMERAL") == "1"


def _child_env() -> dict:
    """子进程环境：白名单精简后，把项目 venv 的 Scripts 前置进 PATH。

    逻辑上移到 execenv.child_env，与后台 job_run 共用一份拼接口径，避免漂移。
    """
    return execenv.child_env(root=config.ROOT)


def _pick_shell(cands) -> str:
    """从候选里挑第一个真实存在的；都不在就退到系统自带的 Windows PowerShell 5.1。

    单独抽出来是为了能测：真机上「PATH 里没有 pwsh」不是假设，是现状。
    """
    for c in cands:
        c = str(c or "").strip()
        if not c:
            continue
        try:
            if os.path.exists(c):
                return c
            if os.sep not in c and shutil.which(c):
                return shutil.which(c)
        except OSError:
            continue
    return str(Path(os.environ.get("SystemRoot", r"C:\Windows"))
               / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe")


def _shell_exe() -> str:
    """PowerShell 解释器：配置 > 项目自带 > PATH > 常见安装位 > 系统自带 5.1。

    为什么不能只写 "pwsh"：本机没装 PowerShell 7，PATH 里只有
    WindowsPowerShell\\v1.0。直接写 "pwsh" 时 Popen 抛 FileNotFoundError
    [WinError 2]，模型只看见「系统找不到指定的文件」，猜不透是 shell 本身
    没找到——真机里它连试 echo hello / cmd /c reg add 三条，白烧了 3 步才放弃。
    """
    cands = []
    try:
        cands.append(config.load().get("shell_exe"))
    except Exception:
        pass
    cands.append(str(config.ROOT / "runtime" / "pwsh" / "pwsh.exe"))
    cands.append("pwsh")
    cands.append(r"C:\Program Files\PowerShell\7\pwsh.exe")
    la = os.environ.get("LOCALAPPDATA")
    if la:
        cands.append(str(Path(la) / "Microsoft" / "WindowsApps" / "pwsh.exe"))
    return _pick_shell(cands)


class _Session:
    """一条常驻 pwsh。stdout 由读线程收进缓冲区，主线程等标记行出现。"""

    def __init__(self):
        self.lock = threading.RLock()
        self.exe = _shell_exe()
        self.p = None
        self.job = None
        self.out = None
        self.buf = []
        self.cond = threading.Condition()
        self.reader = None
        # 上一条命令成功跑完时所在的目录。超时转后台要用它——不然命令一转过去
        # 就落在工作目录，跟刚才 `cd` 进去的地方不是一回事。
        self.last_cwd = ""
        self._start()

    # ---- 进程 / 线程 ----

    def _start(self):
        try:
            self.p = subprocess.Popen(
                [self.exe, "-NoProfile", "-NonInteractive", "-Command", "-"],
                cwd=str(registry.WORK_DIR),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,          # 终端里 stderr 也是混着看的
                bufsize=0,                         # 二进制自己管编码，见 _write / _read
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                env=_child_env(),
            )
            self.job = execproc.attach_memory_limit(
                self.p, execproc.memory_limit_mb())
        except (FileNotFoundError, OSError) as e:
            self.p = None
            raise RuntimeError(f"找不到 PowerShell 解释器（{self.exe}）：{e}") from None
        # 输出侧统一按 UTF-8 读；pwsh 那一头用 OutputEncoding 钉死成 UTF-8
        self.out = io.TextIOWrapper(self.p.stdout, encoding="utf-8",
                                   errors="replace", newline="")
        with self.cond:
            self.buf = []
        self.reader = threading.Thread(target=self._read, daemon=True)
        self.reader.start()
        self._sweep_tmp()
        # 输出编码钉成 UTF-8，中文才原样回来。
        # 每条都得等它自己的标记，否则标记会积在缓冲区，下一条命令当场误判结束
        for line in ("[Console]::OutputEncoding=[Text.Encoding]::UTF8",
                     "$OutputEncoding=[Text.Encoding]::UTF8",
                     # 也别上色：这一路是喂给模型和聊天卡片的纯文本，
                     # 颜色码在卡片里就是一串「[32;1m」。老版 pwsh 没有 $PSStyle，跳过。
                     "if ($PSStyle) { $PSStyle.OutputRendering='PlainText' }"):
            self._write(line)
            self._wait_mark(10)

    def _write(self, line: str, mark: bool = True):
        """发一条命令进 stdin，可按需跟一个标记行。

        **必须按系统码页（GBK）发**：pwsh 从 stdin 读命令时用的是 InputEncoding，
        默认就是系统码页；我按 UTF-8 发过去，它按 GBK 解，中文立刻变「涓枃…」。
        在启动之后再设 InputEncoding 也来不及——解码器第一次读就定死了。
        所以这边不碰 InputEncoding，直接顺着它的码页说话。
        装不下的字符（emoji 之类）由调用方退回「写 .ps1 文件」。
        """
        p = self.p
        if p is None or p.stdin is None or p.poll() is not None:
            raise RuntimeError("shell 进程不在了")
        buf = line + "\n"
        if mark:
            # 每条命令后面跟一个「标记行」：cwd + 退出码 + 上句成败，一次带回来
            buf += (f'Write-Output "{MARK}|$((Get-Location).Path)'
                    f'|$LASTEXITCODE|$?"\n')
        p.stdin.write(buf.encode("mbcs", errors="strict"))   # mbcs = 系统码页
        p.stdin.flush()

    def _read(self):
        try:
            for line in self.out:
                with self.cond:
                    self.buf.append(line)
                    self.cond.notify_all()
        except (ValueError, OSError):
            pass

    def _wait_mark(self, timeout: float):
        """等标记行；返回 (输出行列表, 元信息字符串)。超时抛 TimeoutError。"""
        with self.cond:
            got = self.cond.wait_for(
                lambda: any(ln.startswith(MARK) for ln in self.buf), timeout)
            if not got:
                raise TimeoutError("等不到命令结束标记")
            out, meta = [], ""
            while self.buf:
                ln = self.buf.pop(0)
                if ln.startswith(MARK):
                    meta = ln[len(MARK):].strip().lstrip("|")
                    break
                out.append(ln)
            return out, meta

    def kill(self):
        p, self.p = self.p, None
        job, self.job = self.job, None
        self.out = None
        if p is None:
            return
        # 按进程树杀透：孙进程（常驻终端里再拉起的程序）不漏网
        execproc.kill_tree(p.pid)
        try:
            p.wait(timeout=3)
        except Exception:                      # noqa: BLE001
            pass
        execproc.close_job(job)

    def restart(self):
        self.kill()
        self._start()

    # ---- 干活 ----

    def run(self, command: str, timeout: float | None = None) -> str:
        timeout = timeout if timeout is not None else config.exec_cfg("default_timeout", 120)
        with self.lock:
            if self.p is None or self.p.poll() is not None:
                self._start()                  # 上次崩了，自己爬起来
            tmp_script = None
            try:
                tmp_script = self._send(command)
                lines, meta = self._wait_mark(timeout)
            except TimeoutError:
                # 不再「杀掉就完事」：这条命令多半是下载/安装/压片子，等了两分钟
                # 进度已经在那了，直接杀掉等于让用户白等一场再从头来。转后台接着跑。
                self.kill()
                return self._handoff(command, timeout)
            except RuntimeError as e:          # 进程中途没了
                self.kill()
                return f"shell 进程没了（{e}），下次调用会自动重开"
            finally:
                self._cleanup(tmp_script)
            out = "".join(lines).replace("\r\n", "\n").strip()
            cwd, code, ok = self._parse(meta)
            if not registry.is_inside(cwd):
                # 命令把终端带到了未授权目录：拉回工作目录，不把越界目录的输出带回去
                with self.lock:
                    self.restart()
                return (f"命令落到了未授权目录：{cwd}。已把终端拉回工作目录；"
                        f"只能在工作目录及已授权目录内操作，要放行别处请到 设置→额外目录。")
            if cwd and cwd != "?":
                self.last_cwd = cwd
            if len(out) > MAX_OUT:
                out = out[:MAX_OUT] + "\n...（输出截断）"
            head = f"cwd={cwd}"
            if code:
                head += f"  exit={code}"
            if ok:
                head += f"  ok={ok}"
            return plain(f"{head}\n{out}")

    def _send(self, command: str):
        """把命令送进去，返回要删的临时脚本（没写文件就 None）。

        两条路：
        - 单行、且系统码页装得下 → 直接走 stdin。这条保 cd / 变量，是「终端感」的来源。
        - 多行，或含 emoji 这类码页装不下的字符 → 落成 .ps1 再 `&` 执行。
          stdin 逐行模式下 pwsh 不会跨行等 here-string（实测整段被吞），
          没闭合的 `{` 还会把后面的标记行一起吃进去 → 永远等不到结束。
          文件是最稳的多行载体，utf-8-sig 的 BOM 让 pwsh 认得出编码。
        """
        text = command.rstrip()
        gbk_ok = True
        try:
            text.encode("mbcs")
        except UnicodeEncodeError:
            gbk_ok = False
        if "\n" not in text and gbk_ok:
            self._write(text, mark=True)
            return None
        tmp = config.DATA_DIR / "tmp"
        tmp.mkdir(parents=True, exist_ok=True)
        f = tmp / f"shell-{os.getpid()}-{next(_seq)}.ps1"
        f.write_text(text + "\n", encoding="utf-8-sig")
        self._write(f"& '{f}'", mark=True)
        return f

    def _handoff(self, command: str, timeout: float) -> str:
        """前台等超时：把同一条命令转到后台接着跑，别让这两分钟白等。

        为什么是「重跑」而不是「续跑」：命令是这条常驻 pwsh 的子进程，杀 shell 时
        它已经跟着死了，没有可交接的句柄。所以是从零重跑到后台——但至少活儿有人
        接着看、结果会自己回来，界面也不必再卡一个超时。

        多行命令落成 .ps1 再交给后台（和前台走同一条路），单行原样交。
        """
        text = command.rstrip()
        cwd = self.last_cwd if (self.last_cwd and registry.is_inside(self.last_cwd)) else ""
        # 一律落成 .ps1 再用 pwsh -File 跑：后台那条是 cmd.exe 起的（jobs 用 shell=True），
        # 把 PowerShell 语法原样交给 cmd，`Start-Sleep` / `Get-ChildItem` 会一律被判成
        # 「不是内部或外部命令」——真机验收就是这么翻的车。
        run_cmd, note = text, ""
        try:
            tmp = config.DATA_DIR / "tmp"
            tmp.mkdir(parents=True, exist_ok=True)
            f = tmp / f"job-handoff-{os.getpid()}-{next(_seq)}.ps1"
            f.write_text(text + "\n", encoding="utf-8-sig")
            run_cmd = f'"{_shell_exe()}" -NoProfile -NonInteractive -File "{f}"'
        except Exception as e:                             # noqa: BLE001
            note = f"（落脚本没成，只能原样交给 cmd 试试：{e}）"

        head = " ".join((text.splitlines() or [""])[0].split())[:24]
        title = f"转后台·{head}" if head else "前台超时转后台"
        try:
            from ... import jobs
            job = jobs.add("run", cmd=run_cmd, cwd=cwd,
                           timeout=config.exec_cfg("background_timeout", 3600),
                           title=title)
        except Exception as e:                             # noqa: BLE001
            return (f"超时（{timeout:.0f}s），已把这个 shell 杀掉重启——"
                    f"cd 和变量都丢了，重试前先确认当前目录"
                    f"（想转后台也没成：{type(e).__name__}: {e}）")
        return (f"超时（{timeout:.0f}s）还没跑完，已经把它转到后台了（{job['id']}）{note}。\n"
                f"后台是从零重跑的，刚才那 {timeout:.0f} 秒白等了；"
                f"但它会一直跑到结束，不会再被掐。\n"
                f"不用在这儿等：跑完结果会自己回来，也会有人告诉你。"
                f"想知道到哪一步了用 job_tail {job['id']}。\n"
                f"cd 和变量都丢了（换了新进程），它跑在 {cwd or '工作目录'}。")

    @staticmethod
    def _parse(meta):
        if not meta:
            return ("?", "", "")
        parts = meta.split("|")
        cwd = parts[0] if parts else "?"
        code = parts[1] if len(parts) > 1 else ""
        ok = parts[2] if len(parts) > 2 else ""
        return (cwd or "?", code or "", ok)

    @staticmethod
    def _sweep_tmp():
        """清掉一天前的多行脚本；正常情况它们跑完就删了，剩下的都是异常退出的。"""
        d = config.DATA_DIR / "tmp"
        if not d.exists():
            return
        cutoff = time.time() - 86400
        # job-handoff-*：前台超时转后台时留下的多行脚本，跑完也该清
        for f in list(d.glob("shell-*.ps1")) + list(d.glob("job-handoff-*.ps1")):
            try:
                if f.stat().st_mtime < cutoff:
                    f.unlink()
            except OSError:
                pass

    @staticmethod
    def _cleanup(f):
        """多行命令落成的临时脚本，跑完就删——里面可能有你的路径和密钥。"""
        if not f:
            return
        try:
            Path(f).unlink()
        except OSError:
            pass


_SESSION = None
_SESSION_LOCK = threading.Lock()


def _session() -> _Session:
    global _SESSION
    with _SESSION_LOCK:
        if _SESSION is None or _SESSION.p is None:
            _SESSION = _Session()
        return _SESSION


def _shutdown():
    global _SESSION
    with _SESSION_LOCK:
        s, _SESSION = _SESSION, None
    if s is not None:
        s.kill()


atexit.register(_shutdown)


def exec_once(command: str, cwd: str = "", timeout: int | None = None) -> dict:
    """一次性进程，返回结构化结果 `{code, out, cwd}`。

    给验收 / 自检这类需要拿退出码做硬判断的链路用：常驻终端返回的是拼好的
    字符串，退出码埋在里面，没法机核。这里不共享常驻状态，跑完就退。
    """
    exe = _shell_exe()
    timeout = timeout if timeout is not None else config.exec_cfg("default_timeout", 120)
    cwd_path = cwd or str(registry.WORK_DIR)
    if not registry.is_inside(cwd_path):
        return {"code": -1,
                "out": f"目录越界：{cwd_path} 不在工作目录或已授权目录内"
                       f"（要放行请到 设置→额外目录）",
                "cwd": cwd_path}
    outside = _outside_cd_target(command)
    if outside:
        return {"code": -1,
                "out": f"命令要切到未授权目录：{outside}。只能在工作目录及已授权目录内操作。",
                "cwd": cwd_path}
    p = None
    job = None
    try:
        p = subprocess.Popen(
            [exe, "-NoProfile", "-NonInteractive", "-Command", command],
            cwd=cwd_path,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            env=_child_env(),
        )
        job = execproc.attach_memory_limit(p, execproc.memory_limit_mb())
        out_b, err_b = p.communicate(timeout=timeout)
        out = out_b or ""
        if err_b:
            out += "\n[stderr]\n" + err_b
        out = plain(out.strip())
        if len(out) > MAX_OUT:
            out = out[:MAX_OUT] + "\n...（输出截断）"
        return {"code": p.returncode, "out": out, "cwd": cwd_path}
    except subprocess.TimeoutExpired:
        execproc.kill_tree(p.pid)
        try:
            p.wait(timeout=5)
        except subprocess.SubprocessError:
            pass
        return {"code": -1, "out": f"超时（{timeout}s）", "cwd": cwd_path}
    except (FileNotFoundError, OSError) as e:
        return {"code": -1, "out": f"起不了 shell（{exe}）：{e}", "cwd": cwd_path}
    finally:
        execproc.close_job(job)


def _run_once(command: str, timeout: int) -> str:
    """老路子：每条一个新进程。干净、互不影响，但 cd 和变量留不下来。"""
    r = exec_once(command, timeout=timeout)
    return f"exit={r['code']}\ncwd={r['cwd']}\n{r['out']}"


@tool(
    "run_shell",
    "执行一条 PowerShell 命令并返回输出。默认是一个常驻终端：cd、变量会留着，"
    "改完目录后面几条都跟着走；返回里会带回当前目录。"
    "只在需要运行本地脚本或系统命令时用。"
    "要跑超过两分钟才完的活（下大文件、装依赖、压视频），直接走 job_run 更合适；"
    "万一在 run_shell 里超时了，这条命令会自动转到后台接着跑，不会白等。",
    {
        "type": "object",
        "properties": {
            "command": {"type": "string", "description": "要执行的命令"},
            "timeout": {"type": "integer", "description": "超时秒数，默认 120"},
            "reset": {"type": "boolean",
                      "description": "true = 执行前先把 shell 重启回工作目录（状态全清）"},
        },
        "required": ["command"],
    },
    danger=True,
    group="shell",
)
def run_shell(command: str, timeout: int | None = None, reset: bool = False) -> str:
    timeout = timeout if timeout is not None else config.exec_cfg("default_timeout", 120)
    outside = _outside_cd_target(command)
    if outside:
        return (f"命令要切到未授权目录：{outside}。只能在工作目录及已授权目录内操作"
                f"（要放行请到 设置→额外目录）。")
    try:
        if _ephemeral():
            return _run_once(command, timeout)
        s = _session()
        if reset:
            with s.lock:
                s.restart()
        return s.run(command, timeout)
    except RuntimeError as e:
        return f"起不了 shell：{e}"
