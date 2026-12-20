"""批量执行：一条流程，跑一份参数表。

流程解决的是「同一个活怎么再干一遍」，真实需求是「把这一批都干一遍」。
区别不在循环那一行 for，而在这三件事上：

  1. **参数从哪来**——一个目录里的文件、一个清单文件的每一行、还是当场给的清单
  2. **中途一条挂了怎么办**——继续跑完（免得一条坏的全批停），还是立刻停（后面依赖前一条）
  3. **跑完怎么交账**——哪几条成了、哪几条败、败在第几步、总共多久

这三件做对，批量才敢交出去跑；否则就是「挂一宿，早上起来不知道发生了什么」。
"""
from __future__ import annotations

import time
from pathlib import Path

from . import flows
from .logging import log_dir

MAX_ITEMS = 500                 # 防呆：一次最多跑这么多条
MIN_GAP = 0.0
DEFAULT_GAP = 0.3               # 每条之间喘口气，给上一条的窗口/对话框留时间关掉
# 日志目录不再写死成 data/logs：走 logging.log_dir()，测试期间它会被指到临时目录


# ------------------------------------------------------------------ 参数从哪来

def _from_dir(folder: str, pattern: str, recursive: bool) -> list[dict]:
    """把目录里的文件变成一条条参数。"""
    root = Path(folder).expanduser()
    if not root.exists():
        raise ValueError(f"目录不存在：{folder}")
    if not root.is_dir():
        raise ValueError(f"这不是目录：{folder}")

    pats = [p.strip() for p in str(pattern or "*").replace("；", ",").replace(";", ",").split(",") if p.strip()]
    if not pats:
        pats = ["*"]

    seen: dict[str, Path] = {}
    for p in pats:
        it = root.rglob(p) if recursive else root.glob(p)
        for f in it:
            if f.is_file():
                seen[str(f.resolve()).lower()] = f

    files = sorted(seen.values(), key=lambda f: str(f).lower())
    out = []
    for f in files:
        out.append({
            "file": str(f),
            "name": f.name,
            "stem": f.stem,
            "ext": f.suffix,
            "dir": str(f.parent),
        })
    return out


def _from_file(path: str) -> list[dict]:
    """把清单文件的每一行变成一条参数（空行和 # 开头的跳过）。"""
    p = Path(path).expanduser()
    if not p.exists():
        raise ValueError(f"清单文件不存在：{path}")
    out = []
    for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        out.append({"value": s})
    return out


def _from_items(items) -> list[dict]:
    out = []
    for it in items or []:
        if isinstance(it, dict):
            out.append(dict(it))
        else:
            out.append({"value": str(it)})
    return out


def expand(items=None, from_dir: str = "", pattern: str = "*",
           recursive: bool = False, from_file: str = "",
           limit: int = 0) -> list[dict]:
    """把各种来源的「要跑哪些」统一成一份参数清单。

    优先级：直接给的 items > from_dir > from_file。
    多个来源同时给会报错——猜你想用哪个，通常猜错。
    """
    srcs = sum(bool(x) for x in (items, from_dir, from_file))
    if srcs == 0:
        raise ValueError("没说要跑哪些：items / from_dir / from_file 三样得给一样")
    if srcs > 1:
        raise ValueError("items / from_dir / from_file 只能给一样，别让我猜")

    if items:
        rows = _from_items(items)
    elif from_dir:
        rows = _from_dir(from_dir, pattern, bool(recursive))
    else:
        rows = _from_file(from_file)

    if len(rows) > MAX_ITEMS:
        raise ValueError(f"一次最多 {MAX_ITEMS} 条，这次有 {len(rows)} 条。"
                         "拆成几批跑，或者用 limit 先试水")

    n = int(limit or 0)
    if n > 0:
        rows = rows[:n]
    return rows


# ------------------------------------------------------------------ 跑

def _vars_of(item: dict, idx: int, total: int) -> dict:
    """给一条参数补上序号变量。序号强制覆盖，免得用户自己写的 i 和实际对不上。"""
    d = {str(k): ("" if v is None else str(v)) for k, v in (item or {}).items()}
    d["i"] = str(idx)              # 第几条，从 1 起
    d["n"] = str(idx - 1)          # 从 0 起，给「第一个」这种逻辑用
    d["total"] = str(total)
    return d


