"""执行级验收：不靠模型说「写完了」，用可执行判据硬核。

支持三类判据（`acceptance` 列表里每条 `{kind, ...}`）：
  exit_code  跑一条命令，退出码 0 即过
  tests      跑一条命令，退出码 0 且输出不含失败标记；`expect` 还要求含某字样
  file       产物路径在围栏内、存在、非空

每条判据都留尾部证据（报错原样带回，不许抹）。整体 `ok` 当且仅当全部通过。
验收标准在规划阶段由模型建议、用户确认一次后才进来；回炉沿用同一套，不放宽。
"""
from __future__ import annotations

from pathlib import Path

from ..tools import registry

EVIDENCE_LINES = 30

# tests 判据的失败标记（小写匹配）。error 不单独列进去，避免正常输出里
# 出现 "error handling" 这类字样被误伤；真失败一般带 failed / traceback / 失败。
_FAIL_MARKS = ("failed", "failure", "traceback", "失败", "断言失败", "assertionerror")

# 判据类型
EXIT_CODE = "exit_code"
TESTS = "tests"
FILE = "file"


def _tail(out: str, lines: int = EVIDENCE_LINES) -> str:
    parts = (out or "").splitlines()
    if len(parts) <= lines:
        return (out or "").strip()
    return "\n".join(parts[-lines:])


def _default_runner(cmd: str, cwd: str, timeout: int) -> dict:
    """默认执行通道：复用 shell 的一次性进程，不另起 subprocess。"""
    from ..tools.builtin import shell
    return shell.exec_once(cmd, cwd=cwd, timeout=timeout)


def _check_file(acc: dict) -> tuple[bool, str]:
    raw = (acc.get("path") or "").strip()
    if not raw:
        return False, "file 判据缺 path"
    try:
        p = registry.resolve(raw)
    except PermissionError as e:
        return False, str(e)
    if not p.exists():
        return False, f"文件不存在：{p}"
    if p.is_file() and p.stat().st_size == 0:
        return False, f"文件为空：{p}"
    return True, f"存在且非空：{p}"


def _check_command(acc: dict, runner) -> tuple[bool, str, str]:
    """跑命令类判据。返回 (ok, evidence, bad)。"""
    cmd = (acc.get("cmd") or "").strip()
    if not cmd:
        return False, "", "命令为空"
    cwd = (acc.get("cwd") or "").strip()
    timeout = int(acc.get("timeout") or 120)
    try:
        r = runner(cmd, cwd, timeout)
    except Exception as e:                    # noqa: BLE001
        return False, "", f"验收命令没跑起来：{e}"

    code = int(r.get("code", -1))
    out = r.get("out", "") or ""
    evidence = f"exit={code}\n{_tail(out)}"

    if code != 0:
        return False, evidence, f"退出码 {code}"

    kind = acc.get("kind")
    if kind == TESTS:
        low = out.lower()
        hit = [m for m in _FAIL_MARKS if m in low]
        if hit:
            return False, evidence, f"输出含失败标记：{', '.join(hit)}"
        expect = (acc.get("expect") or "").strip()
        if expect and expect.lower() not in low:
            return False, evidence, f"输出未含期望字样：{expect}"

    return True, evidence, ""


def evaluate(acceptance: list[dict], runner=None) -> dict:
    """跑全部判据。返回 `{ok, results, bad, evidence}`。

    runner 可注入（测试用假执行器）；默认走 shell.exec_once。
    """
    runner = runner or _default_runner
    results: list[dict] = []
    bad: list[str] = []

    if not acceptance:
        return {
            "ok": False,
            "results": [],
            "bad": ["无可执行验收判据，不能判完成"],
            "evidence": [],
        }

    for i, acc in enumerate(acceptance):
        kind = acc.get("kind")
        note = acc.get("note") or ""
        if kind == FILE:
            ok, msg = _check_file(acc)
            evidence = msg
            b = "" if ok else msg
        else:
            ok, evidence, b = _check_command(acc, runner)
        item = {"index": i, "kind": kind, "ok": ok,
                "evidence": evidence, "bad": b, "note": note}
        results.append(item)
        if not ok:
            bad.append(f"#{i + 1} [{kind}] {b or note}")

    return {
        "ok": all(r["ok"] for r in results),
        "results": results,
        "bad": bad,
        "evidence": [r for r in results if r["evidence"]],
    }
