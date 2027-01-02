"""本机启动器：把「起一个东西」这件事，交回用户桌面上的那个快捷方式。

第八十四刀把托管引擎的启停从程序里拆了（`core/engine.py` 只连、不起、也不杀），
那「怎么起」就落到这儿：不是在程序里重做一个启停块，而是记住一串**别人写的启动器**
（桌面的 `.lnk`、一个 `.vbs`、一个 `.bat`、一个 `.exe`），用户点一下，我们只负责
**把它交给系统跑**——不 `wait`、不读它的输出、不在退出时 `kill` 它。

谁起的谁负责。它起没起来，看那个端点探活（`probe`），或者看主窗口顶栏那盏灯
（那边每 5 秒自己探一次，跟我们没关系）。

清单落在 config.json 顶层：

    "launchers": [{"label": "Strata 启动器",
                   "path": "<启动器路径，如 .vbs/.lnk/.bat/.exe>",
                   "probe": "http://127.0.0.1:8080/v1"}]     # probe 可省

`.lnk` 交给资源管理器（它自己记着工作目录，比我们猜准）；`.bat/.cmd` 走 `cmd /c`
（CreateProcess 认不了批处理）；`.exe` 直接起；其余（`.vbs` 之类）也交给系统按关联打开。

「起」还是那套不给句柄的老规矩（`fire`）。但手机端得能收摊，所以另有一条**记账**
的路（`fire_tracked` / `close`）：起之前和之后各拍一次进程表，差出来的那几个就是它；
这份记账落在 config.json 顶层的 `launcher_pids`：

    "launcher_pids": {"<启动器路径小写>": [{"pid": 1234, "name": "python.exe"}]}

关的时候只关这份账上的，而且**进程名对不上就不动**（pid 会被系统复用，名字是防这个的）。
从桌面手动开的那些不在这本账上——那就老实说「这儿关不了」，不猜着杀。
"""
from __future__ import annotations

import os
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

from core.infra import engine

# 单独抽出来是为了测试能换掉它——os.startfile 只有 Windows 有，换掉就不用真弹窗口
_startfile = getattr(os, "startfile", None)

# 起完就不管了：不留控制台窗口、也不跟着父进程一起死
_DETACHED = 0
if os.name == "nt":
    _DETACHED = getattr(subprocess, "DETACHED_PROCESS", 0) | \
        getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)

# 问系统的几条小命令（tasklist / netstat / taskkill）都是控制台程序。
# 主程序是 pythonw 起的、本来就没有控制台，不给这个标志，Windows 会给每条
# 命令现开一个 993x519 的黑框闪一下——「点关闭时冒黑框」就是这么来的。
# 2027-01-02
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0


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
            # expect：这个端点应答里该出现的模型名片段。两条启动器共用一个端口时
            # （本机 8686 只该跑一个本地模型），靠它分「是我这档」还是「跑的是别的档」。
            "expect": str(it.get("expect") or "").strip(),
            "provider": str(it.get("provider") or "").strip(),
            # cold：这条自己的冷启预留秒数（0/空 = 按老规矩猜）。4B 的小模型三四秒
            # 就上来，写死「约 20 秒」反倒让人以为卡死了（2027-01-02）。
            "cold": it.get("cold") or 0,
        })
    return out


