"""本地 llama.cpp 服务：起、停、换档、等真就绪。

手工换一次底座是四步：关服务 → 改启动命令 → 重开 → 回界面点「一键接管」。
四步之外还有两个记不住就要踩的点：

  - **两个档位不能同时开**。35B 工作集约 30GB、8B 约 5GB，这台机器 31.9GB，
    一起开必把系统逼到「页文件太小」。所以换档永远是「先停后起」，不是并行。
  - **端口通了不等于加载完了**。llama.cpp 在加载模型期间就已经 bind 端口，
    这时候发请求吃的是 503。只有 `/health` 返 200 **且** `/props` 报的 model_path
    正是我们要的那个 gguf，才算真就绪。

三条底线：

  1. 就绪按上面两条判，不拿「进程还活着」当成功——那是最典型的假账。
  2. 起不来要把 err 日志尾巴带回来，别只回一句「失败」让人干瞪眼。
  3. 只停 llama-server.exe，一个别的进程都不碰。
"""
from __future__ import annotations

import json
import re
import socket
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOGS = ROOT / "data" / "logs"

EXE_NAME = "llama-server.exe"
DEFAULT_EXE = r"C:\llama.cpp\b13171\llama-server.exe"
DEFAULT_PORT = 8686

POLL = 1.5              # 就绪轮询间隔（秒）
WAIT_DEFAULT = 240      # 等多久算失败：8B 二十来秒，35B 三到五分钟
PORT_WAIT = 60          # 停服务后等进程消失的上限（35B 收页慢，25 秒不够，真机撞过）
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


# ---------- 档位 ----------

def _local(cfg: dict) -> dict:
    return (cfg.get("providers") or {}).get("local") or {}


def profiles(cfg: dict) -> dict:
    return dict(_local(cfg).get("profiles") or {})


def profile(cfg: dict, name: str = "") -> tuple[str, dict]:
    """按档位名取配置；不给名字就按「当前 model 路径」反查。

    反查这一步是为了兼容老配置：用户可能只在 `model` 里写了一个 gguf 路径，
    从没听过「档位」。这时按路径匹配不到也无所谓——返回 ((""), {}) 让上层去决定。
    """
    all_prof = profiles(cfg)
    if name:
        return name, dict(all_prof.get(name) or {})
    cur = str(_local(cfg).get("model") or "")
    for k, v in all_prof.items():
        if str((v or {}).get("model") or "") == cur:
            return k, dict(v or {})
    return "", {}


def exe_path(cfg: dict) -> str:
    return str(_local(cfg).get("server_exe") or DEFAULT_EXE)


def _port(name_prof: dict, cfg: dict) -> int:
    p = name_prof.get("port")
    if p:
        return int(p)
    m = re.search(r":(\d{2,5})", str(_local(cfg).get("base_url") or ""))
    return int(m.group(1)) if m else DEFAULT_PORT


def build_args(cfg: dict, name: str = "") -> list[str]:
    """拼 llama-server 的启动参数。参数名以 b13171 的 --help 为准，别凭记忆写。"""
    _, p = profile(cfg, name)
    if not p:
        return []
    port = _port(p, cfg)
    threads = int(p.get("threads") or _local(cfg).get("threads") or 6)
    args = ["-m", str(p["model"])]
    if p.get("mmproj"):
        args += ["--mmproj", str(p["mmproj"])]
    args += ["-ngl", str(p.get("ngl", 999)), "-np", "1", "-t", str(threads),
             "-c", str(p.get("ctx", 32768)), "-fa", "on", "--jinja"]
    # 思考预算：-1 不限，0 = 说到一半就收（服务端硬关，比 system 里挂 /no_think 更底层）
    rb = p.get("reasoning_budget")
    if rb is not None:
        args += ["--reasoning-budget", str(int(rb))]
    args += [str(x) for x in (p.get("extra") or [])]
    args += ["--host", "0.0.0.0", "--port", str(port)]
    return args


def log_paths(name: str) -> tuple[Path, Path]:
    LOGS.mkdir(parents=True, exist_ok=True)
    slug = re.sub(r"[^0-9A-Za-z\u4e00-\u9fa5._-]+", "-", name or "srv").strip("-") or "srv"
    return LOGS / f"srv-{slug}.log", LOGS / f"srv-{slug}.err.log"


# ---------- 进程与端口 ----------

def pids() -> list[int]:
    """现在有几个 llama-server.exe 在跑。只认这个名字，别的进程不碰。"""
    try:
        r = subprocess.run(["tasklist", "/FI", f"IMAGENAME eq {EXE_NAME}",
                            "/FO", "CSV", "/NH"],
                           capture_output=True, timeout=20, creationflags=NO_WINDOW)
        txt = r.stdout.decode("mbcs", "ignore")
    except Exception:                                       # noqa: BLE001
        return []
    out = []
    for line in txt.splitlines():
        parts = [x.strip('" ') for x in line.split(",")]
        if len(parts) > 1 and parts[0].lower() == EXE_NAME.lower():
            try:
                out.append(int(parts[1]))
            except ValueError:
                pass
    return out


