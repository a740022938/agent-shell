"""装软件：把「一个安装包」翻译成「一条能在后台跑、跑完还能验收的命令」。

为什么单独一个文件，不复用 run_shell：装软件和跑脚本的失败方式不一样。
脚本挂了看 traceback 就懂；安装器挂了只给你一个退出码 1603，什么也不说。
所以这里必须有两样东西——**退出码字典**和**装完的验收**，缺一个就等于没装过。

三条规矩：

1. **静默参数不能瞎猜**。.msi 有标准（`/qn /norestart`），.exe 没有——Inno 用 `/VERYSILENT`、
   NSIS 用 `/S`、InstallShield 又是另一套。猜错的后果不是报错，是弹出一个向导窗口
   在那儿等人点下一步，而人不在。
2. **装完必须验**。退出码 0 只说明「安装器自己认为自己成功了」，不代表软件真的在。
   验法就三种：文件在不在、命令能不能跑、注册表有没有登记。
3. **UAC 拦不住，但要说清**。没有管理员权限时装到 Program Files 会弹提权框，
   那个框只有人能点。所以先查权限，先把话说在前面，别让人对着一个不动的进度条猜。
"""
from __future__ import annotations

import ctypes
import shutil
import subprocess
from pathlib import Path

from . import config, execenv, execproc

# msiexec 的退出码是 Windows Installer 的官方表，常见的这几个占了九成现场
MSI_CODES = {
    0: "装好了",
    3010: "装好了，但要重启才算完（重启前功能可能不全）",
    1641: "装好了，安装器自己发起了重启",
    1602: "用户取消了安装",
    1603: "致命错误：多半是没权限、已经被别的版本占着、或者被杀毒拦了（这一步最常见）",
    1618: "另一个安装正在进行，等它完了再来",
    1619: "安装包打不开（路径错、文件损坏、或者下载没下全）",
    1620: "安装包无效（不是有效的 msi）",
    1625: "系统策略禁止这次安装（找 IT）",
    1638: "这个产品已经装了另一个版本，得先卸或升级",
    5: "拒绝访问：要管理员权限",
}

# 通用进程退出码（.exe 安装器各说各话，这几个是 Windows 自己的）
WIN_CODES = {
    0: "装好了",
    1: "安装器报了一般失败（看日志，各家含义不同）",
    2: "找不到文件",
    3: "找不到路径",
    5: "拒绝访问：要管理员权限",
    9009: "命令不存在（路径写错了，或者这个程序没装）",
}


# 普通后台命令（不是装软件）用这套措辞：同一个码，别说成"安装器"怎么了
PLAIN_CODES = {
    0: "正常结束",
    1: "报错了（具体看日志最后几行）",     # 退出码本来就在前面写着，别同一句说两遍
    2: "找不到文件",
    3: "找不到路径",
    5: "拒绝访问：要管理员权限",
    9009: "命令不存在（路径写错了，或者这个程序没装）",
}


class InstallError(Exception):
    """参数不对、包不在、扩展名不认识——这些在起跑前就该拦住。"""


def is_admin() -> bool:
    """当前进程是不是管理员。查不到就当不是（宁可多说一句要提权）。"""
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:                                    # noqa: BLE001
        return False


def kind_of(path: str) -> str:
    """这个安装包属于哪一类：msi / exe / msix / 不认识。"""
    ext = Path(str(path or "")).suffix.lower()
    if ext == ".msi":
        return "msi"
    if ext == ".exe":
        return "exe"
    if ext in (".msix", ".appx"):
        return "msix"
    return ""


def build(path: str, silent: str = "", msi_log: str = "") -> tuple[str, str]:
    """把安装包变成一条命令行。返回 (命令, 给人看的说明)。

    说明里会写清楚「这条命令会干什么、需不需要点什么」，因为它最终会变成
    一条后台任务，用户看到的只有这段话。
    """
    p = Path(str(path or "").strip().strip('"'))
    if not str(path or "").strip():
        raise InstallError("没给安装包路径")

    # 先认类型再查存在：拿个 .zip 来问，说「包不在这里」会把人带偏，
    # 真正的原因是这东西压根不是安装包，跟它在不在没关系。
    k = kind_of(str(p))
    if not k:
        raise InstallError(f"不认识的安装包类型「{p.suffix}」，只接 .msi / .exe / .msix")
    if p.suffix.lower() in (".msix", ".appx"):
        raise InstallError("msix/appx 要走 Add-AppxPackage，这条路还没接（先别用）")

    if not p.exists():
        raise InstallError(f"安装包不在这里：{p}")
    if p.is_dir():
        raise InstallError(f"这是个文件夹，不是安装包：{p}")

    quoted = f'"{p}"'
    notes = []

    if k == "msi":
        args = (silent or "").strip() or "/qn /norestart"
        log_arg = ""
        if msi_log:
            Path(msi_log).parent.mkdir(parents=True, exist_ok=True)
            log_arg = f' /l*v "{msi_log}"'
        cmd = f'msiexec /i {quoted} {args}{log_arg}'
        notes.append(f"用 msiexec 静默安装（参数 {args}）")
        if "/qn" not in args and "/quiet" not in args:
            notes.append("注意：给的参数里没有 /qn，可能会弹出安装界面")
    else:
        args = (silent or "").strip()
        cmd = f'{quoted} {args}'.strip()
        if args:
            notes.append(f"带参数 {args} 跑")
        else:
            notes.append("没给静默参数——不同安装器各用各的（Inno 是 /VERYSILENT、"
                         "NSIS 是 /S、InstallShield 又不一样），不给的话它会弹出向导窗口等人点")

    if not is_admin():
        notes.append("当前不是管理员：装到 Program Files 会弹 UAC 提权框，"
                     "那一屏得你自己点「是」，不点它就停在那儿")
    return cmd, "；".join(notes)