def add(cfg: dict, label: str, path: str, probe: str = "",
        provider: str = "", expect: str = "") -> dict:
    """加一个。同一个路径再加一次就是改名字/改探活/改绑定，不重复记。"""
    p = str(path or "").strip()
    item = {"label": str(label or "").strip() or _stem(p),
            "path": p,
            "probe": str(probe or "").strip(),
            "expect": str(expect or "").strip(),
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

# 能握住句柄的那几类：怎么起、起起来那个进程叫什么
_PS = ("powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File")


def _spawn(path: str):
    """起它。能直接握到进程就返回 Popen，交给系统打开的（.lnk/.vbs）返回 None。

    `.exe` / `.bat` / `.ps1` 这三类我们自己 CreateProcess，pid 当场就知道——
    这比「起之前起之后各拍一次进程表做差」准得多（那种做法会把同一时刻别处
    起的进程也算进来）。`--host` 那类参数在 ps1 里，壳现在也认得了。
    """
    p = str(path or "").strip().strip('"')
    if not p:
        return False, "没填路径", None
    if not os.path.exists(p):
        return False, f"找不到：{p}", None
    low = p.lower()
    cwd = os.path.dirname(p) or None
    common = dict(cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                  stderr=subprocess.DEVNULL, creationflags=_DETACHED)
    try:
        if low.endswith(".lnk"):
            if _startfile is None:
                return False, "这个系统没有 startfile", None
            _startfile(p)                  # 快捷方式自带工作目录，交给资源管理器最准
            return True, "已交给它自己起（不等它、也不杀它）", None
        if os.name == "nt" and low.endswith((".bat", ".cmd")):
            return True, "已交给它自己起（不等它、也不杀它）", subprocess.Popen(["cmd", "/c", p], **common)
        if low.endswith(".exe"):
            return True, "已交给它自己起（不等它、也不杀它）", subprocess.Popen([p], **common)
        if os.name == "nt" and low.endswith(".ps1"):
            return True, "已交给它自己起（不等它、也不杀它）", \
                subprocess.Popen([*_PS, p], **common)
        if _startfile is None:
            return False, "这个系统没有 startfile", None
        _startfile(p)                      # .vbs / 其它：按系统关联打开
    except OSError as e:                          # noqa: BLE001 起不来就把原因说清楚
        return False, f"起不来：{e}", None
    return True, "已交给它自己起（不等它、也不杀它）", None


def fire(path: str) -> tuple[bool, str]:
    """把这条启动器跑起来。成功只说明「交出去了」，不说明它起没起来。

    能握句柄的（exe/bat/ps1）握一下就把句柄丢掉；交给系统打开的（lnk/vbs）本来
    就没有句柄。要记账就走去 `fire_tracked`。
    """
    ok, msg, _proc = _spawn(path)
    return ok, msg


def _proc_name(path: str, proc) -> str:
    """记账用的进程名：自己起的按启动器类型给，别去猜。"""
    low = str(path or "").lower()
    if proc is None:
        return ""
    if low.endswith((".bat", ".cmd")):
        return "cmd.exe"
    if low.endswith(".ps1"):
        return "powershell.exe"
    return os.path.basename(str(path).strip().strip('"'))


# ---------- 起 / 关：记住自己起的那些进程 ----------

PID_KEY = "launcher_pids"      # config 顶层：{"<启动器路径小写>": [pid, ...]}


def _proc_table() -> dict:
    """{pid: 进程名}。拿不到就给空表——「关闭」会自己说明「不好乱杀」。"""
    if os.name != "nt":
        return {}
    try:
        r = subprocess.run(["tasklist", "/FO", "CSV", "/NH"],
                           capture_output=True, timeout=8, creationflags=_NO_WINDOW)
    except (OSError, subprocess.SubprocessError) as e:
        print(f"[launcher] 读不到进程表，这次记不上账：{e}", file=sys.stderr)
        return {}
    text = (r.stdout or b"").decode("mbcs", "ignore")
    table = {}
    for line in text.splitlines():
        cols = [c.strip('"') for c in line.split('","')]
        if len(cols) < 2:
            continue
        pid = cols[1].strip('"')
        if pid.isdigit():
            table[int(pid)] = cols[0].strip('"')
    return table


def launch_key(path: str) -> str:
    """清单里认路径当身份（大小写不敏感）。"""
    return str(path or "").strip().strip('"').lower()


def recorded_pids(cfg: dict, path: str) -> list:
    """只回 pid（给前端/视图判「有没有得关」）。"""
    m = (cfg or {}).get(PID_KEY)
    if not isinstance(m, dict):
        return []
    out = []
    for it in (m.get(launch_key(path)) or []):
        pid = it.get("pid") if isinstance(it, dict) else it
        if isinstance(pid, int):
            out.append(pid)
    return out


def _recorded(cfg: dict, path: str) -> list:
    """规范成 [(pid, 进程名)]；老格式（纯 pid 列表）名给空串＝不校验名字。"""
    m = (cfg or {}).get(PID_KEY)
    if not isinstance(m, dict):
        return []
    out = []
    for it in (m.get(launch_key(path)) or []):
        if isinstance(it, dict) and isinstance(it.get("pid"), int):
            out.append((it["pid"], str(it.get("name") or "")))
        elif isinstance(it, int):
            out.append((it, ""))
    return out


def fire_tracked(cfg: dict, path: str, settle: float = 1.5,
                 table=None) -> tuple[bool, str, list]:
    """同 `fire()`，顺手记下这次起的进程，好让「关闭」有的放矢。

    **能握句柄就握**（exe / bat / ps1）：`Popen` 起来那一刻 pid 就是确定的，
    不等、也不做进程表差分，账上只有它一个。交给系统打开的（`.lnk` / `.vbs`）
    拿不到句柄，才退回老办法——起之前起之后各拍一次进程表，差出来的那几个。
    那种差集会混进「同一时刻别处起的进程」，所以只有真点「关闭」时才用到，
    而且关的时候还要对得上进程名（见 `close`）。
    """
    ok, msg, proc = _spawn(path)
    if not ok:
        return False, msg, []
    note_fire(path)                    # 从现在起这段窗口里，探到 down 也算「正在起」
    if proc is not None and proc.pid:
        new = [int(proc.pid)]
        got = [(new[0], _proc_name(path, proc))]
    else:
        want = settle or 1.5
        before = (table or _proc_table)()
        time.sleep(want)               # 给它把真正干活的子进程拉起来的时间
        after = (table or _proc_table)()
        new = sorted(pid for pid in after if pid not in before)
        if not new:
            time.sleep(1.2)            # 有些启动器是先起个壳、再拉主进程
            after = (table or _proc_table)()
            new = sorted(pid for pid in after if pid not in before)
        got = [(p, after.get(p, "")) for p in new]
    if got:
        m = cfg.get(PID_KEY)
        if not isinstance(m, dict):
            m = {}
            cfg[PID_KEY] = m
        # 连进程名一起记：关的时候对得上名字才杀，防 pid 被系统复用后误杀别人
        m[launch_key(path)] = [{"pid": p, "name": n} for p, n in got]
    return True, msg, new


def spawned_pid(cfg: dict, path: str) -> int:
    """账上那一条的 pid（没有就 0）。给界面显示「它挂在哪个进程上」。"""
    got = recorded_pids(cfg, path)
    return got[0] if got else 0


# ---------- 刚起过的那段窗口：别把「正在起」说成「没起」 ----------
#
# 点了「启动」之后、端口真应答之前，中间是空的：Q4_K_M 要 60 秒，这段时间 8686
# 上什么都没有。照实探活只会得到 `down`——点的人以为没成功，又点一次；第二次
# 的 bat 开头正是 `taskkill /IM llama-server.exe`，把正在加载的那个杀掉重来，
# 越点越起不来。所以起过之后记一个时刻，窗口内把 `down` 升格成 `loading`。
#
# 记在内存里就够了：壳重启后这些进程本来就要重新看一遍，没必要落盘。

FIRED: dict[str, float] = {}          # 启动器路径小写 -> 上次 fire 的 monotonic 时刻
COLD_SLOW = 90.0                      # 认得出是慢档的（Q4_K_M 实测 60.6 秒）
COLD_DEFAULT = 20.0                   # 其它档（IQ2_XS 实测 2~8.5 秒）


def cold_seconds(item: dict) -> float:
    """这一条的冷启动预留：它自己写了就用它的，没写就按它认的模型名猜。"""
    item = item or {}
    try:
        mine = float(item.get("cold") or 0)
    except (TypeError, ValueError):       # silent-ok: 填了乱码就当没填，按老规矩猜
        mine = 0.0
    if mine > 0:
        return mine
    want = str(item.get("expect") or "").upper()
    return COLD_SLOW if "Q4_K_M" in want else COLD_DEFAULT


def note_fire(path: str) -> None:
    FIRED[launch_key(path)] = time.monotonic()


def clear_fire(path: str) -> None:
    """关掉了就别再说「正在起」。"""
    FIRED.pop(launch_key(path), None)


def fired_ago(path: str) -> float | None:
    t = FIRED.get(launch_key(path))
    return None if t is None else (time.monotonic() - t)


def settle(item: dict, state: str, detail: str) -> tuple[str, str]:
    """刚点过「启动」的窗口里，别让人看不出进度。

    `down` 是「连不上」（端口还没起来），`loading` 是「端口在、还在加载模型」——
    两种都是「还没好」，统一说成「正在起，已 N 秒」，比各说一套清楚。
    """
    if state not in ("down", "loading"):
        return state, detail
    ago = fired_ago((item or {}).get("path") or "")
    if ago is None or ago > cold_seconds(item):
        return state, detail
    return "loading", f"正在起，已 {int(ago)} 秒"


def probe_port(url: str) -> int:
    """从探活地址里取端口，只认本机地址（别人的端口不归我们管）。"""
    try:
        u = urllib.parse.urlsplit(str(url or ""))
        port = u.port
        host = (u.hostname or "").lower()
    except ValueError:
        return 0            # silent-ok: 探活地址写坏了就等于没配，调用方会照实说「找不到它是谁」
    if not port or host not in ("127.0.0.1", "localhost", "::1", "0.0.0.0"):
        return 0
    return int(port)


def _port_pid(port: int) -> list:
    """本机正在监听这个端口的进程。拿不到就空表（关闭会照实说）。"""
    if os.name != "nt" or not port:
        return []
    try:
        r = subprocess.run(["netstat", "-ano", "-p", "TCP"],
                           capture_output=True, timeout=8, creationflags=_NO_WINDOW)
    except (OSError, subprocess.SubprocessError) as e:
        print(f"[launcher] netstat 跑不起来，按端口找不了：{e}", file=sys.stderr)
        return []
    text = (r.stdout or b"").decode("mbcs", "ignore")
    pids = []
    for line in text.splitlines():
        parts = line.split()
        if len(parts) < 5 or parts[0].upper() != "TCP" or parts[3].upper() != "LISTENING":
            continue
        try:
            if int(parts[1].rsplit(":", 1)[1]) == int(port) and parts[4].isdigit():
                pids.append(int(parts[4]))
        except (ValueError, IndexError):
            continue        # silent-ok: 单行格式不认识（IPv6 缩写之类）就跳过，别的行照找
    return sorted(set(pids))


def _kill(pid) -> None:
    """taskkill 一条：/T 连子带孙、/F 不给它讨价还价的机会。

    单独抽出来：一是三处调用点都得带 CREATE_NO_WINDOW（否则闪黑框），
    二是不带的话测试没法只验这一句。2027-01-02
    """
    subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"],
                   capture_output=True, timeout=10, creationflags=_NO_WINDOW)