def port_open(port: int, host: str = "127.0.0.1", timeout: float = 0.6) -> bool:
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            return True
    except OSError:
        return False


def kill(pid: int) -> bool:
    """taskkill /T 连子孙一起收，别留半死的孙进程握着端口。"""
    try:
        r = subprocess.run(["taskkill", "/PID", str(int(pid)), "/F", "/T"],
                           capture_output=True, timeout=20, creationflags=NO_WINDOW)
        return r.returncode == 0
    except Exception:                                       # noqa: BLE001
        return False


# ---------- 就绪判定 ----------

def _get_json(url: str, timeout: float = 2.0) -> tuple[int, dict]:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            return int(getattr(r, "status", 200) or 200), json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        try:
            return int(e.code), json.loads(e.read() or b"{}")
        except Exception:                                   # noqa: BLE001
            return int(e.code), {}
    except Exception:                                       # noqa: BLE001
        return 0, {}


def props(port: int, timeout: float = 3.0) -> dict:
    """服务端自述。**不缓存**——换档之后必须重问，缓存会骗人。"""
    for path in ("/props", "/v1/props"):
        code, d = _get_json(f"http://127.0.0.1:{port}{path}", timeout)
        if code == 200 and d:
            return d
    return {}


def health(port: int, timeout: float = 2.0) -> int:
    code, _ = _get_json(f"http://127.0.0.1:{port}/health", timeout)
    return code


def _model_of(d: dict) -> str:
    return str(d.get("model_path") or d.get("model_alias") or "")


def status(cfg: dict, deep: bool = True) -> dict:
    """服务现在什么状态。deep=False 就只看进程和端口，不发 HTTP。"""
    name, p = profile(cfg)
    port = _port(p, cfg)
    out = {"up": False, "port": port, "pid": 0, "procs": pids(),
           "profile": name, "model": "", "ctx": 0, "vision": False,
           "exe_ok": Path(exe_path(cfg)).exists(), "error": ""}
    if out["procs"]:
        out["pid"] = out["procs"][0]
    if not port_open(port):
        if out["procs"]:
            out["error"] = "进程在，端口还没起来（可能正在加载或已经在退出）"
        return out
    if not deep:
        out["up"] = True
        return out
    d = props(port)
    if not d:
        out["error"] = "端口通了但 /props 问不到，还在加载？"
        return out
    out["model"] = _model_of(d)
    out["ctx"] = int((d.get("default_generation_settings") or {}).get("n_ctx")
                     or d.get("n_ctx") or 0)
    out["vision"] = bool((d.get("modalities") or {}).get("vision"))
    out["up"] = health(port) == 200
    return out


# ---------- 起 / 停 / 换档 ----------

def _base_port(cfg: dict) -> int:
    m = re.search(r":(\d{2,5})", str(_local(cfg).get("base_url") or ""))
    return int(m.group(1)) if m else DEFAULT_PORT


def stop(cfg: dict, wait: int = 0) -> dict:
    """杀掉所有 llama-server.exe，**等它们真从进程表消失**才算停完。

    为什么不能 kill 完就返回：35B 工作集 30GB，taskkill 之后内核要花几十秒
    才收完这些页；这期间 tasklist 里还看得见，端口其实已经关了。要是按
    「taskkill 返回 0」就当作停完，下一步起新进程时会判定「旧服务没停干净」
    直接放弃——真机上就是这么撞的（切 35B 成功，切回 8B 却失败）。

    所以这里以「进程表里没了」为准，给 60 秒；到点还在就补一刀再等。
    """
    who = pids()
    if not who:
        return {"ok": True, "killed": [], "left": [], "secs": 0.0,
                "detail": "本来就没在跑"}
    t0 = time.time()
    limit = wait or PORT_WAIT
    killed = [x for x in who if kill(x)]
    left = pids()
    while left and time.time() - t0 < limit:
        time.sleep(0.5)
        left = pids()
    if left:                                    # 到点还有：补一刀，再等一会儿
        for x in left:
            kill(x)
        time.sleep(1.5)
        left = pids()
    port = _base_port(cfg)
    port_busy = port_open(port)
    ok = not left and not port_busy
    parts = [f"已停：{', '.join(map(str, killed))}" if killed else "没杀成"]
    if port_busy:
        parts.append(f"端口 {port} 还被占着")
    if left:
        parts.append(f"还有进程没走：{left}")
    return {"ok": ok, "killed": killed, "left": left, "port_busy": port_busy,
            "secs": round(time.time() - t0, 1), "detail": "；".join(parts)}


def _tail(path: Path, n: int = 8) -> str:
    try:
        lines = [x for x in path.read_text("utf-8", errors="replace").splitlines() if x.strip()]
        return "\n".join(lines[-n:])
    except Exception:                                       # noqa: BLE001
        return ""


