"""本机硬件与系统状态汇总（只读）。

**为什么要有这个工具**：模型问「电脑什么配置 / 显存多大 / 磁盘还剩多少」时，
以前只能自己拼 WMI / CIM 命令。真机踩过一个坑：WMI 的 `AdapterRAM` 字段是
32 位无符号整数，上限就是 4GB（2³²−1），显存一旦超过 4GB 就被截断，
12GB 的卡会被报成「4GB」。这个工具把采集逻辑固定下来，显存按三级兜底，
模型不用再自己挑字段。

显存三级兜底（越靠前越准）：
  1. `nvidia-smi`：NVIDIA 卡的真实显存（MB），含当前占用；
  2. 注册表 `HardwareInformation.qwMemorySize`：64 位值，AMD / 核显也有；
  3. WMI `AdapterRAM`：最后手段，超 4GB 会截断，输出时明确标注。

全部只读：不写注册表、不改系统，任何一段采不到都降级标注，不拖垮整份报告。
"""
import json
import os
import subprocess
import sys
import time
from datetime import datetime

from .. import registry
from ..registry import tool

# 显卡类在注册表里的固定路径（Display 适配器类 GUID）
_GPU_CLASS = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"
_PS_TIMEOUT = 20

# 一条 PowerShell 把系统 / CPU / 内存 / 主板 / 磁盘 / 网卡 / 显卡名一次取全，
# 输出 JSON，避免模型来回敲命令。
_PS_SCRIPT = r"""
$ErrorActionPreference = 'SilentlyContinue'
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$os  = Get-CimInstance Win32_OperatingSystem
$cs  = Get-CimInstance Win32_ComputerSystem
$cpu = Get-CimInstance Win32_Processor | Select-Object -First 1
$bb  = Get-CimInstance Win32_BaseBoard
$up  = (Get-Date) - $os.LastBootUpTime
$disks = Get-CimInstance Win32_LogicalDisk -Filter "DriveType=3" |
    Select-Object DeviceID, FileSystem,
        @{n='Size';  e={$_.Size}},
        @{n='Free';  e={$_.FreeSpace}}
$nets = Get-CimInstance Win32_NetworkAdapterConfiguration |
    Where-Object { $_.IPEnabled } |
    Select-Object Description, IPAddress, DefaultIPGateway, MACAddress
$gpus = Get-CimInstance Win32_VideoController |
    Select-Object Name, AdapterRAM, DriverVersion, VideoProcessor
[pscustomobject]@{
    os_caption   = $os.Caption
    os_version   = $os.Version
    os_build     = $os.BuildNumber
    install_date = $os.InstallDate
    last_boot    = $os.LastBootUpTime
    uptime_days  = [int]$up.TotalDays
    uptime_hours = [int]$up.TotalHours
    hostname     = $cs.Name
    sys_maker    = $cs.Manufacturer
    sys_model    = $cs.Model
    cpu_name     = $cpu.Name
    cpu_cores    = $cpu.NumberOfCores
    cpu_threads  = $cpu.NumberOfLogicalProcessors
    cpu_mhz      = $cpu.MaxClockSpeed
    mem_total    = $cs.TotalPhysicalMemory
    mem_free_kb  = $os.FreePhysicalMemory
    board_mfr    = $bb.Manufacturer
    board_product= $bb.Product
    disks        = $disks
    nets         = $nets
    gpus         = $gpus
} | ConvertTo-Json -Depth 5
"""


# ---------------------------------------------------------------- 小工具

def _gb(n) -> str:
    """字节转人话（1024 进制，跟资源管理器一致）。采不到返回问号。"""
    try:
        n = float(n)
    except (TypeError, ValueError):
        return "?"
    if n <= 0:
        return "0"
    v = n / 1024 ** 3
    return f"{v:.1f} GB"