def explain(code: int, kind: str = "") -> str:
    """退出码翻成人话。不认识的码就老实说不知道，别编。

    不传 kind（普通后台命令）时走中性措辞，免得把 `python xxx.py`
    的退出码说成"安装器报了一般失败"。
    """
    if not kind:
        if code in PLAIN_CODES:
            return PLAIN_CODES[code]
        if code and code > 0:
            return f"退出码 {code}（没有对照表，去看日志）"
        return f"退出码 {code}（负数一般是被强行结束，比如超时被掐）"
    table = MSI_CODES if kind == "msi" else {**MSI_CODES, **WIN_CODES}
    if code in table:
        return table[code]
    if code == 0:
        return "装好了"
    if code and code > 0:
        return f"退出码 {code}（没有对照表，去看日志）"
    return f"退出码 {code}（负数一般是被强行结束，比如超时被掐）"


def check(verify: str) -> tuple[bool, str]:
    """装后验收。verify 可以多行，每行一条，**全部**要满足。

    三种写法：
        file:C:\\Program Files\\App\\app.exe     文件在不在
        cmd:app --version                       命令能不能跑（退出码 0 算过）
        reg:HKLM\\SOFTWARE\\...\\Uninstall\\XXX   注册表键在不在
    """
    lines = [ln.strip() for ln in str(verify or "").splitlines() if ln.strip()]
    if not lines:
        # 没要求验收不是「验过了」，得说清楚，否则上层会把空字符串拼进结果里，
        # 看起来像「验了但什么都没说」。
        return True, "没要求装后验收（只看安装器自己的退出码）"
    got, miss = [], []
    for ln in lines:
        try:
            kind, _, what = ln.partition(":")
            kind, what = kind.strip().lower(), what.strip().strip('"')
            if kind not in ("file", "cmd", "reg"):
                # 没有冒号的行会被 partition 整行当成 kind，得先按前缀拦一道，
                # 否则「瞎写的一行」会被说成「没写要验什么」，看着像写对了只是空了。
                miss.append(f"{ln}（这行没写前缀，要写 file: / cmd: / reg: 开头）")
                continue
            if not what:
                miss.append(f"{ln}（没写要验什么）")
                continue
            if kind == "file":
                ok = Path(what).exists()
                got.append(f"文件{'在' if ok else '不在'}：{what}")
            elif kind == "cmd":
                exe = what.split()[0]
                ok = bool(shutil.which(exe)) if not Path(exe).exists() else True
                if ok:
                    code, out = _run_verify(what)
                    ok = code == 0
                    if out:
                        what = f"{what}（{out}）"
                got.append(f"命令{'能跑' if ok else '跑不起来'}：{what}")
            elif kind == "reg":
                code, out = _run_verify(f'reg query "{what}"')
                ok = code == 0
                if out:
                    what = f"{what}（{out}）"
                got.append(f"注册表{'有' if ok else '没有'}：{what}")
            if not ok:
                miss.append(ln)
        except Exception as e:                           # noqa: BLE001
            miss.append(f"{ln}（验的时候出错：{type(e).__name__}: {e}）")
    if miss:
        tail = f"\n（验过的：{'；'.join(got)}）" if got else ""
        return False, "装后验收没通过：\n- " + "\n- ".join(miss) + tail
    return True, "装后验收通过：" + "；".join(got)


# 校验命令输出截断：只留短回执，对齐后台 TEXT_KEEP / 前台 MAX_OUT 口径
_VERIFY_KEEP = 300


def _run_verify(cmd: str, timeout: int = 60) -> tuple[int, str]:
    """跑一条装后校验命令。返回 (退出码, 截断后的短输出)。

    子进程走环境最小化（不下放密钥）；超时按进程树杀透；校验命令通常轻量，
    不挂内存 Job（对齐方案口径）。
    """
    p = None
    try:
        p = subprocess.Popen(
            cmd, shell=True,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            env=execenv.child_env(),
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        try:
            out_b, _ = p.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            execproc.kill_tree(p.pid)
            try:
                p.wait(timeout=5)
            except Exception:                    # noqa: BLE001
                pass
            return -1, f"超时（{timeout}s）"
        out = (out_b or b"").decode("utf-8", "replace").strip().replace("\r\n", "\n")
        if len(out) > _VERIFY_KEEP:
            out = out[:_VERIFY_KEEP] + "…"
        return p.returncode, out
    except (FileNotFoundError, OSError) as e:
        return -1, f"起不来：{e}"
    finally:
        if p is not None:
            try:
                p.wait(timeout=2)
            except Exception:                    # noqa: BLE001
                pass
