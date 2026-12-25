"""本地 SearXNG 的看护：要用了就探一下，没起来就替你拉起来。

为什么放在 core 而不是启动脚本里：界面打开、CLI、以后定时任务都该共用同一套逻辑，
而且「本机搜索」这件事跟界面无关。

约定：
    web.searxng_url  SearXNG 地址，默认 http://127.0.0.1:8888
    web.autostart    没响应时是否自动拉起（False 就只探不用）
    web.home         SearXNG 所在目录，run.py 与 settings.yml 在里面

拉起用的是那套独立 venv（<home>\\.venv），不碰 Agent 自己的依赖。
"""
import json
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

DEFAULT_URL = "http://127.0.0.1:8888"
STATE: dict = {"tried": None, "ok": None, "why": ""}   # 本进程只尝试拉起一次


def _cfg(cfg: dict = None) -> dict:
    if cfg is not None:
        return dict(cfg.get("web") or {})
    try:
        from . import config

        return dict((config.load().get("web") or {}))
    except Exception:                                       # noqa: BLE001
        return {}


def url(cfg: dict = None) -> str:
    return ((_cfg(cfg).get("searxng_url") or DEFAULT_URL)).rstrip("/")


def ping(cfg: dict = None, timeout: float = 2.0) -> bool:
    """只问一句「在不在」，不查东西（查东西费引擎额度、也慢）。"""
    try:
        req = urllib.request.Request(url(cfg) + "/", headers={"User-Agent": "agent-shell"})
        from . import httpopener
        with httpopener.open(url(cfg), req, timeout) as r:
            return r.status == 200
    except Exception:                                       # noqa: BLE001
        return False


def search(query: str, cfg: dict = None, count: int = 6, language: str = "zh-CN",
           time_range: str = None) -> dict:
    """直接查一次，返回 SearXNG 的原始 JSON。给脚本和测试用。"""
    params = {"q": query, "format": "json", "language": language}
    if time_range:
        params["time_range"] = time_range
    req = urllib.request.Request(
        f"{url(cfg)}/search?" + urllib.parse.urlencode(params),
        headers={"User-Agent": "agent-shell/0.1"},
    )
    from . import httpopener
    with httpopener.open(url(cfg), req, 25) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def _python_of(home: Path) -> Path:
    return home / ".venv" / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")


def ensure(cfg: dict = None) -> dict:
    """确保能用。返回 {'ok': bool, 'started': bool, 'why': str}。"""
    c = _cfg(cfg)
    if ping(cfg):
        STATE.update(tried=None, ok=True, why="已经在跑")
        return {"ok": True, "started": False, "why": "已经在跑"}

    if not c.get("autostart", True):
        STATE.update(ok=False, why="没响应，且 web.autostart 关着")
        return {"ok": False, "started": False, "why": STATE["why"]}

    if STATE.get("tried") is not None:                      # 这一轮已经试过了，别反复拉
        return {"ok": False, "started": False, "why": STATE.get("why") or "上次拉起失败"}

    home = Path(c.get("home") or "~/searxng").expanduser()
    run_py = home / "run.py"
    py = _python_of(home)
    if not run_py.is_file():
        STATE.update(tried=time.time(), ok=False,
                     why=f"没找到 {run_py}（web.home 配错了？）")
        return {"ok": False, "started": False, "why": STATE["why"]}
    if not py.is_file():
        STATE.update(tried=time.time(), ok=False,
                     why=f"没找到 SearXNG 的 venv：{py}")
        return {"ok": False, "started": False, "why": STATE["why"]}

    kwargs = {
        "cwd": str(home),
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "stdin": subprocess.DEVNULL,
    }
    if sys.platform == "win32":
        # CREATE_NO_WINDOW：python.exe 是控制台程序，不给这个标志就会弹一个黑框
        # CREATE_NEW_PROCESS_GROUP：关掉主程序时别被一起带走
        kwargs["creationflags"] = 0x08000000 | 0x00000200
    else:
        kwargs["start_new_session"] = True
    try:
        subprocess.Popen([str(py), str(run_py)], **kwargs)
    except Exception as e:                                  # noqa: BLE001
        STATE.update(tried=time.time(), ok=False, why=f"拉起失败：{e}")
        return {"ok": False, "started": False, "why": STATE["why"]}

    # Flask 启动要读配置、注册引擎，给它 12 秒
    for _ in range(24):
        time.sleep(0.5)
        if ping(cfg):
            STATE.update(tried=time.time(), ok=True, why="刚拉起来")
            return {"ok": True, "started": True, "why": "刚拉起来"}

    STATE.update(tried=time.time(), ok=False,
                 why=f"拉起来了但 12 秒内没响应，看看 {home / 'err.log'}")
    return {"ok": False, "started": False, "why": STATE["why"]}


def stop(cfg: dict = None) -> bool:
    """把本机这个实例停掉（只认 cmdline 里带 searxng 的 python 进程）。"""
    try:
        if sys.platform == "win32":
            out = subprocess.run(
                ["wmic", "process", "where", "name='python.exe'", "get", "ProcessId,CommandLine"],
                capture_output=True, text=True, timeout=15,
            ).stdout
            killed = False
            for line in out.splitlines():
                if "searxng" in line.lower() and "run.py" in line:
                    pid = line.strip().split()[-1]
                    if pid.isdigit():
                        subprocess.run(["taskkill", "/PID", pid, "/F"],
                                       capture_output=True, timeout=10)
                        killed = True
            return killed
        return False
    except Exception:                                       # noqa: BLE001
        return False