def _run_ps(script: str, timeout: int = _PS_TIMEOUT) -> str:
    """跑一段 PowerShell，回 stdout 文本。解释器挑选复用 shell 工具那一套。"""
    from . import shell as shell_mod
    exe = shell_mod._shell_exe()
    p = subprocess.run(
        [exe, "-NoProfile", "-NonInteractive", "-Command", script],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=timeout, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    return (p.stdout or "").strip()


def _ps_collect() -> dict:
    """一次取全系统信息；失败返回空 dict，上层按「读不到」处理。"""
    try:
        out = _run_ps(_PS_SCRIPT)
        return json.loads(out) if out else {}
    except (subprocess.TimeoutExpired, OSError, json.JSONDecodeError, ValueError):
        return {}


def _nvidia_gpus() -> list:
    """nvidia-smi 取 NVIDIA 卡：名字、总显存 MB、已用 MB。没有 N 卡就空表。"""
    bins = ["nvidia-smi",
            r"C:\Windows\System32\nvidia-smi.exe"]
    for exe in bins:
        try:
            p = subprocess.run(
                [exe, "--query-gpu=name,memory.total,memory.used",
                 "--format=csv,noheader,nounits"],
                capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=10, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except (FileNotFoundError, OSError, subprocess.TimeoutExpired):
            continue
        if p.returncode != 0 or not (p.stdout or "").strip():
            continue
        out = []
        for line in p.stdout.strip().splitlines():
            parts = [x.strip() for x in line.split(",")]
            if len(parts) >= 2 and parts[0]:
                try:
                    out.append({"name": parts[0],
                                "total_mb": float(parts[1]),
                                "used_mb": float(parts[2]) if len(parts) > 2 else None})
                except ValueError:
                    continue
        if out:
            return out
    return []


def _registry_gpus() -> list:
    """注册表 64 位显存：AMD / 核显兜底。winreg 不在 Windows 上就空表。"""
    if not hasattr(__import__("winreg"), "OpenKey"):
        return []
    import winreg
    out = []
    try:
        root = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, _GPU_CLASS)
    except OSError:
        return []
    try:
        i = 0
        while True:
            try:
                sub = winreg.EnumKey(root, i)
            except OSError:
                break
            i += 1
            if not sub[:1].isdigit():
                continue                      # 跳过 Properties 这类非编号子键
            try:
                k = winreg.OpenKey(root, sub)
                name = winreg.QueryValueEx(k, "DriverDesc")[0]
                vram = None
                try:
                    vram = winreg.QueryValueEx(k, "HardwareInformation.qwMemorySize")[0]
                except OSError:
                    vram = None
                if name:
                    out.append({"name": str(name), "vram_bytes": vram})
                winreg.CloseKey(k)
            except OSError:
                continue
    finally:
        winreg.CloseKey(root)
    return out


def _match(named: str, pool: list) -> dict | None:
    """按名字在候选表里找一张卡（小写包含匹配，对不上返回 None）。"""
    if not named:
        return None
    low = named.lower()
    for item in pool:
        if low in item["name"].lower() or item["name"].lower() in low:
            return item
    return None


def _gpu_lines(caps: dict) -> list:
    """拼显卡清单。显存三级兜底，来源写清楚，截断风险标出来。"""
    wmi_gpus = caps.get("gpus") or []
    if isinstance(wmi_gpus, dict):
        wmi_gpus = [wmi_gpus]
    nv = _nvidia_gpus()
    reg = _registry_gpus()
    lines = []

    if not wmi_gpus:
        # 连 WMI 都没列出来，还可以用 nvidia-smi 的结果兜底列一张
        for g in nv:
            lines.append(f"  {g['name']} · {_gb(g['total_mb'] * 1024 ** 2)}"
                         f"（nvidia-smi）")
        return lines or ["  读不到显卡信息"]

    for w in wmi_gpus:
        name = (w.get("Name") or "未知显卡").strip()
        ram = w.get("AdapterRAM")
        bits = [f"  {name}"]

        hit = _match(name, nv)
        if hit:
            total = hit["total_mb"]
            used = hit["used_mb"]
            tail = f"{total / 1024:.1f} GB（nvidia-smi"
            if used is not None:
                tail += f"，当前占用 {used / 1024:.1f} GB"
            bits.append(tail + "）")
            lines.append(" · ".join(bits))
            continue

        r = _match(name, reg)
        if r and r.get("vram_bytes"):
            bits.append(f"{_gb(r['vram_bytes'])}（注册表 qwMemorySize）")
            lines.append(" · ".join(bits))
            continue

        if ram:
            # AdapterRAM 是 32 位字段：>4GB 会截断，必须标注，别让模型当成真实容量
            note = "BIOS 上报，显存超 4GB 时可能被截断"
            bits.append(f"{_gb(ram)}（{note}）")
        else:
            bits.append("显存读不到")
        lines.append(" · ".join(bits))

    # WMI 没列、但 nvidia-smi 额外见到的卡（少见，追加在后面）
    listed = {(w.get("Name") or "").lower() for w in wmi_gpus}
    for g in nv:
        if g["name"].lower() not in listed:
            lines.append(f"  {g['name']} · {g['total_mb'] / 1024:.1f} GB（nvidia-smi）")
    return lines


def _fmt_net(nets, detail: bool) -> list:
    if isinstance(nets, dict):
        nets = [nets]
    if not nets:
        return ["  读不到网络适配器"]
    lines = []
    for n in nets:
        desc = n.get("Description") or "适配器"
        ips = n.get("IPAddress") or []
        if isinstance(ips, str):
            ips = [ips]
        ip = next((x for x in ips if ":" not in x), (ips[0] if ips else "—"))
        gw = n.get("DefaultIPGateway")
        if isinstance(gw, list):
            gw = gw[0] if gw else "—"
        gw = gw or "—"
        if detail:
            mac = n.get("MACAddress") or "—"
            lines.append(f"  {desc} · IP {ip} · 网关 {gw} · MAC {mac}")
        else:
            lines.append(f"  {desc} · IP {ip} · 网关 {gw}")
    return lines


@tool(
    "system_report",
    "汇总本机硬件与系统状态：系统版本、CPU、内存、主板、显卡（含显存，已避开"
    "4GB 截断的旧字段）、磁盘、网络、开机时长。用户问「电脑什么配置 / 硬件怎么样 / "
    "显存多大 / 磁盘还剩多少」时直接调它；不要自己拼 WMI 命令——AdapterRAM 字段在"
    "显存超 4GB 时会截断成 4GB。",
    {
        "type": "object",
        "properties": {
            "detail": {"type": "boolean",
                       "description": "true = 展开每张网卡的 IP / 网关 / MAC；默认 false 只给概要"},
        },
    },
    group="system",
    par=True,
)
def system_report(detail: bool = False) -> str:
    if not sys.platform.startswith("win"):
        return f"当前平台 {sys.platform}，这个硬件报告工具只在 Windows 上可用。"

    caps = _ps_collect()
    if not caps:
        return "系统信息读不到：PowerShell / CIM 调用失败。可以用 run_shell 再试一次，或检查系统权限。"

    out = []

    # ---- 系统 / 主板
    os_line = caps.get("os_caption") or "Windows（版本读不到）"
    if caps.get("os_build"):
        os_line += f" Build {caps['os_build']}"
    board = " · ".join(x for x in (caps.get("board_mfr"), caps.get("board_product")) if x)
    head = [f"【系统】{os_line}"]
    if caps.get("hostname"):
        head[0] += f"（主机名 {caps['hostname']}）"
    if board:
        head[0] += f" · 主板 {board}"
    out.append(head[0])

    # ---- CPU
    cpu_bits = []
    if caps.get("cpu_name"):
        cpu_bits.append(str(caps["cpu_name"]))
    if caps.get("cpu_cores"):
        thread = caps.get("cpu_threads")
        cpu_bits.append(f"{caps['cpu_cores']}核" + (f"/{thread}线程" if thread else ""))
    if caps.get("cpu_mhz"):
        cpu_bits.append(f"约 {int(caps['cpu_mhz']) / 1000:.1f}GHz")
    out.append("【CPU】" + (" · ".join(cpu_bits) if cpu_bits else "读不到"))

    # ---- 内存
    mem_total = caps.get("mem_total")
    mem_free = (caps.get("mem_free_kb") or 0) * 1024
    if mem_total:
        used = mem_total - mem_free
        pct = round(used / mem_total * 100) if mem_total else 0
        out.append(f"【内存】{_gb(mem_total)} 总量 · 可用 {_gb(mem_free)}"
                   f"（占用约 {pct}%）")
    else:
        out.append("【内存】读不到")

    # ---- 显卡
    out.append("【显卡】")
    out.extend(_gpu_lines(caps))

    # ---- 磁盘
    disks = caps.get("disks") or []
    if isinstance(disks, dict):
        disks = [disks]
    out.append("【磁盘】")
    if disks:
        for d in disks:
            dev = d.get("DeviceID") or "?"
            fs = d.get("FileSystem") or "?"
            out.append(f"  {dev}  {_gb(d.get('Size'))} · 剩 {_gb(d.get('Free'))}（{fs}）")
    else:
        out.append("  读不到磁盘")

    # ---- 网络
    out.append("【网络】")
    out.extend(_fmt_net(caps.get("nets") or [], bool(detail)))

    # ---- 开机时长
    if caps.get("uptime_hours") is not None:
        hrs = int(caps["uptime_hours"])
        days, hrs = hrs // 24, hrs % 24
        up = f"{days} 天 {hrs} 小时" if days else f"{hrs} 小时"
        boot = caps.get("last_boot")
        when = ""
        if isinstance(boot, str) and len(boot) >= 14:
            try:
                when = datetime.strptime(boot[:14], "%Y%m%d%H%M%S").strftime("%Y-%m-%d %H:%M")
            except ValueError:
                when = ""
        out.append(f"【开机】已运行 {up}" + (f"（上次启动 {when}）" if when else ""))

    return "\n".join(out)