def _wait_gone(look, pids, budget: float = 1.5, step: float = 0.3) -> list:
    """等这几个 pid 真退干净，返回还活着的。

    `taskkill /F` 是同步的，但 Windows 上进程对象会晚一点才从进程表里消失。杀完立刻
    复查，常把「正在退」读成「关不掉」，凭空报一句「可能要管理员权限」——明明已经关了。
    """
    t0 = time.time()
    while True:
        now = look()
        left = [p for p in pids if p in now]
        if not left or time.time() - t0 >= budget:
            return left
        time.sleep(step)


def close(cfg: dict, path: str, probe: str = "", table=None) -> tuple[bool, str]:
    """关掉「上次由这里起的那几个进程」，连带它们的子进程（`taskkill /T`）。

    只关自己记过的：从桌面手动开的、别的程序开的，一律不碰——宁可说
    「这儿关不了」，也不乱杀一个不知道是谁的进程。

    例外只有两条，而且都有据可查：这条配了本机探活地址、账上却没有记录时，或账上
    记的进程**都死了**时（记账抓的是启动器那层，不是真正干活的引擎），都按那个
    **端口**去找监听者。端口是谁占着，netstat 说得清，不会杀错人；端口空着就说明
    它本来没在跑，照实说，别让人以为「关失败了」。
    """
    look = table or _proc_table
    key = launch_key(path)
    m = (cfg or {}).get(PID_KEY)
    if not isinstance(m, dict):
        m = {}
    recs = _recorded(cfg, path)
    if not recs:
        port = probe_port(probe)
        pids = _port_pid(port) if port else []
        if pids:
            names = sorted({look().get(p, "") for p in pids} - {""})
            for pid in pids:
                try:
                    _kill(pid)
                except (OSError, subprocess.SubprocessError) as e:
                    print(f"[launcher] 按端口关 {pid} 没成：{e}", file=sys.stderr)
            left = _wait_gone(look, pids)
            if left:
                return False, f"端口 {port} 上还有 {len(left)} 个没关掉（可能要管理员权限）"
            clear_fire(path)              # 关掉了，别再对别的客户端说「正在起」
            return True, f"这条没记进程，按端口 {port} 关掉了：{'、'.join(names) or '已退出'}"
        if port:
            return False, f"没记到它起的进程，{port} 端口上也没人在听——它本来就没在跑"
        return False, "没记到它起的进程，这条也没配探活地址，找不到它是谁"
    now = look()
    alive = []
    for pid, name in recs:
        if pid not in now:
            continue                      # 自己退了的，不算活得
        if name and now[pid] != name:
            continue                      # pid 被复用了，别动这个陌生人
        alive.append(pid)
    if not alive:
        # 账上的进程都死了。但引擎往往不是记账抓到的那个进程——记账抓的是启动器
        # 那层（bat 的 cmd / ping / tasklist），真正干活的 llama-server 在端口上；
        # 那些壳进程退了、账就「全是死的」，可模型还在跑。所以配了探活端口就再按
        # 端口找一遍，有就关掉，别张口说「已经不在跑了」。
        port = probe_port(probe)
        pids = _port_pid(port) if port else []
        if pids:
            names = sorted({look().get(p, "") for p in pids} - {""})
            for pid in pids:
                try:
                    _kill(pid)
                except (OSError, subprocess.SubprocessError) as e:
                    print(f"[launcher] 按端口关 {pid} 没成：{e}", file=sys.stderr)
            left = _wait_gone(look, pids)
            if left:
                return False, f"端口 {port} 上还有 {len(left)} 个没关掉（可能要管理员权限）"
            m.pop(key, None)
            clear_fire(path)
            return True, f"账上的进程都不在了，按端口 {port} 关掉了：{'、'.join(names) or '已退出'}"
        m.pop(key, None)
        clear_fire(path)
        return True, "它已经不在跑了（记录清掉了）"
    errs = []
    for pid in alive:
        try:
            _kill(pid)
        except (OSError, subprocess.SubprocessError) as e:
            errs.append(str(e))
    left = _wait_gone(look, alive)
    if left:
        after = look()
        m[key] = [{"pid": p, "name": after.get(p, "")} for p in left]
        why = f"：{errs[0]}" if errs else "（可能要管理员权限）"
        return False, f"有 {len(left)} 个没关掉{why}"
    m.pop(key, None)
    clear_fire(path)
    return True, "已关掉"