def run(flow: str, items=None, from_dir: str = "", pattern: str = "*",
        recursive: bool = False, from_file: str = "", limit: int = 0,
        on_fail: str = "continue", gap: float = DEFAULT_GAP,
        dry_run: bool = False, on_step=None) -> dict:
    """逐条跑一条流程。

    on_fail="continue" 一条挂了接着跑下一条；"stop" 立刻停（后面的事项依赖前一条时用）。

    返回 dict：total / ok / fail / skipped / rows / stopped / log。
    """
    # 先确认流程真的存在：名字打错时宁可一条不跑，也不能跑出「3 成 0 败」的假账
    fl = flows.load(flow)
    if not fl:
        raise ValueError(f"没有叫「{flow}」的流程，一条都没跑")
    if not fl.get("steps"):
        raise ValueError(f"流程「{flow}」是空的，没东西可跑")

    rows = expand(items, from_dir, pattern, recursive, from_file, limit)
    total = len(rows)
    res = {"flow": flow, "total": total, "ok": 0, "fail": 0, "skipped": 0,
           "rows": [], "stopped": False, "log": "", "dry_run": bool(dry_run)}

    if dry_run:
        res["skipped"] = total
        res["rows"] = [{"i": i + 1, "vars": _vars_of(it, i + 1, total), "ok": None,
                        "secs": 0.0, "say": "（干跑，没执行）"} for i, it in enumerate(rows)]
        return res

    gap = max(MIN_GAP, float(gap if gap is not None else DEFAULT_GAP))
    t_all = time.time()
    for idx, item in enumerate(rows, start=1):
        v = _vars_of(item, idx, total)
        t0 = time.time()
        try:
            out = flows.run(flow, v)
            # 只认「跑完了」才算成。不能只看「没有 ✗」——流程名打错、流程是空的，
            # 报告里同样一个 ✗ 都没有，那种「一步没跑」绝不能算成功。
            ok = ("跑完了" in out) and ("✗" not in out)
            say = _short(out, ok)
        except Exception as e:                            # noqa: BLE001
            ok, say = False, f"抛异常：{type(e).__name__}: {e}"
        secs = time.time() - t0

        res["rows"].append({"i": idx, "vars": v, "ok": ok, "secs": secs, "say": say})
        if ok:
            res["ok"] += 1
        else:
            res["fail"] += 1

        if on_step:
            try:
                on_step(idx, total, ok, say, secs)
            except Exception:                             # noqa: BLE001
                pass

        if not ok and str(on_fail).lower() in ("stop", "停", "停掉"):
            res["stopped"] = True
            res["skipped"] = total - idx
            break
        if idx < total and gap:
            time.sleep(gap)

    res["secs"] = time.time() - t_all
    res["log"] = str(_write_log(res))
    return res


def _short(out: str, ok: bool) -> str:
    """从流程报告里揪出一句有用的：成了就说步数，败了就说卡在哪一步。"""
    lines = [ln.strip() for ln in str(out or "").splitlines() if ln.strip()]
    if not lines:
        return ""
    if ok:
        for ln in reversed(lines):                        # 末尾那句是汇总
            if "全成" in ln or "步" in ln:
                return ln[:120]
        return lines[-1][:120]
    for ln in lines:
        if "✗" in ln:
            return ln[:160]
    return lines[-1][:160]


def _write_log(res: dict) -> Path:
    d = log_dir()
    d.mkdir(parents=True, exist_ok=True)
    ts = time.strftime("%Y%m%d-%H%M%S")
    p = d / f"batch-{ts}.log"
    lines = [f"# 批量跑「{res['flow']}」 {time.strftime('%Y-%m-%d %H:%M:%S')}",
             f"# 共 {res['total']} 条，成 {res['ok']}，败 {res['fail']}，跳过 {res['skipped']}"
             + ("（中途按 on_fail=stop 停了）" if res.get("stopped") else ""),
             f"# 用时 {res.get('secs', 0):.0f} 秒"]
    for r in res["rows"]:
        state = "OK" if r["ok"] else ("—" if r["ok"] is None else "FAIL")
        v = "，".join(f"{k}={val}" for k, val in r["vars"].items()
                     if k not in ("i", "n", "total"))
        lines.append(f"{r['i']}\t{state}\t{r['secs']:.1f}s\t{v[:160]}\t{r['say'][:200]}")
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return p