def start(cfg: dict, name: str = "", wait: int = 0,
          on_progress=None) -> dict:
    """停掉现有的，起指定档位，等它真就绪。返回 dict（不抛）。"""
    name, p = profile(cfg, name)
    if not p:
        return {"ok": False, "detail": "没有这个档位。现有：" + "、".join(profiles(cfg)) or "（空）"}
    exe = exe_path(cfg)
    if not Path(exe).exists():
        return {"ok": False, "detail": f"找不到 llama-server：{exe}"}
    if not Path(str(p.get("model") or "")).exists():
        return {"ok": False, "detail": f"档位「{name}」的模型文件不在了：{p.get('model')}"}
    mp = p.get("mmproj")
    if mp and not Path(str(mp)).exists():
        return {"ok": False, "detail": f"档位「{name}」的 mmproj 不在了：{mp}"}

    port = _port(p, cfg)
    steps = []
    if pids():
        st = stop(cfg)
        steps.append(st.get("detail", ""))
        if not st["ok"]:
            return {"ok": False, "detail": "旧服务没停干净：" + st.get("detail", ""),
                    "steps": steps}
    if port_open(port):
        return {"ok": False, "detail": f"端口 {port} 被别的程序占着，先腾出来", "steps": steps}

    out_log, err_log = log_paths(name)
    out_log.write_text("", "utf-8")
    err_log.write_text("", "utf-8")
    args = build_args(cfg, name)
    if on_progress:
        on_progress(f"正在启动 {name}…")
    try:
        with open(out_log, "wb") as fo, open(err_log, "wb") as fe:
            proc = subprocess.Popen([exe, *args], stdout=fo, stderr=fe,
                                    creationflags=subprocess.DETACHED_PROCESS)
    except Exception as e:                                  # noqa: BLE001
        return {"ok": False, "detail": f"起进程失败：{type(e).__name__}: {e}", "steps": steps}

    limit = int(wait or p.get("load_timeout") or WAIT_DEFAULT)
    want = Path(str(p["model"])).resolve()
    t0 = time.time()
    last_note = 0.0
    while True:
        el = time.time() - t0
        if el > limit:
            stop(cfg)
            return {"ok": False, "pid": proc.pid,
                    "detail": f"等了 {limit} 秒还没就绪，已收掉。日志尾巴：\n{_tail(err_log)}",
                    "steps": steps, "log": str(err_log)}
        if proc.poll() is not None:
            return {"ok": False, "pid": proc.pid, "code": proc.returncode,
                    "detail": f"进程起来就退了（code {proc.returncode}）。日志尾巴：\n"
                              f"{_tail(err_log) or _tail(out_log)}",
                    "steps": steps, "log": str(err_log)}
        if health(port) == 200:
            d = props(port)
            got = _model_of(d)
            if got and Path(got).resolve() == want:
                apply(cfg, name)
                return {"ok": True, "pid": proc.pid, "secs": round(el, 1),
                        "profile": name, "model": str(want), "port": port,
                        "ctx": int((d.get("default_generation_settings") or {}).get("n_ctx")
                                   or d.get("n_ctx") or 0),
                        "vision": bool((d.get("modalities") or {}).get("vision")),
                        "detail": f"{name} 就绪，用了 {el:.0f} 秒",
                        "steps": steps, "log": str(err_log)}
            # 端口上是别的模型：不是"还没好"，是"不是我要的"
            if got:
                stop(cfg)
                return {"ok": False, "detail": f"端口上跑的是 {got}，不是 {want}，已收掉",
                        "steps": steps}
        if on_progress and el - last_note >= 5:
            last_note = el
            on_progress(f"{name} 加载中… {el:.0f}s")
        time.sleep(POLL)


def apply(cfg: dict, name: str) -> dict:
    """把配置对齐到某档位：模型名、模型列表、窗口、能力、思考开关、端口。

    只改内存里的 cfg，存盘交给调用方——出错了不至于把配置文件写坏。
    """
    name, p = profile(cfg, name)
    if not p:
        return {"ok": False, "detail": "没这个档位"}
    local = cfg.setdefault("providers", {}).setdefault("local", {})
    model = str(p["model"])
    port = _port(p, cfg)

    local["model"] = model
    models = [m for m in (local.get("models") or []) if m and m != model]
    local["models"] = [model] + models
    local["base_url"] = f"http://127.0.0.1:{port}/v1"
    if cfg.get("provider") == "local":
        cfg["base_url"] = local["base_url"]

    ctx = int(p.get("ctx") or 32768)
    reserve = max(1024, min(ctx // 8, 16384))
    local.setdefault("model_ctx", {})[model] = {"max_tokens": ctx, "reserve": reserve}
    local.setdefault("model_caps", {})[model] = {
        "tools": True, "json": True, "vision": bool(p.get("vision", False))}
    if "no_think" in p:
        local["no_think"] = bool(p["no_think"])

    applied = False
    try:
        from . import config as _cfg
        applied = _cfg.apply_model_ctx(cfg, "local", model)
    except Exception:                                       # noqa: BLE001
        pass
    return {"ok": True, "model": model, "port": port, "ctx": ctx,
            "ctx_applied": applied, "no_think": local.get("no_think")}


def switch(cfg: dict, name: str, wait: int = 0, on_progress=None) -> dict:
    """换档 = start（内部先停）。成功后配置已对齐，存盘由调用方决定。"""
    return start(cfg, name, wait=wait, on_progress=on_progress)
