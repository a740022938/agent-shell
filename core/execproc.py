"""进程树清理：杀掉子进程时连同孙进程一起收。

Windows 下 `p.kill()` / `subprocess.run` 超时只杀直接子进程，子进程再拉起的
孙进程会成孤儿继续跑。这里用 `taskkill /T` 递归杀整棵树兜底；进程已不存在
也算成功（没东西可收），不抛异常。
"""
import subprocess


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
