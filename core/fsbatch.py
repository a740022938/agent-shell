"""文件批处理：一批文件的改名 / 搬移 / 复制。

和 flow_batch 的分工：那个管「一批活怎么跑完」，这个管「动手之前先把文件摆好」——
下载夹里 300 个 `IMG_20260xxx.jpg` 要按日期归档、一批截图要统一改名，
以前只能靠 run_python 现场写代码。

这是本工程里第一组**直接改磁盘**的批量操作，所以三条硬规矩先立住：

  1. **默认只出计划，不碰磁盘**。要真动必须 apply=true。
     改名和搬移错了不像点错按钮——没有「撤销」按钮可按。
  2. **真动之前先把操作清单落盘**，能原路退回去（undo=清单路径）。
  3. **目标已存在时默认跳过，不覆盖**。覆盖要 on_exists="overwrite" 明说，
     而且覆盖前会把目标文件备份一份（走 fs 那套 data/backups）。
"""
from __future__ import annotations

import json
import shutil
import time
from datetime import datetime
from pathlib import Path

from .logging import log_dir
from .tools import registry

MAX_ITEMS = 500                 # 一次最多动这么多，防手滑
# 日志/撤销账不再写死 data/logs：走 logging.log_dir()，测试期间指到临时目录
BAD_CHARS = set('\\/:*?"<>|')   # Windows 文件名非法字符

PLACEHOLDERS = "name stem ext parent i i0 n total mtime size rel_parent dir file".split()


# ------------------------------------------------------------------ 挑文件

def _patterns(pattern: str) -> list[str]:
    pats = [p.strip() for p in str(pattern or "*").replace("；", ",").replace(";", ",").split(",")
            if p.strip()]
    return pats or ["*"]


def collect(from_dir: str = ".", pattern: str = "*", recursive: bool = False,
            limit: int = 0) -> tuple[Path, list[Path]]:
    """把一个目录里该动的文件挑出来。返回（根目录, 文件清单）。"""
    root = registry.resolve(from_dir or ".")
    if not root.exists():
        raise ValueError(f"目录不存在：{root}")
    if not root.is_dir():
        raise ValueError(f"这不是目录：{root}")

    seen: dict[str, Path] = {}
    for pat in _patterns(pattern):
        it = root.rglob(pat) if recursive else root.glob(pat)
        for f in it:
            if f.is_file():
                seen[str(f).lower()] = f

    files = sorted(seen.values(), key=lambda f: str(f).lower())
    n = int(limit or 0)
    if n > 0:
        files = files[:n]
    if len(files) > MAX_ITEMS:
        raise ValueError(f"一次最多动 {MAX_ITEMS} 个文件，这次挑出 {len(files)} 个。"
                         "用 limit 先试一批，或者把活拆开做")
    return root, files


# ------------------------------------------------------------------ 模板

class _Vars(dict):
    """占位符不认识时给一句人话，而不是 KeyError: 'stemm'。"""

    def __missing__(self, key):
        raise ValueError(f"模板里的占位符「{{{key}}}」不认识。能用的有：" + " ".join(
            "{" + k + "}" for k in PLACEHOLDERS))


def _vars_of(f: Path, i: int, total: int, root: Path) -> _Vars:
    try:
        st = f.stat()
        mtime = datetime.fromtimestamp(st.st_mtime)
        size = st.st_size
    except OSError:
        mtime, size = datetime.fromtimestamp(0), 0
    try:
        rel_parent = str(f.parent.relative_to(root))
    except ValueError:
        rel_parent = ""
    return _Vars(
        name=f.name, stem=f.stem, ext=f.suffix, parent=f.parent.name,
        i=i, i0=i - 1, n=i - 1, total=total,
        mtime=mtime, size=size, rel_parent=rel_parent,
        dir=str(f.parent), file=str(f),
    )


def render(tpl: str, v: _Vars) -> str:
    """套模板。没有占位符的字符串原样返回（省掉一堆没必要的解析）。

    写的占位符不认识时必须报错，不能悄悄当字面量——那样用户写错 {stemm}，
    文件名会原样带一串 {stemm} 出去，几百个文件改完才发现。
    真要写字面花括号，按 format 的规矩双写：{{ }}
    """
    s = str(tpl or "")
    if "{" not in s and "}" not in s:
        return s
    try:
        return s.format_map(v)
    except ValueError as e:
        if "不认识" in str(e):
            raise ValueError(str(e))
        raise ValueError(f"模板写法有问题：{e}（要写字面的花括号，请双写 {{{{ 和 }}}}）")


