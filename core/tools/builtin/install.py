"""装软件工具：把安装包丢到后台装，装完自己验一遍。

和 job_run 的分界：job_run 是「跑一条我拼好的命令」，install_app 是「装一个包」——
后者替你处理 msiexec 的静默参数、退出码翻译、装后验收，这三件事拼命令时最容易漏。
"""
from __future__ import annotations

from pathlib import Path

from ... import install
from ..registry import tool
from .jobs import job_run


@tool(
    "install_app",
    "装一个软件：.msi 或 .exe 安装包。会丢到后台装（不卡对话），装完自己验一遍再告诉你。"
    ".msi 的静默参数自动带（/qn /norestart）；.exe 各家不同，得给 silent（Inno 用 /VERYSILENT、"
    "NSIS 用 /S、InstallShield 又不一样），不给会弹出向导窗口等人点。"
    "**装完一定给 verify**，不然退出码 0 只代表安装器自认为成功。"
    "安装包路径按你给的原样用，不受工作目录限制——安装包常在下载夹或桌面上。",
    {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "安装包路径，.msi 或 .exe"},
            "silent": {"type": "string",
                       "description": "静默参数。.msi 不用给（默认 /qn /norestart）；"
                                      ".exe 要按安装器类型给，如 /S 或 /VERYSILENT"},
            "verify": {"type": "string",
                       "description": "装完核什么，一行一条，全部要满足："
                                      "file:C:\\Program Files\\某软件\\某.exe / "
                                      "cmd:某命令 --version / "
                                      "reg:HKLM\\SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\某软件。"
                                      "**强烈建议给**，不给就只知道「安装器说它成了」"},
            "timeout": {"type": "integer", "description": "最多等多久（秒），默认 1800"},
            "title": {"type": "string", "description": "任务名，默认「装 某安装包」"},
        },
        "required": ["path"],
    },
    group="shell",
    mode="exec",
)
def install_app(path: str, silent: str = "", verify: str = "",
                timeout: int = 1800, title: str = "") -> str:
    dst = Path(str(path or "").strip().strip('"')).expanduser()
    if not dst.is_absolute():
        # 相对路径按工作目录算（和别的文件工具一致），绝对路径原样用
        from ..registry import WORK_DIR
        dst = WORK_DIR / dst
    msi_log = str(dst) + ".install.log" if str(dst).lower().endswith(".msi") else ""
    try:
        cmd, note = install.build(str(dst), silent=silent, msi_log=msi_log)
    except install.InstallError as e:
        return str(e)

    name = title.strip() or f"装 {dst.name}"
    out = job_run(cmd=cmd, title=name, timeout=max(60, int(timeout or 1800)),
                  verify=(verify or "").strip())
    if out.startswith("起不了"):
        return out

    lines = [f"开始装：{dst.name}", f"命令：{cmd}", f"说明：{note}", "", out]
    if msi_log:
        lines.append(f"安装器自己的详细日志在 {msi_log}（装失败了先看这个）")
    if not (verify or "").strip():
        lines.append("提醒：没给 verify，装完我只能转述安装器的退出码，"
                     "没法证明软件真的在。下次建议带上 file: / cmd: / reg: 里的一条。")
    elif "验收没通过" in out:
        # 真机踩过两次，都长这个样：退出码 0、安装器「成功」、目标目录空的。
        # 这不是玄学，是安装器的两种既定行为，得把话说在验收结果旁边。
        lines.append(
            "⚠️ 退出码 0 不等于装上了，先按这两条查：\n"
            "1. **这台机器上可能已经装过同一个版本**——安装器会走「修复/沿用既有安装」，"
            "你给的 TargetDir 被静默忽略，文件落回老地方，而退出码照样是 0。"
            "（真例：Python 3.12.10 装到 D:\\...\\pytest-py，实际落到了 FreeDL\\tools\\python）\n"
            "2. 参数名写错被安装器忽略，于是装回了默认位置。"
            "用 find_files 按 exe 名搜一下，看它到底在哪儿。\n"
            "查到真位置就别硬报成功——把「装到哪儿了」照实说。")
    return "\n".join(lines)
