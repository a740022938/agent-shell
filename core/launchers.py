"""本机启动器：把「起一个东西」这件事，交回用户桌面上的那个快捷方式。

第八十四刀把托管引擎的启停从程序里拆了（`core/engine.py` 只连、不起、也不杀），
那「怎么起」就落到这儿：不是在程序里重做一个启停块，而是记住一串**别人写的启动器**
（桌面的 `.lnk`、一个 `.vbs`、一个 `.bat`、一个 `.exe`），用户点一下，我们只负责
**把它交给系统跑**——不 `wait`、不读它的输出、不在退出时 `kill` 它。

谁起的谁负责。它起没起来，看那个端点探活（`probe`），或者看主窗口顶栏那盏灯
（那边每 5 秒自己探一次，跟我们没关系）。

清单落在 config.json 顶层：

    "launchers": [{"label": "Strata 启动器",
                   "path": "C:\\\\AI-Models\\\\strata\\\\launcher\\\\启动.vbs",
                   "probe": "http://127.0.0.1:8080/v1"}]     # probe 可省

`.lnk` 交给资源管理器（它自己记着工作目录，比我们猜准）；`.bat/.cmd` 走 `cmd /c`
（CreateProcess 认不了批处理）；`.exe` 直接起；其余（`.vbs` 之类）也交给系统按关联打开。
"""
from __future__ import annotations

import os
import subprocess
import time

from core import engine

# 单独抽出来是为了测试能换掉它——os.startfile 只有 Windows 有，换掉就不用真弹窗口
_startfile = getattr(os, "startfile", None)

# 起完就不管了：不留控制台窗口、也不跟着父进程一起死
_DETACHED = 0
if os.name == "nt":
    _DETACHED = getattr(subprocess, "DETACHED_PROCESS", 0) | \
        getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)


# ---------- 清单 ----------

def _stem(path: str) -> str:
    """没填名字就拿文件名顶上。"""
    base = os.path.basename(str(path or "").rstrip("\\/"))
    return os.path.splitext(base)[0] or base


def entries(cfg: dict) -> list[dict]:
    """配置里那一串启动器，规整成 [{label, path, probe, provider}]，没路径的丢掉。

    `provider` 是可省的一项：写上了就表示「它起来以后，端点配置里那一份就是它」，
    界面因此能给出「切过去」——**只改设置里那个下拉，点保存才生效**，
    不在这个对话框里偷偷把正在用的端点换掉。
    """
    raw = (cfg or {}).get("launchers")
    if not isinstance(raw, list):
        return []
    out = []
    for it in raw:
        if not isinstance(it, dict):
            continue
        path = str(it.get("path") or "").strip()
        if not path:
            continue
        out.append({
            "label": str(it.get("label") or "").strip() or _stem(path),
            "path": path,
            "probe": str(it.get("probe") or "").strip(),
            "provider": str(it.get("provider") or "").strip(),
        })
    return out


def add(cfg: dict, label: str, path: str, probe: str = "",
        provider: str = "") -> dict:
    """加一个。同一个路径再加一次就是改名字/改探活/改绑定，不重复记。"""
    p = str(path or "").strip()
    item = {"label": str(label or "").strip() or _stem(p),
            "path": p,
            "probe": str(probe or "").strip(),
            "provider": str(provider or "").strip()}
    lst = cfg.setdefault("launchers", [])
    if not isinstance(lst, list):
        lst = cfg["launchers"] = []
    low = p.lower()
    for it in lst:
        if isinstance(it, dict) and str(it.get("path") or "").strip().lower() == low:
            it.update(item)                       # 同一条，覆盖
            return item
    lst.append(dict(item))
    return item


def set_fields(cfg: dict, path: str, **kv) -> bool:
    """改一条的某几个字段（现在只有 probe 在用）。空串等于清掉。"""
    lst = (cfg or {}).get("launchers")
    if not isinstance(lst, list):
        return False
    low = str(path or "").strip().lower()
    for it in lst:
        if isinstance(it, dict) and str(it.get("path") or "").strip().lower() == low:
            for k, v in kv.items():
                s = str(v or "").strip()
                if s:
                    it[k] = s
                else:
                    it.pop(k, None)
            return True
    return False