# ------------------------------------------------------------------ 出计划

def _free_name(dst: Path, taken: set[str]) -> Path:
    """重名时加 (2) (3)…… 直到不撞车。"""
    stem, ext, parent = dst.stem, dst.suffix, dst.parent
    k = 2
    while True:
        cand = parent / f"{stem}({k}){ext}"
        key = str(cand).lower()
        if key not in taken and not cand.exists():
            return cand
        k += 1


def plan(op: str, from_dir: str = ".", pattern: str = "*", recursive: bool = False,
         limit: int = 0, to: str = "", to_dir: str = "",
         on_exists: str = "skip") -> dict:
    """把「要做什么」想清楚，写成一行行的计划。这一步一个字节都不改。"""
    op = str(op or "rename").strip().lower()
    if op not in ("rename", "move", "copy"):
        raise ValueError(f"不认识的动作用「{op}」，只支持 rename / move / copy")
    if op in ("move", "copy") and not str(to_dir or "").strip():
        raise ValueError(f"{op} 得给 to_dir（搬到哪儿）")
    if op == "rename" and str(to_dir or "").strip():
        raise ValueError("rename 就在原地改名，不给 to_dir；要换目录用 op=move")
    if op == "rename" and not str(to or "").strip():
        raise ValueError("rename 得给 to（新名字模板），比如 {stem}_新{ext} 或 图片_{i:03}{ext}")

    on_exists = str(on_exists or "skip").strip().lower()
    if on_exists not in ("skip", "rename", "overwrite"):
        raise ValueError(f"不认识的 on_exists「{on_exists}」，只支持 skip / rename / overwrite")

    root, files = collect(from_dir, pattern, recursive, limit)
    dest_root = registry.resolve(to_dir) if str(to_dir or "").strip() else None
    if dest_root is not None and dest_root.exists() and not dest_root.is_dir():
        raise ValueError(f"to_dir 不是目录：{dest_root}")

    total = len(files)
    rows, taken = [], set()
    for i, f in enumerate(files, start=1):
        v = _vars_of(f, i, total, root)
        row = {"i": i, "src": str(f), "dst": "", "state": "", "note": ""}
        try:
            name = render(to, v) if str(to or "").strip() else f.name
            # 允许模板里带子目录（{mtime:%Y-%m}/{name} 就是按年月归档），
            # 但每一段都得是干净的文件名：段内不许有非法字符，也不许出现 .. 往回跳
            segs = str(name).replace("\\", "/").split("/")
            bad = [c for seg in segs for c in seg if c in BAD_CHARS and c not in "/\\"]
            jumps = [s for s in segs if s in ("..", ".")]
            if bad:
                row.update(state="bad", note=f"新名字里有不能用的字符 {' '.join(sorted(set(bad)))}：{name}")
                rows.append(row)
                continue
            if jumps:
                row.update(state="bad", note=f"名字里不许用 .. 往回跳：{name}")
                rows.append(row)
                continue
            if not any(s.strip() for s in segs):
                row.update(state="bad", note="模板套出来是个空名字")
                rows.append(row)
                continue

            if op == "rename":
                dst = f.parent / name
            else:
                sub = dest_root
                if recursive and v["rel_parent"]:
                    sub = dest_root / v["rel_parent"]      # 递归搬移保留原来的目录结构
                dst = sub / name

            if dst.resolve() == f.resolve():
                row.update(dst=str(dst), state="same", note="改了等于没改（新名字和原名一样）")
                rows.append(row)
                continue

            key = str(dst).lower()
            if dst.exists() or key in taken:
                if on_exists == "overwrite":
                    row["note"] = "目标已存在，会覆盖（先备份目标）"
                elif on_exists == "rename":
                    dst = _free_name(dst, taken)
                    row["note"] = "目标已存在，改叫这个"
                else:
                    row.update(dst=str(dst), state="conflict", note="目标已存在，跳过不覆盖")
                    rows.append(row)
                    continue
            taken.add(str(dst).lower())
            row["dst"] = str(dst)
            row["state"] = "ok"
        except ValueError as e:
            row.update(state="bad", note=str(e))
        rows.append(row)

    return {"op": op, "root": str(root), "to_dir": str(dest_root or ""),
            "on_exists": on_exists, "rows": rows, "total": total}


# ------------------------------------------------------------------ 真动

def _undo_path() -> Path:
    d = log_dir()
    d.mkdir(parents=True, exist_ok=True)
    ts = time.strftime("%Y%m%d-%H%M%S")
    p = d / f"fsbatch-{ts}.json"
    k = 2
    while p.exists():
        p = d / f"fsbatch-{ts}-{k}.json"
        k += 1
    return p


