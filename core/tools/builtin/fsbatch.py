"""批量整理文件：一批文件的改名 / 搬移 / 复制。

工具层只负责两件事：把计划说成人话、把参数转成内核调用。
真正动磁盘的判断全在 core/fsbatch.py 里——那里有「默认不动」和「动前记账」两条。
"""
from __future__ import annotations

import os
from pathlib import Path

from ... import config, artifacts, fsbatch
from ..registry import tool


def _state_mark(state: str) -> str:
    return {"ok": "✓", "conflict": "!", "same": "=", "bad": "✗"}.get(state, "?")


def _line(r: dict, base: str = "") -> str:
    """一行「原名 → 新名」。base 给了就显示相对它的路径——
    宁可长一点，也不能把「其实搬进子目录了」写成「原地改名」。"""
    src_n = os.path.basename(r["src"])
    mark = _state_mark(r["state"])
    if not r["dst"]:
        s = f"{r['i']}. {mark} {src_n} → （没定目标）"
    else:
        d = r["dst"]
        if base:
            try:
                d = os.path.relpath(d, base)
            except ValueError:                        # 跨盘，退回全路径
                pass
        s = f"{r['i']}. {mark} {src_n} → {d}"
    if r.get("note"):
        s += f"   （{r['note']}）"
    return s


