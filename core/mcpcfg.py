"""MCP server 配置的读写与校验（纯逻辑，不碰界面）。

界面只是壳：加/删/改 server、探测工具、配权限，最终都落成这里的
dict 结构写回 config.json。放独立文件是为了能脱离 Qt 测。
"""
import copy
import re

MODES = ("read", "write", "exec")
MODE_LABELS = {"read": "只读", "write": "标准", "exec": "执行"}

# 名字会被拿去做工具前缀（mcp__<name>__<tool>），所以只允许安分字符
NAME_RE = re.compile(r"^[A-Za-z0-9_.-]{1,32}$")

# 认得的字段，其余原样保留（别把用户手写的冷门字段吃掉）
KNOWN = ("command", "args", "env", "cwd", "enabled", "mode",
         "tool_modes", "timeout", "allow", "deny", "desc")

TEMPLATE = {
    "command": "",
    "args": [],
    "enabled": True,
    "mode": "read",
    "tool_modes": {},
    "timeout": 120,
    "desc": "",
}


def servers_of(cfg: dict) -> dict:
    """配置里的 server 表（永远返回 dict，别让上层到处判空）。"""
    m = (cfg or {}).get("mcp") or {}
    s = m.get("servers")
    return s if isinstance(s, dict) else {}


def default() -> dict:
    return copy.deepcopy(TEMPLATE)


def new_name(taken) -> str:
    """给个不重名的默认名。"""
    taken = set(taken or ())
    for i in range(1, 100):
        n = f"server{i}" if i > 1 else "server"
        if n not in taken:
            return n
    return "server"


def validate(name: str, spec: dict) -> str:
    """返回错误说明，没问题返回空串。"""
    name = (name or "").strip()
    if not name:
        return "名字不能为空"
    if not NAME_RE.match(name):
        return "名字只能是字母、数字、下划线、点、横杠（最多 32 个字符）——它会变成工具名的前缀"
    if not isinstance(spec, dict):
        return "配置格式不对"
    if not str(spec.get("command") or "").strip():
        return "命令不能为空（要启动 server 的那个程序，比如 python.exe）"
    mode = spec.get("mode") or "read"
    if mode not in MODES:
        return f"默认权限只能是 {'/'.join(MODES)}"
    try:
        t = float(spec.get("timeout") or 120)
        if t <= 0 or t > 3600:
            return "超时要在 1～3600 秒之间"
    except (TypeError, ValueError):
        return "超时得是数字"
    bad = [k for k, v in (spec.get("tool_modes") or {}).items() if v not in MODES]
    if bad:
        return f"这些工具的权限写错了：{', '.join(map(str, bad))}"
    args = spec.get("args")
    if args is not None and not isinstance(args, (list, tuple)):
        return "参数得是一行一个（列表）"
    for k in ("allow", "deny"):
        v = spec.get(k)
        if v is not None and not isinstance(v, (list, tuple)):
            return f"{k} 得是列表"
    return ""


def clean(spec: dict) -> dict:
    """规范化：去掉空值、补默认、参数去空白行。

    结果对「语义相同的配置」是稳定的——没写 enabled/mode/timeout 的和写了默认值的
    归一成同一形态，这样「改没改过」才比得出来（不然点个保存就无脑重连一次）。
    """
    # 手写 json 里 enabled 可能是 0 / "false" / "no"，都算停用
    raw = spec.get("enabled", True)
    if isinstance(raw, str):
        on = raw.strip().lower() not in ("0", "false", "no", "off", "")
    else:
        on = bool(raw)
    out = {"enabled": on,
           "mode": spec.get("mode") if spec.get("mode") in MODES else "read"}
    try:
        out["timeout"] = max(1, min(3600, int(float(spec.get("timeout") or 120))))
    except (TypeError, ValueError):
        out["timeout"] = 120
    if str(spec.get("command") or "").strip():
        out["command"] = str(spec["command"]).strip()
    for k in KNOWN:
        if k not in spec or k in ("enabled", "mode", "timeout", "command"):
            continue
        v = spec[k]
        if k == "args":
            rows = [str(x).strip() for x in (v or []) if str(x).strip()]
            if rows:
                out["args"] = rows
            continue
        if k in ("allow", "deny"):
            rows = [str(x).strip() for x in (v or []) if str(x).strip()]
            if rows:
                out[k] = rows
            continue
        if k == "tool_modes":
            tm = {str(a): str(b) for a, b in (v or {}).items() if a and b in MODES}
            if tm:
                out["tool_modes"] = tm
            continue
        if k in ("env",):
            if v:
                out[k] = dict(v)
            continue
        s = str(v or "").strip()
        if s:
            out[k] = s
    # 其余字段原样带着，别把扩展字段丢了
    for k, v in spec.items():
        if k not in out and k not in KNOWN:
            out[k] = v
    return out


def put(cfg: dict, name: str, spec: dict) -> dict:
    """把一台 server 写进 cfg（就地改，返回 cfg）。"""
    cfg.setdefault("mcp", {}).setdefault("servers", {})
    cfg["mcp"]["servers"][name] = clean(spec)
    return cfg