def run(p: dict) -> dict:
    """照着计划真动。每成功一条就把「怎么退回来」记进 undo 清单。"""
    op = p["op"]
    res = {"op": op, "done": [], "failed": [], "skipped": [], "undo": ""}
    todos = [r for r in p["rows"] if r["state"] == "ok"]
    res["skipped"] = [r for r in p["rows"] if r["state"] != "ok"]
    if not todos:
        return res

    undo_file = _undo_path()
    undo_rows = []
    t0 = time.time()

    for r in todos:
        src, dst = Path(r["src"]), Path(r["dst"])
        try:
            dst.parent.mkdir(parents=True, exist_ok=True)
            backup = ""
            if dst.exists():
                if p["on_exists"] != "overwrite":
                    res["failed"].append({**r, "why": "目标已存在，没覆盖"})
                    continue
                from .tools.builtin.fs import _backup
                backup = _backup(dst) or ""

            if op == "rename":
                src.rename(dst)
            elif op == "move":
                shutil.move(str(src), str(dst))
            else:
                shutil.copy2(src, dst)

            undo_rows.append({"op": op, "src": str(src), "dst": str(dst), "backup": backup,
                              # 复制出来的副本将来要删，得先记下它当时的样子，
                              # 免得把用户后来改动过的文件当垃圾清了
                              "mtime_ns": dst.stat().st_mtime_ns if op == "copy" else 0,
                              "size": dst.stat().st_size if op == "copy" else 0})
            res["done"].append(r)
        except Exception as e:                            # noqa: BLE001
            res["failed"].append({**r, "why": f"{type(e).__name__}: {e}"})

    if undo_rows:
        undo_file.write_text(json.dumps({
            "time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "op": op, "root": p["root"], "on_exists": p["on_exists"],
            "rows": undo_rows,
        }, ensure_ascii=False, indent=1), encoding="utf-8")
        res["undo"] = str(undo_file)
    res["secs"] = time.time() - t0
    return res


# ------------------------------------------------------------------ 退回来

def undo(path: str) -> dict:
    """照着清单原路退回。已经不在原位的、被改过的，都不硬退，一条条说明。

    清单本身是**我们自己的账**，固定躺在 data/logs，不在工作目录里；
    所以读它不能按「文件工具」的规矩卡越界，否则用户改了工作目录之后
    连自己刚动过的账都退不了。单条路径仍然过沙箱，越界的那条记下来不硬动。
    """
    lp = Path(str(path or "")).expanduser()
    d = log_dir()
    if not lp.is_absolute():
        lp = d / lp
    lp = lp.resolve()
    if d.resolve() not in lp.parents:
        lp = registry.resolve(str(path))                  # 不在这本账里，就得老实过闸
    if not lp.exists():
        raise ValueError(f"没有这份清单：{lp}")
    data = json.loads(lp.read_text(encoding="utf-8"))
    rows = list(data.get("rows") or [])
    out = {"restored": [], "failed": [], "kept": []}

    for r in reversed(rows):                              # 倒着退，后做先撤
        op = r["op"]
        try:
            src, dst = registry.resolve(r["src"]), registry.resolve(r["dst"])
        except PermissionError as e:
            out["kept"].append({**r, "why": f"这条现在碰不到（{e}）"})
            continue
        try:
            if op == "copy":
                # 复制出来的副本由我们删；但改过内容的不删，避免连用户的新编辑一起带走
                if not dst.exists():
                    out["kept"].append({**r, "why": "副本已经不在了"})
                    continue
                if (int(r.get("mtime_ns") or 0) and dst.stat().st_mtime_ns != int(r["mtime_ns"])) \
                        or (int(r.get("size") or 0) and dst.stat().st_size != int(r["size"])):
                    out["kept"].append({**r, "why": "副本被改过，没删"})
                    continue
                dst.unlink()
                out["restored"].append(r)
            else:
                if not dst.exists():
                    out["kept"].append({**r, "why": "动过的文件不在了，退不回去"})
                    continue
                if src.exists():
                    out["kept"].append({**r, "why": f"原来的位置又有东西了：{src}"})
                    continue
                src.parent.mkdir(parents=True, exist_ok=True)
                if op == "move":
                    shutil.move(str(dst), str(src))
                else:
                    dst.rename(src)
                out["restored"].append(r)
        except Exception as e:                            # noqa: BLE001
            out["failed"].append({**r, "why": f"{type(e).__name__}: {e}"})
    return out
