"""轻量调度层：在注册表闸门之外，给工具执行包一层超时 / 缓存 / 分类 / 克制重试。

分层关系（别混）：
    registry.call  查表 → 权限闸门 → 参数校验 → 进函数，仍是底层执行入口
    dispatch.run   生产链路在这一层过：缓存查 → 线程限时执行 → 失败分类 → 缓存写

设计尺子：
    - 不改 ``registry.call(name, args) -> str`` 签名，老测试和脚本直接调它行为不变；
      只有 agent 生产链路改走 ``dispatch.run``。
    - 缓存只收本地纯读工具；写 / 执行 / 挂起等人的工具一律不缓存。
    - 重试只对瞬时类（超时 / 网络）最多 1 次；参数 / 权限 / 找不到 / 程序错不重试。
    - 超时是外层兜底：Python 没法强杀线程，超时后后台线程跑完结果丢弃，不卡住主流程。
"""
import concurrent.futures
import json
import threading
import time

from . import errors
from . import registry

# 缓存上限：会话内只读结果，超了按写入先后淘汰最早的。
CACHE_MAX = 64
# 瞬时失败重试前的短退避秒数。
_BACKOFF = 0.5

# 默认超时（秒），按工具 mode 分档；配置 tools.scheduler.timeout 可覆盖。
_DEFAULT_TIMEOUT = {"read": 30, "write": 120, "exec": 120}

# 挂起等人 / 改面板类工具：不套调度层限时。它们的等待口径归内核自己管
# （ask_user 走 answer_timeout，审批 / 授权闸门各有定时）；read 档 30 秒
# 会把一个等人的提问当成超时掐断——人还没点，回执先被丢弃，界面定格成
# "已选"、内核却记成"没选"，两边对不上。
_NO_DEADLINE = {"ask_user", "update_plan"}

# 允许缓存的本地纯读工具白名单。网络读（web_search/fetch_page）结果随时间变，不收；
# 写 / 执行 / 改面板 / 挂起等人的工具也不收。
CACHEABLE = {
    "list_dir", "find_files", "read_file", "grep", "count_lines",
    "lnk_target", "recall", "find_sessions", "read_session",
    "media_probe", "system_report",
}

# 这些参数键当成"文件路径"，用来取 mtime+size 做缓存失效判断。
_PATH_KEYS = ("path", "from_dir", "dest", "save_to")

_CFG = {
    "cache": True,
    "retry": True,
    "timeout": dict(_DEFAULT_TIMEOUT),
}

_cache: dict = {}
_lock = threading.Lock()
_pool = concurrent.futures.ThreadPoolExecutor(max_workers=4, thread_name_prefix="disp")


def configure(cfg: dict) -> None:
    """从配置读调度开关。cfg 为空 / 没配过就用默认值（缓存、重试都开）。

    配置 / 目录重载等同一次会话边界重置：旧只读缓存一并清掉，不沿用陈旧结果。
    """
    global _CFG
    s = (cfg or {}).get("tools") or {}
    sched = s.get("scheduler") or {}
    timeout = dict(_DEFAULT_TIMEOUT)
    timeout.update(sched.get("timeout") or {})
    _CFG = {
        "cache": bool(sched.get("cache", True)),
        "retry": bool(sched.get("retry", True)),
        "timeout": timeout,
    }
    with _lock:
        _cache.clear()


def _args_key(args: dict) -> str:
    """缓存键：参数排序后 JSON，保证 ``{a:1,b:2}`` 和 ``{b:2,a:1}`` 同一条。"""
    return json.dumps(args or {}, ensure_ascii=False, sort_keys=True, default=str)


def _path_stats(args: dict) -> dict | None:
    """取路径参数的 mtime+size；路径不存在记 None（失效时重新读）。"""
    stats = {}
    for k in _PATH_KEYS:
        v = args.get(k)
        if not isinstance(v, str) or not v.strip():
            continue
        try:
            p = registry.resolve(v)
            st = p.stat()
            stats[k] = (st.st_mtime_ns, st.st_size)
        except Exception:                    # noqa: BLE001
            stats[k] = None
    return stats or None


def _still_fresh(entry: dict, args: dict) -> bool:
    """缓存条目还有效吗：文件类比对 mtime+size，无路径类直接算新鲜。"""
    old = entry.get("stat")
    if old is None:
        return True
    now = _path_stats(args)
    return now == old