def drop(cfg: dict, name: str) -> dict:
    s = servers_of(cfg)
    s.pop(name, None)
    return cfg


def rename(cfg: dict, old: str, new: str) -> dict:
    """改名：工具前缀跟着变，工具级权限照旧带着。"""
    s = servers_of(cfg)
    if old == new or old not in s:
        return cfg
    s[new] = s.pop(old)
    return cfg


def summary(spec: dict) -> str:
    """列表里那一行小字：命令 + 工具数/权限。"""
    cmd = str(spec.get("command") or "")
    cmd = cmd.replace("\\", "/").split("/")[-1] or cmd
    bits = [cmd or "（没配命令）"]
    if spec.get("enabled") is False:
        bits.append("已停用")
    else:
        bits.append(MODE_LABELS.get(spec.get("mode") or "read", "只读"))
        n = len(spec.get("tool_modes") or {})
        if n:
            bits.append(f"{n} 个单独提权")
    return " · ".join(bits)


def tool_modes_table(spec: dict, tools) -> list:
    """给界面用的权限表：[(工具名, 当前档, 说明)]。
    tools 是探测出来的 [{"name","description"}]，没探测就只列已配过的。"""
    cur = spec.get("tool_modes") or {}
    base = spec.get("mode") or "read"
    rows, seen = [], set()
    for t in tools or []:
        n = t.get("name")
        if not n:
            continue
        seen.add(n)
        rows.append((n, cur.get(n) or base, (t.get("description") or "")[:120]))
    for n, m in cur.items():                 # 配过但这轮没探测到的，也留着
        if n not in seen:
            rows.append((n, m, ""))
    return rows


def apply_tool_modes(spec: dict, rows) -> dict:
    """把权限表写回 spec：和默认档一样的就不单独记（配置干净点）。"""
    base = spec.get("mode") or "read"
    tm = {}
    for n, m, *_ in rows:
        if not n:
            continue
        if m != base:
            tm[str(n)] = str(m)
    spec["tool_modes"] = tm
    return spec


def discover(name: str, spec: dict, log_dir=None):
    """连一次问它有哪些工具。返回 (tools, error)。连不上不抛。"""
    from . import mcp
    srv = mcp.Server(name or "probe", spec, log_dir)
    try:
        srv.handshake()
        srv.list_tools()
        out = []
        for t in srv.tools:
            n = t.get("name")
            if n:
                out.append({"name": n,
                            "description": (t.get("description") or "").strip()})
        return out, ""
    except Exception as e:                   # noqa: BLE001
        return [], f"{type(e).__name__}: {e}"
    finally:
        try:
            srv.close()
        except Exception:                    # noqa: BLE001
            pass


def _port_of_file(path: str) -> str:
    """从别人家的配置文件里读 `port`，读不到就返回空串。

    health 里可以写占位：

        "health": {"url": "http://127.0.0.1:{port}/api/ping",
                   "port_of": "C:\\Users\\me\\FreeDL\\app\\config.json"}

    对方改了端口，这盏灯自己跟过去，不用两边各存一份数字——2026-12-26 就是
    两边各记一份、改了一边没改另一边，插头静默错位探不通。
    """
    if not path:
        return ""
    import json
    import os
    try:
        with open(os.path.expanduser(path), encoding="utf-8-sig") as f:
            p = json.load(f).get("port")
    except Exception:                        # noqa: BLE001 读不到就当没配
        return ""
    if isinstance(p, int) and 0 < p < 65536:
        return str(p)
    if isinstance(p, str) and p.strip().isdigit():
        return str(int(p.strip()))
    return ""


def probe_health(spec: dict, timeout: float = 2.5) -> str:
    """插头背后的那个东西在不在。

    有些插头只是个转发层（比如 FreeDL 下载器），插头进程永远连得上，
    但真正干活的服务可能还没起——光看「插着 ●」看不出来。
    这类 server 在配置里写一行：

        "health": {"url": "http://127.0.0.1:8765/api/ping", "label": "下载器"}

    没写就返回空串，界面什么也不显示（不写的插头照旧）。
    """
    h = spec.get("health")
    if isinstance(h, str):
        h = {"url": h}
    if not isinstance(h, dict):
        return ""
    url = str(h.get("url") or "").strip()
    if not url:
        return ""
    if "{port}" in url:
        got = _port_of_file(str(h.get("port_of") or ""))
        if not got:
            return ""
        url = url.replace("{port}", got)
    label = str(h.get("label") or "服务").strip() or "服务"
    import urllib.error
    import urllib.request
    from . import httpopener
    try:
        with httpopener.open(url, urllib.request.Request(url), timeout) as r:
            good = 200 <= getattr(r, "status", 200) < 300
    except urllib.error.HTTPError as e:
        # 有应答就算活着：401/404 说明那个端口上确实有东西在听
        return f"{label}在线（回的 {e.code}）"
    except Exception:                        # noqa: BLE001 连不上是常态，不是错误
        return f"{label}没起"
    return f"{label}{'在线' if good else '应答不对'}"
