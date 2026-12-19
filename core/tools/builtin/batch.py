"""批量跑流程：一条流程 × 一份参数表。

单跑一条流程已经在 flow 组里了。这个工具补的是「一批」：
把「把这个目录里 30 个文件各另存一份」这种活，变成一次调用 + 一张账。
"""
from __future__ import annotations

from ... import batch as batch_mod
from ..registry import tool


@tool(
    "flow_batch",
    "让一条流程对着「一批东西」各跑一遍：一批文件、一个清单里的每一行、或者你直接列的清单。"
    "每条的成败单独记，一条挂了不影响后面的（除非你要它停）；跑完给一张账，写明哪几条败了、败在哪。"
    "**第一次用先 dry_run=true 看看会跑哪些**，再真跑。",
    {
        "type": "object",
        "properties": {
            "flow": {"type": "string", "description": "要跑的流程名（flow_list 里有的）"},
            "from_dir": {"type": "string",
                         "description": "从哪个目录取清单，比如「D:\\照片」。每条会拿到 "
                                        "{{file}} {{name}} {{stem}} {{ext}} {{dir}}"},
            "pattern": {"type": "string",
                        "description": "配合 from_dir：`*.txt`，多个用逗号隔开，默认全部文件"},
            "recursive": {"type": "boolean", "description": "子目录要不要一起算，默认不要"},
            "from_file": {"type": "string",
                          "description": "从清单文件取，每行一条（空行和 # 开头的跳过），"
                                         "每行拿到 {{value}}"},
            "items": {"type": "array",
                      "description": "直接给清单，每项是一个对象，键名就是变量名",
                      "items": {"type": "object", "additionalProperties": True}},
            "limit": {"type": "integer",
                      "description": "只跑前几条（试水用），0 或不填就是全跑"},
            "on_fail": {"type": "string",
                        "enum": ["continue", "stop"],
                        "description": "一条失败后怎么办：continue 接着跑（默认），stop 立刻停"},
            "gap": {"type": "number", "description": "每条之间停几秒，默认 0.3"},
            "dry_run": {"type": "boolean",
                        "description": "只列会跑哪些，不真跑。第一次务必先来这个"},
        },
        "required": ["flow"],
    },
    group="flow",
    mode="write",
)
def flow_batch(flow: str, items=None, from_dir: str = "", pattern: str = "*",
               recursive: bool = False, from_file: str = "", limit: int = 0,
               on_fail: str = "continue", gap: float = 0.3,
               dry_run: bool = False) -> str:
    name = str(flow or "").strip()
    if not name:
        return "得给流程名。不知道有哪些就调 flow_list。"

    try:
        res = batch_mod.run(name, items=items, from_dir=from_dir, pattern=pattern,
                            recursive=bool(recursive), from_file=from_file,
                            limit=int(limit or 0), on_fail=on_fail,
                            gap=float(gap if gap is not None else 0.3),
                            dry_run=bool(dry_run))
    except ValueError as e:
        return str(e)
    except Exception as e:                                # noqa: BLE001
        return f"批量没跑起来：{type(e).__name__}: {e}"

    if not res["rows"]:
        return f"按你给的条件一条都没挑出来（流程「{name}」一步没跑）。"

    if res.get("dry_run"):
        lines = [f"干跑：一共 {res['total']} 条，一步没执行。前几条长这样："]
        for r in res["rows"][:8]:
            v = "，".join(f"{k}={val}" for k, val in r["vars"].items()
                         if k not in ("i", "n", "total"))
            lines.append(f"  {r['i']}. {v[:150]}")
        if res["total"] > 8:
            lines.append(f"  …… 还有 {res['total'] - 8} 条")
        lines.append(f"确认没问题就去掉 dry_run 再跑。")
        return "\n".join(lines)

    head = (f"批量跑「{name}」：共 {res['total']} 条，成 {res['ok']}，败 {res['fail']}"
            + (f"，跳过 {res['skipped']}" if res["skipped"] else "")
            + f"，用时 {res.get('secs', 0):.0f} 秒")
    if res["stopped"]:
        head += "（按你说的，出第一处失败就停了）"

    lines = [head]
    show = res["rows"][:10]
    for r in show:
        mark = "✓" if r["ok"] else "✗"
        v = "，".join(f"{k}={val}" for k, val in r["vars"].items()
                     if k not in ("i", "n", "total"))
        lines.append(f"  {r['i']}. {mark} {r['secs']:.1f}s  {v[:80]}")
        if not r["ok"]:
            lines.append(f"       ↳ {r['say']}")
    if len(res["rows"]) > len(show):
        lines.append(f"  …… 还有 {len(res['rows']) - len(show)} 条，明细在账本里")

    bad = [r for r in res["rows"] if not r["ok"]]
    if bad and len(bad) <= 5:
        lines.append("失败清单：")
        for r in bad:
            v = "，".join(f"{k}={val}" for k, val in r["vars"].items()
                         if k not in ("i", "n", "total"))
            lines.append(f"  · 第 {r['i']} 条（{v[:60]}）：{r['say'][:100]}")
    elif bad:
        lines.append(f"失败 {len(bad)} 条，完整原因看账本（前 10 条已列在上面）。")

    lines.append(f"账本：{res['log']}")
    return "\n".join(lines)
