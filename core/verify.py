"""收尾自检：它说"做完了"，得拿得出证据。

「撞墙换手」管的是过程中不放弃；这里管结果不许说谎。
小模型最常见的假账不是编工具输出，而是**没核实就宣布完成**：
写文件写到了别的路径、写了一半、被覆盖、或者压根没写。

分工：
    能手核的（落盘类）→ 真的开局核：文件在不在、内容对不对、多少字
    手核不了的（run_shell / run_python 干了什么）→ 明说"没核"，不假装核过

只在**它准备收尾**时跑一次，不打扰正常干活。
"""

import os
from pathlib import Path

# 核不过时，最多把它叫回来补几次（每次都要花一步）
RETRY = 2

# 只核这几类"落了盘、且参数里能推出预期结果"的工具。
# 别的工具（run_shell / run_python / fs_batch）效果不透明，一律记为"没核"。
VERIFIABLE = ("write_file", "restore_file")

# 太大的文件不逐字比，只核存在和规模（避免把几 MB 读进内存）
BIG = 512 * 1024


def note(artifacts: list, name: str, args: dict) -> None:
    """记下一个成功的调用，等收尾时核。认不出来的工具直接忽略。"""
    if name not in VERIFIABLE:
        if name in ("run_shell", "run_python", "fs_batch"):
            artifacts.append({"tool": name, "path": "", "opaque": True})
        return
    if not args.get("path"):
        return
    artifacts.append({
        "tool": name,
        "path": args.get("path"),
        "content": args.get("content"),
        "batch": args.get("batch"),
    })


def _abs(path: str, work_dir: str) -> Path:
    p = Path(path)
    return p if p.is_absolute() else Path(work_dir) / p


def _first_line(text: str, limit: int = 30) -> str:
    for ln in (text or "").splitlines():
        if ln.strip():
            return ln.strip()[:limit]
    return "（空文件）"


def check(artifacts: list, work_dir: str) -> dict:
    """核一遍这轮的产物。

    返回 {"ok": bool, "lines": [...], "bad": [...], "opaque": int, "brief": str}
        lines  每一项给人看的结论（含证据）
        bad    没通过的那些（给模型看的）
        brief  一句话结论，挂在"结束 · ..."后面
    """
    lines, bad, opaque = [], [], 0
    # 同一个文件写了几次，按**最后一次**说（前面的都被后面覆盖了）
    last = {}

    for a in artifacts:
        if a.get("opaque"):
            opaque += 1
            continue
        path = a.get("path") or ""
        f = _abs(path, work_dir)
        last[str(f).lower()] = (f, a)

    for f, a in last.values():
        if not f.exists():
            msg = f"没找到 {f}（它说写了，但文件不在）"
            lines.append("✗ " + msg)
            bad.append(msg)
            continue

        if f.is_dir():
            msg = f"{f} 是目录，不是文件"
            lines.append("✗ " + msg)
            bad.append(msg)
            continue

        size = f.stat().st_size
        want = a.get("content")

        if a.get("tool") == "write_file" and isinstance(want, str):
            if size > BIG:
                lines.append(f"✓ {f.name} 在（{size} 字节，太大没逐字比）")
                continue
            try:
                got = f.read_text(encoding="utf-8", errors="replace")
            except OSError as e:
                msg = f"{f.name} 读不出来：{e}"
                lines.append("✗ " + msg)
                bad.append(msg)
                continue
            if got != want:
                msg = (f"{f.name} 内容对不上：它写的是 {len(want)} 字，"
                       f"盘上是 {len(got)} 字；盘上首行「{_first_line(got)}」")
                lines.append("✗ " + msg)
                bad.append(msg)
                continue
            lines.append(f"✓ {f.name} {len(got)} 字，首行「{_first_line(got)}」")
            continue

        # restore_file 之类：只核"在且不是空的"
        if size == 0:
            msg = f"{f.name} 是 0 字节（恢复了但内容空）"
            lines.append("✗ " + msg)
            bad.append(msg)
        else:
            try:
                head = f.read_text(encoding="utf-8", errors="replace")[:400]
            except OSError:
                head = ""
            lines.append(f"✓ {f.name} 在（{size} 字节，首行「{_first_line(head)}」）")

    if not lines and not opaque:
        brief = "这轮没有落盘产物"
    elif bad:
        brief = f"{len(bad)} 项没核过"
    else:
        brief = "；".join(x.lstrip("✓ ") for x in lines[:3])
    if opaque:
        brief += f"（另有 {opaque} 步跑命令，效果没法机核）" if brief else \
            f"{opaque} 步跑命令，效果没法机核"

    return {"ok": not bad, "lines": lines, "bad": bad,
            "opaque": opaque, "brief": brief}


def retry_text(v: dict) -> str:
    """核不过时回灌给模型的话：只说事实，不替它想办法。"""
    body = "\n".join("- " + b for b in v["bad"])
    return (
        "先别收尾：系统核了一遍这轮落盘的东西，对不上。\n"
        f"{body}\n"
        "去补：把文件写到它该在的地方、内容写对，再对我说完成。"
        "如果确实做不到，就照实说做不到，别把「应该成了」写成「已完成」。"
    )