def _cache_get(name: str, args: dict, allowed: bool):
    if not (allowed and _CFG["cache"] and name in CACHEABLE):
        return None
    with _lock:
        entry = _cache.get((name, _args_key(args)))
        if entry is None:
            return None
        if not _still_fresh(entry, args):
            _cache.pop((name, _args_key(args)), None)
            return None
        return entry["result"]


def _cache_put(name: str, args: dict, result: str, allowed: bool) -> None:
    if not (allowed and _CFG["cache"] and name in CACHEABLE):
        return
    key = (name, _args_key(args))
    entry = {"result": result, "stat": _path_stats(args), "at": time.time()}
    with _lock:
        if len(_cache) >= CACHE_MAX:
            oldest = min(_cache, key=lambda k: _cache[k]["at"])
            _cache.pop(oldest, None)
        _cache[key] = entry


def _exec_with_timeout(backend, name: str, args: dict, timeout: float | None) -> str:
    """把底层执行放进线程，到点不等了。线程不可强杀，超时后结果丢弃。

    timeout 为 None 表示不套限时（挂起等人 / 改面板类工具），一直等到底层返回。
    """
    fut = _pool.submit(backend, name, args)
    try:
        return fut.result() if timeout is None else fut.result(timeout=timeout)
    except concurrent.futures.TimeoutError:
        fut.cancel()
        raise TimeoutError(f"工具 {name} 超过 {timeout:.0f}s 未返回")


def run(name: str, args: dict, backend=None) -> dict:
    """生产链路入口。返回 ``{ok, output, kind, cached, elapsed}``。

    kind 为 "ok" 表示成功；失败时是 errors.py 的类别名。
    backend 是底层执行入口（默认 ``registry.call``）；agent 传 ``tools.call``，
    这样既有老测试 mock ``tools.call`` 拦截后端的链路仍然生效。
    不在这一层抛异常——失败也结构化回给 agent，由它决定回灌和换手。
    """
    backend = backend or registry.call
    # 只有真实注册表后端的结果才缓存；测试 / 脚本注入的假后端不缓存，
    # 免得一次假成功被记进会话缓存，挡住后面真实的失败重试。
    allowed_cache = backend is registry.call
    tool = registry.REGISTRY.get(name)
    cached = _cache_get(name, args, allowed_cache)
    if cached is not None:
        # 缓存是首次执行过闸门时记下的；这里再复查一次，权限 / 禁用变了不放行旧结果。
        # 工具已查不到（未知 / 已注销）也不放行陈旧缓存，交后端闸门走未知工具口径。
        if tool is None:
            cached = None
        elif tool.blocked_reason():
            why = tool.blocked_reason()
            return {"ok": False, "output": why, "kind": errors.PERMISSION,
                    "cached": False, "elapsed": 0.0}
        if cached is not None:
            return {"ok": True, "output": cached, "kind": "ok",
                    "cached": True, "elapsed": 0.0}

    # 工具级超时优先（出图 / 长任务显式给长一点）；没给再按 mode 分档。
    if name in _NO_DEADLINE:
        deadline = None
    else:
        deadline = (getattr(tool, "timeout", None)
                    or _CFG["timeout"].get(
                        getattr(tool, "mode", "read"), _DEFAULT_TIMEOUT["read"]))
    attempts = 1 + (1 if _CFG["retry"] else 0)
    t0 = time.time()
    last_kind = errors.RUNTIME

    for i in range(attempts):
        try:
            out = _exec_with_timeout(backend, name, args or {}, deadline)
            _cache_put(name, args or {}, out, allowed_cache)
            return {"ok": True, "output": out, "kind": "ok",
                    "cached": False, "elapsed": time.time() - t0}
        except Exception as e:            # noqa: BLE001
            last_kind, _label = errors.classify(e, f"{type(e).__name__}: {e}")
            if errors.is_retryable(last_kind) and i < attempts - 1:
                time.sleep(_BACKOFF)
                continue
            output = f"{type(e).__name__}: {e}"
            return {"ok": False, "output": output, "kind": last_kind,
                    "cached": False, "elapsed": time.time() - t0}

    # 走到这里只可能是最后一次循环也没 return，兜底返回（理论上不会到）。
    return {"ok": False, "output": "工具执行未返回", "kind": last_kind,
            "cached": False, "elapsed": time.time() - t0}


def clear_cache() -> None:
    """清空只读缓存（会话切换 / 手动刷新时用）。"""
    with _lock:
        _cache.clear()
