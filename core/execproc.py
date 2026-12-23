"""进程树清理与资源上限：杀掉子进程时连同孙进程一起收；可选内存额度。

Windows 下 `p.kill()` / `subprocess.run` 超时只杀直接子进程，子进程再拉起的
孙进程会成孤儿继续跑。这里用 `taskkill /T` 递归杀整棵树兜底；内存上限用 Job
Object 挂给子进程，吃到额度被系统终止（MemoryError / 退出码非 0）。
"""
import ctypes
import subprocess
from ctypes import wintypes

from . import config

kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

# 按进程内存上限：单个子进程超过 ProcessMemoryLimit 就被终止
_JOB_OBJECT_LIMIT_PROCESS_MEMORY = 0x100
_JOB_EXTENDED_INFO = 9


class _IO_COUNTERS(ctypes.Structure):
    _fields_ = [
        ("ReadOperationCount", ctypes.c_ulonglong),
        ("WriteOperationCount", ctypes.c_ulonglong),
        ("OtherOperationCount", ctypes.c_ulonglong),
        ("ReadTransferCount", ctypes.c_ulonglong),
        ("WriteTransferCount", ctypes.c_ulonglong),
        ("OtherTransferCount", ctypes.c_ulonglong),
    ]


class _BASIC(ctypes.Structure):
    _fields_ = [
        ("PerProcessUserTimeLimit", ctypes.c_longlong),
        ("PerJobUserTimeLimit", ctypes.c_longlong),
        ("LimitFlags", wintypes.DWORD),
        ("MinimumWorkingSetSize", ctypes.c_size_t),
        ("MaximumWorkingSetSize", ctypes.c_size_t),
        ("ActiveProcessLimit", wintypes.DWORD),
        ("Affinity", ctypes.c_size_t),
        ("PriorityClass", wintypes.DWORD),
        ("SchedulingClass", wintypes.DWORD),
    ]


class _EXTENDED(ctypes.Structure):
    _fields_ = [
        ("BasicLimitInformation", _BASIC),
        ("IoInfo", _IO_COUNTERS),
        ("ProcessMemoryLimit", ctypes.c_size_t),
        ("JobMemoryLimit", ctypes.c_size_t),
        ("PeakProcessMemoryUsed", ctypes.c_size_t),
        ("PeakJobMemoryUsed", ctypes.c_size_t),
    ]


def kill_tree(pid: int) -> bool:
    """杀 pid 整棵进程树。返回 taskkill 是否成功；找不到进程不算失败。"""
    if not pid:
        return False
    try:
        r = subprocess.run(
            ["taskkill", "/PID", str(pid), "/T", "/F"],
            capture_output=True,
            timeout=10,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return r.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def memory_limit_mb() -> int:
    """配置的子进程内存上限（MB）；0 或负数 = 不限。读不到配置回落 0。"""
    try:
        cfg = config.load()
        exec_cfg = (cfg.get("tools") or {}).get("exec") or {}
        return int(exec_cfg.get("memory_mb") or 0)
    except (TypeError, ValueError, OSError):
        return 0


def attach_memory_limit(p, memory_mb: int):
    """把子进程挂到内存上限 Job。返回 Job 句柄（成功）或 None（不限 / 失败）。

    失败不抛：壳若已在嵌套 Job、或 API 不可用，退回无限制执行，不挡干活。
    Job 句柄必须由调用方在子进程退出后 `close_job` 关闭，否则泄漏。
    """
    if not memory_mb or memory_mb <= 0:
        return None
    try:
        h = kernel32.CreateJobObjectW(None, None)
        if not h:
            return None
        info = _EXTENDED()
        info.BasicLimitInformation.LimitFlags = _JOB_OBJECT_LIMIT_PROCESS_MEMORY
        info.ProcessMemoryLimit = memory_mb * 1024 * 1024
        ok = kernel32.SetInformationJobObject(
            h, _JOB_EXTENDED_INFO, ctypes.byref(info),
            ctypes.sizeof(_EXTENDED))
        if not ok:
            kernel32.CloseHandle(h)
            return None
        if not kernel32.AssignProcessToJobObject(h, p._handle):
            kernel32.CloseHandle(h)
            return None
        return h
    except Exception:                      # noqa: BLE001
        return None


def close_job(job) -> None:
    """关 Job 句柄；空句柄不处理。"""
    if not job:
        return
    try:
        kernel32.CloseHandle(job)
    except Exception:                      # noqa: BLE001
        pass
