"""后台探测：事件触发 / 非画面盯梢共用的「信号命中判定」。

jobs 里的 watch 原先只会比窗口截图（画面信号）。这里把其余不看画面的信号
收拢成一套统一接口，事件触发（wait）和非画面盯梢都走它：

    evaluate(cond, baseline) -> (hit, detail, new_baseline)

  cond        条件 dict，{"type": ..., "target": ...}
  baseline    上一轮留下的基线（jobs 存在任务的 _state 里），第一轮传 None
  hit         条件是否命中
  detail      说给人/模型看的一句线索（抄到的实况，不一定准）
  new_baseline 下一轮要记住的基线；无状态信号原样返回 None

**为什么进程枚举用 ctypes 而不是 psutil**：整套壳零第三方依赖，进程列表走
Kernel32 的 EnumProcesses 就够了，不为此多装一个包。

信号类型
  window_present / window_gone   窗口标题关键词 出现 / 消失
  proc_present / proc_gone       进程名（可带 .exe） 在 / 不在
  port_open / port_closed       本机（或指定 host）端口 通 / 不通
  file_exists / file_changed     文件 出现 / 最后改动时间变了
  dir_idle                      目录里文件数和总大小连续两次不再涨（下载/拷贝完）
"""
from __future__ import annotations

import ctypes
import socket
from ctypes import wintypes
from pathlib import Path

from . import desktop

# ---------------------------------------------------------------- 进程列表

_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
# EnumProcesses 在 Psapi.dll，不在 Kernel32
_psapi = ctypes.WinDLL("psapi", use_last_error=True)
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000


def _proc_names() -> set[str]:
    """当前所有进程的可执行文件名（小写、去 .exe）。取不到返回空集——
    调用方据此把「列不出进程」和「进程确实不在」分开说，不瞎判。"""
    arr = (wintypes.DWORD * 1024)()
    needed = wintypes.DWORD()
    if not _psapi.EnumProcesses(ctypes.byref(arr), ctypes.sizeof(arr),
                              ctypes.byref(needed)):
        return set()
    count = needed.value // ctypes.sizeof(wintypes.DWORD)
    names: set[str] = set()
    for pid in arr[:count]:
        if not pid:
            continue
        h = _k32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not h:
            continue
        try:
            buf = ctypes.create_unicode_buffer(512)
            size = wintypes.DWORD(len(buf))
            if _k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
                names.add(buf.value.rsplit("\\", 1)[-1].lower())
        finally:
            _k32.CloseHandle(h)
    return names


def _norm_proc(name: str) -> str:
    n = str(name or "").strip().lower()
    if n.endswith(".exe"):
        n = n[:-4]
    return n


# ---------------------------------------------------------------- 各信号

def _window_hit(target: str) -> tuple[bool, str]:
    w = desktop.find_window(target)
    if w:
        return True, f"窗口「{w['title']}」在前台列表里"
    return False, f"没找到标题含「{target}」的窗口"


def _proc_hit(target: str) -> tuple[bool, str]:
    want = _norm_proc(target)
    if not want:
        return False, "没给进程名"
    names = _proc_names()
    if not names:
        raise LookupError("列不出进程列表")
    present = want in {n.rsplit(".", 1)[0] for n in names}
    return present, f"进程 {want}.exe {'在跑' if present else '不在'}"


def _port_hit(host: str, port: int) -> tuple[bool, str]:
    host = str(host or "127.0.0.1").strip() or "127.0.0.1"
    port = int(port or 0)
    if port <= 0:
        return False, "端口没给对"
    try:
        with socket.create_connection((host, port), timeout=1.0):
            return True, f"{host}:{port} 连得上"
    except OSError:
        return False, f"{host}:{port} 连不上"


def _dir_snapshot(path: str) -> tuple[int, int]:
    """目录当前的 (文件数, 总字节)。只数平铺一层不够（下载常带子目录），
    但 rglob 全盘递归在大目录上慢——这里递归两层，覆盖常见下载/解压结构。"""
    p = Path(path).expanduser()
    if not p.is_dir():
        raise LookupError(f"目录不存在：{path}")
    count = 0
    total = 0
    for f in p.rglob("*"):
        try:
            if f.is_file():
                count += 1
                total += f.stat().st_size
        except OSError:
            continue
    return count, total


def evaluate(cond: dict, baseline: dict | None) -> tuple[bool, str, dict | None]:
    """判一次条件。返回 (是否命中, 说明, 下一轮基线)。

    无状态信号（present/gone/open/closed/exists）不记基线，new_baseline 为 None；
    变化类（file_changed/dir_idle）第一轮只记基线、不报命中，避免刚排上就自己响。
    """
    cond = cond or {}
    kind = str(cond.get("type") or "").strip()
    target = str(cond.get("target") or cond.get("path") or "").strip()
    baseline = baseline or {}

    if kind in ("window_present", "window_gone"):
        if not target:
            return False, "窗口关键词没给", None
        hit, detail = _window_hit(target)
        return (hit if kind == "window_present" else not hit), detail, None

    if kind in ("proc_present", "proc_gone"):
        hit, detail = _proc_hit(target)
        return (hit if kind == "proc_present" else not hit), detail, None

    if kind in ("port_open", "port_closed"):
        hit, detail = _port_hit(cond.get("host", "127.0.0.1"), cond.get("port", 0))
        return (hit if kind == "port_open" else not hit), detail, None

    if kind == "file_exists":
        if not target:
            return False, "文件路径没给", None
        p = Path(target).expanduser()
        exists = p.is_file()
        return exists, (f"文件存在：{p}" if exists else f"文件还没出现：{p}"), None

    if kind == "file_changed":
        if not target:
            return False, "文件路径没给", None
        p = Path(target).expanduser()
        if not p.is_file():
            return False, f"文件还没出现：{p}", None
        try:
            cur = {"mtime": p.stat().st_mtime_ns, "size": p.stat().st_size}
        except OSError as e:
            return False, f"读不到文件：{e}", None
        prev = baseline.get("file")
        if not prev:
            return False, "先记一下文件现在的样子，下一轮再看变没变", {"file": cur}
        changed = cur["mtime"] != prev["mtime"] or cur["size"] != prev["size"]
        return changed, (f"文件改动了：{p}" if changed else f"文件还没动：{p}"), {"file": cur}

    if kind == "dir_idle":
        if not target:
            return False, "目录路径没给", None
        count, total = _dir_snapshot(target)
        prev = baseline.get("dir")
        cur = {"count": count, "size": total}
        if not prev:
            return False, "先记一下目录现在有多少东西，下一轮再看涨没涨", {"dir": cur}
        idle = prev["count"] == count and prev["size"] == total
        return idle, (f"目录不再增长（{count} 个文件 / {total} 字节）"
                      if idle else f"目录还在涨（{count} 个文件 / {total} 字节）"), {"dir": cur}

    return False, f"不认识的探测类型「{kind}」", None