@tool(
    "fs_batch",
    "批量整理一批文件：统一改名、按日期搬到别的目录、或者复制一份出去。"
    "**默认只出计划不动文件**，看清楚了再给 apply=true 才真动；动完会给一份能原路退回去的清单。"
    "模板里能用：{name} 原名、{stem} 去后缀、{ext} 后缀、{i} 第几个、{i:03} 补零、"
    "{mtime:%Y-%m} 修改年月、{parent} 上级目录名。",
    {
        "type": "object",
        "properties": {
            "op": {"type": "string", "enum": ["rename", "move", "copy"],
                   "description": "rename 原地改名 / move 搬到 to_dir / copy 复制到 to_dir"},
            "from_dir": {"type": "string", "description": "从哪个目录取文件，默认工作目录"},
            "pattern": {"type": "string",
                        "description": "挑哪些文件，`*.jpg` 这样；多个用逗号隔开，默认全部"},
            "recursive": {"type": "boolean", "description": "子目录一起算，默认不算"},
            "limit": {"type": "integer", "description": "只处理前几个（试水用），0 是全做"},
            "to": {"type": "string",
                   "description": "新名字模板。rename 必填，比如 `照片_{i:03}{ext}`；"
                                  "move/copy 可不填（保留原名）"},
            "to_dir": {"type": "string", "description": "move / copy 的目标目录"},
            "on_exists": {"type": "string", "enum": ["skip", "rename", "overwrite"],
                          "description": "目标同名怎么办：skip 跳过（默认，最安全）/ "
                                         "rename 自动叫 xxx(2) / overwrite 覆盖（会先备份目标）"},
            "apply": {"type": "boolean",
                      "description": "false（默认）只出计划；true 才真动文件"},
            "undo": {"type": "string",
                     "description": "给一份之前动完的清单路径，原路退回去。"
                                    "给了它就不用管别的参数"},
        },
        "required": [],
    },
    group="fs",
    mode="write",
)
def fs_batch(op: str = "rename", from_dir: str = ".", pattern: str = "*",
             recursive: bool = False, limit: int = 0, to: str = "", to_dir: str = "",
             on_exists: str = "skip", apply: bool = False, undo: str = "") -> str:
    import os

    # 回退优先：给了清单就别管别的
    if str(undo or "").strip():
        try:
            res = fsbatch.undo(undo)
        except ValueError as e:
            return str(e)
        except Exception as e:                            # noqa: BLE001
            return f"退不回去：{type(e).__name__}: {e}"

        lines = [f"按清单退回：退回去 {len(res['restored'])} 条，"
                 f"没退 {len(res['kept'])} 条，出错 {len(res['failed'])} 条"]
        for r in res["restored"][:10]:
            try:
                was = os.path.relpath(r["dst"], os.path.dirname(r["src"]))
            except ValueError:
                was = r["dst"]
            lines.append(f"  ✓ {was} → {os.path.basename(r['src'])}")
        if len(res["restored"]) > 10:
            lines.append(f"  …… 还有 {len(res['restored']) - 10} 条")
        for r in res["kept"][:5]:
            lines.append(f"  · 没退：{os.path.basename(r['dst'])} —— {r['why']}")
        for r in res["failed"][:5]:
            lines.append(f"  ✗ 出错：{os.path.basename(r['dst'])} —— {r['why']}")
        if res["kept"] or res["failed"]:
            lines.append("没退的那些都还在原地，需要的话手动看一眼。")
        return "\n".join(lines)

    try:
        p = fsbatch.plan(op=op, from_dir=from_dir, pattern=pattern, recursive=recursive,
                         limit=limit, to=to, to_dir=to_dir, on_exists=on_exists)
    except ValueError as e:
        return str(e)
    except PermissionError as e:
        return str(e)
    except Exception as e:                                # noqa: BLE001
        return f"计划没做出来：{type(e).__name__}: {e}"

    rows = p["rows"]
    if not rows:
        return f"按你给的条件（{p['root']} 里 {pattern}）一个文件都没挑出来，什么都没做。"

    ok = [r for r in rows if r["state"] == "ok"]
    bad = [r for r in rows if r["state"] == "bad"]
    conflict = [r for r in rows if r["state"] == "conflict"]
    same = [r for r in rows if r["state"] == "same"]

    # ---------- 只出计划
    base = p["to_dir"] or ""
    if not apply:
        head = f"计划：{p['op']}，{p['root']} 里挑出 {p['total']} 个文件，能动的 {len(ok)} 个"
        if base:
            head += f"\n目标目录：{base}"
        lines = [head]
        for r in rows[:12]:
            lines.append("  " + _line(r, base))
        if len(rows) > 12:
            lines.append(f"  …… 还有 {len(rows) - 12} 个，真动了会给完整账")
        if conflict:
            lines.append(f"  ! {len(conflict)} 个目标已存在，按 on_exists={p['on_exists']} 处理")
        if same:
            lines.append(f"  = {len(same)} 个改了等于没改")
        if bad:
            lines.append(f"  ✗ {len(bad)} 个做不了（名字非法或模板写错），真动时会跳过")
        lines.append("")
        lines.append("这一步一个文件都没动。看计划没问题，就再调一次带 apply=true。")
        return "\n".join(lines)

    # ---------- 真动
    if not ok:
        why = bad[0]["note"] if bad else "没有一条能动的"
        return f"一条都动不了：{why}\n（计划里有 {len(rows)} 个文件，状态都不是 ok）"

    res = fsbatch.run(p)
    head = (f"动了：{p['op']}，成 {len(res['done'])} 条，败 {len(res['failed'])} 条"
            + (f"，没动 {len(res['skipped'])} 条" if res["skipped"] else "")
            + f"，用时 {res.get('secs', 0):.1f} 秒")
    lines = [head]
    if base:
        lines.append(f"目标目录：{base}")
    for r in res["done"][:10]:
        lines.append("  ✓ " + _line(r, base).split("✓ ", 1)[-1])
    if len(res["done"]) > 10:
        lines.append(f"  …… 还有 {len(res['done']) - 10} 条")

    if res["failed"]:
        lines.append("没做成的：")
        for r in res["failed"][:5]:
            lines.append(f"  ✗ {os.path.basename(r['src'])}：{r.get('why', '')}")
        if len(res["failed"]) > 5:
            lines.append(f"  …… 还有 {len(res['failed']) - 5} 条")

    if res["skipped"]:
        kinds = {}
        for r in res["skipped"]:
            kinds[r["state"]] = kinds.get(r["state"], 0) + 1
        detail = "、".join(f"{k} {v} 个" for k, v in kinds.items())
        lines.append(f"没动 {len(res['skipped'])} 个（{detail}），原因在计划里逐条写着。")

    if res["undo"]:
        lines.append(f"退回清单：{res['undo']}")
        lines.append(f"（不满意就调 fs_batch(undo=\"{res['undo']}\") 原路退回）")

    # 落进本场产物目录的图片，补一行机器标记：内核的 marked 通道会把它记成
    # 一张可预览的图卡（进产物账、随会话落盘）。批量归档进工作目录/下载夹的
    # 普通文件不在此列，不会被误标成产物。
    art_root = (Path(config.DATA_DIR) / artifacts.ROOT_NAME).resolve()
    for r in res["done"]:
        try:
            rp = Path(r["dst"]).resolve()
            rp.relative_to(art_root)
        except (ValueError, OSError):
            continue
        if rp.suffix.lower() in artifacts.IMAGE and rp.is_file():
            lines.append(f"{artifacts.MARK}{rp}")

    return "\n".join(lines)