def remove(cfg: dict, path: str) -> bool:
    """按路径拔掉一个（界面上的行不存下标，路径才是身份）。"""
    lst = (cfg or {}).get("launchers")
    if not isinstance(lst, list):
        return False
    low = str(path or "").strip().lower()
    for i, it in enumerate(lst):
        if isinstance(it, dict) and str(it.get("path") or "").strip().lower() == low:
            del lst[i]
            return True
    return False


# ---------- 起 ----------

def fire(path: str) -> tuple[bool, str]:
    """把这条启动器跑起来。成功只说明「交出去了」，不说明它起没起来。

    这是**唯一**碰进程的地方，而且碰完就撒手：不保存 Popen 句柄，
    于是没有任何人能从这里把它杀掉——这正是第八十四刀要的边界。
    """
    p = str(path or "").strip().strip('"')
    if not p:
        return False, "没填路径"
    if not os.path.exists(p):
        return False, f"找不到：{p}"
    low = p.lower()
    cwd = os.path.dirname(p) or None
    try:
        if low.endswith(".lnk"):
            # 快捷方式自带工作目录和起始参数，交给资源管理器最准
            if _startfile is None:
                return False, "这个系统没有 startfile"
            _startfile(p)
        elif os.name == "nt" and low.endswith((".bat", ".cmd")):
            subprocess.Popen(["cmd", "/c", p], cwd=cwd,
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, creationflags=_DETACHED)
        elif low.endswith(".exe"):
            subprocess.Popen([p], cwd=cwd,
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, creationflags=_DETACHED)
        else:
            # .vbs / .py / 其它：让系统按关联打开，别自己猜解释器
            if _startfile is None:
                return False, "这个系统没有 startfile"
            _startfile(p)
    except OSError as e:                          # noqa: BLE001 起不来就把原因说清楚
        return False, f"起不来：{e}"
    return True, "已交给它自己起（不等它、也不杀它）"


# ---------- 看一眼活没活 ----------

_STATE_TEXT = {"ok": "在线", "loading": "正在加载", "down": "没起", "error": "应答不对"}


def probe(url: str) -> tuple[str, str]:
    """探一下它该监听的端点。没配地址就返回 ("", "")——界面据此画个空心点。

    判定沿用 `engine.health` 那条口径（先 /health 再 /v1/models），
    免得这里和顶栏那盏灯各说一套。
    """
    u = str(url or "").strip()
    if not u:
        return "", ""
    h = engine.health(u, timeout=1.5)
    kind = str(h.get("state") or "")
    text = _STATE_TEXT.get(kind, "看不出来")
    detail = str(h.get("detail") or "")
    return kind, (f"{text}（{detail}）" if detail and kind != "ok" else text)


def wait_ready(url: str, timeout: float = 90.0, step: float = 2.0,
               sleep=None, check=None, stop=None) -> tuple[bool, float, str]:
    """等它真的应答为止（点了「启动」以后用）。

    这是全程序唯一会「等」的地方，而且等的是**端点**，不是进程——那个进程我们连句柄
    都没留，等不了它。所以判定标准只有一个：`/health`（或 `/v1/models`）回 200。
    模型在加载时是 503，那不算好，继续等。

    返回 (起来了没, 等了多久, 最后一句状态)。`sleep` / `check` / `stop` 只为测试和
    「关页时别硬等」存在：`stop()` 为真就立刻收摊，返回「不等了」。
    """
    u = str(url or "").strip()
    if not u:
        return False, 0.0, "没配探活地址"
    pause = sleep or time.sleep
    look = check or probe
    t0 = time.monotonic()
    last = ""
    while True:
        if stop is not None and stop():
            return False, round(time.monotonic() - t0, 1), "不等了"
        kind, text = look(u)
        last = text or last
        if kind == "ok":
            return True, round(time.monotonic() - t0, 1), last
        if time.monotonic() - t0 >= timeout:
            return False, round(time.monotonic() - t0, 1), last or "没起来"
        pause(step)