# ---------- 看一眼活没活 ----------

_STATE_TEXT = {"ok": "在线", "loading": "正在加载", "down": "没起",
               "error": "应答不对", "other": "跑的是别的档"}


def _models_blob(base_url: str) -> str:
    """把 `/v1/models` 的原文抓下来，用来认「这个端口上跑的到底是不是我这条」。

    认不出来（后端没这接口、连不上）就给空串——空串一律当成「没法区分」，
    不拿它当证据说人家跑错了。
    """
    base = str(base_url or "").rstrip("/")
    origin = base[:-3] if base.endswith("/v1") else base
    for url in (f"{base}/models", f"{origin}/v1/models"):
        try:
            with urllib.request.urlopen(url, timeout=2.5) as r:
                return r.read(8192).decode("utf-8", "replace")
        except (urllib.error.URLError, OSError, ValueError) as e:
            print(f"[launcher] 读 {url} 没成：{e}", file=sys.stderr)
            continue        # silent-ok: 两个地址都失败才是真读不到，那由调用方按空串处理
    return ""


def probe(url: str, expect: str = "") -> tuple[str, str]:
    """探一下它该监听的端点。没配地址就返回 ("", "")——界面据此画个空心点。

    判定沿用 `engine.health` 那条口径（先 /health 再 /v1/models），
    免得这里和顶栏那盏灯各说一套。

    `expect` 是「这个端口上应当出现的模型名片段」：两条启动器共用同一个端口
    （同一台电脑的 8686 上只该跑一个本地模型）时，光看端点通不通分不清是哪一档在跑。
    配了 expect 又对不上，就给 "other"——界面说「跑的是别的档」，不是「在线」。
    """
    u = str(url or "").strip()
    if not u:
        return "", ""
    h = engine.health(u, timeout=1.5)
    kind = str(h.get("state") or "")
    text = _STATE_TEXT.get(kind, "看不出来")
    want = str(expect or "").strip()
    if kind == "ok" and want:
        blob = _models_blob(u).lower()
        if blob and want.lower() not in blob:
            return "other", f"跑的是别的档（{u.split('/v1')[0]} 上没看到 {want}）"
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
