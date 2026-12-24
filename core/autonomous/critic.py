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

# 内容核对的体积上限：超过只核存在非空，不整文件读进内存（与 verify.BIG 同口径）
_BIG = 512 * 1024

# 二进制 / 打包产物后缀：不做文本片段核对（读出来是乱码），只核存在非空。
_BINARY_EXT = {
    ".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".tif", ".tiff",
    ".wav", ".mp3", ".m4a", ".flac", ".ogg", ".aac",
    ".mp4", ".mov", ".mkv", ".avi",
    ".exe", ".dll", ".zip", ".docx", ".xlsx", ".pdf", ".pptx", ".pptm",
}

# tests 判据的失败标记（小写匹配）。error 不单独列进去，避免正常输出里
# 出现 "error handling" 这类字样被误伤；真失败一般带 failed / traceback / 失败。
_FAIL_MARKS = ("failed", "failure", "traceback", "失败", "断言失败", "assertionerror")

# 空收集 / 没跑到任何测试的迹象：命令看似跑完，但根本没核验本轮产物。
_EMPTY_MARKS = (
    "collected 0", "no tests ran", "no tests collected",
    "error: no tests", "no module named",
)


def _is_empty_collection(out: str) -> bool:
    low = (out or "").lower()
    return any(m in low for m in _EMPTY_MARKS)


def _has_pass_mark(out: str) -> bool:
    text = out or ""
    low = text.lower()
    if "passed" in low or "通过" in text:
        return True
    # unittest 末尾一行就是 `OK`；单独看最后一行，避免正文里 "ok" 误判。
    lines = [ln.strip().lower() for ln in text.splitlines() if ln.strip()]
    return bool(lines) and lines[-1] == "ok"

# 判据类型
EXIT_CODE = "exit_code"
TESTS = "tests"
FILE = "file"
BUILD_EXE = "build_exe"

# 回炉失败类别（面向验收场景，不套工具失败的 param/permission 那一套）。
CAT_MISSING = "产物缺失"
CAT_TEST_FAIL = "测试失败"
CAT_CMD_ERR = "命令报错"
CAT_EXE_FAIL = "exe 起不来"
CAT_OTHER = "其他"

# 关键词 → 类别（小写子串；越具体越靠前，先命中先给）。
_CAT_RULES = [
    (CAT_MISSING, ("文件不存在", "文件为空", "找不到", "does not exist",
                   "file not found", "缺失", "空文件")),
    (CAT_TEST_FAIL, ("断言", "assertion", "failed", "traceback", "失败标记",
                     "测试", "passed", "未含期望字样")),
    (CAT_EXE_FAIL, ("冒烟", "exe", "启动", "可执行")),
    (CAT_CMD_ERR, ("退出码", "退出码非 0", "命令没跑起来", "起不来",
                   "命令不存在", "not recognized", "非零")),
]


def classify_fail(kind: str, bad: str, evidence: str = "") -> str:
    """按判据类型 + 坏项/证据关键词归成回炉失败类别。

    只归类不改写证据原文；认不出归「其他」。类别给回炉材料做方向提示，
    不影响判据判定与回炉主材料。
    """
    text = f"{bad or ''} {evidence or ''}".lower()
    if kind == BUILD_EXE:
        # exe 存在性问题归产物缺失，冒烟启动失败归 exe 起不来。
        if any(k in text for k in ("文件不存在", "文件为空", "缺失", "does not exist")):
            return CAT_MISSING
        return CAT_EXE_FAIL
    if kind == FILE:
        return CAT_MISSING
    if kind == TESTS:
        return CAT_TEST_FAIL
    if kind == EXIT_CODE:
        return CAT_CMD_ERR
    for cat, keys in _CAT_RULES:
        if any(k in text for k in keys):
            return cat
    return CAT_OTHER


def _tail(out: str, lines: int = EVIDENCE_LINES) -> str:
    parts = (out or "").splitlines()
    if len(parts) <= lines:
        return (out or "").strip()
    return "\n".join(parts[-lines:])


def _int(value, fallback: int) -> int:
    """超时取数：取不到 / 转不成整数回落默认；负数收口 ≥0，不把脏值抛穿。"""
    try:
        n = int(value)
    except (TypeError, ValueError):
        return fallback
    return n if n >= 0 else 0


def _exc_brief(e: Exception) -> str:
    """异常短摘：只存状态 / 一行短摘，不贴完整堆栈。"""
    return " ".join(str(e).splitlines())[:160]


def _norm_path(raw: str) -> str | None:
    """归一化产物路径到绝对路径串；空 / 越界 / 不可解析时返回 None。

    复用既有围栏与路径解析口径，不另造一套；产物集合比对用。
    """
    raw = (raw or "").strip()
    if not raw:
        return None
    try:
        p = registry.resolve(raw)
    except (PermissionError, OSError):
        return None
    return str(p)


def _artifact_set(artifacts: list[dict] | None) -> set[str]:
    """把任务账产物 dict 列表归一成绝对路径集合（跨轮合并结果）。"""
    out: set[str] = set()
    for a in (artifacts or []):
        if not isinstance(a, dict):
            continue
        np = _norm_path(a.get("path"))
        if np:
            out.add(np)
    return out


def _default_runner(cmd: str, cwd: str, timeout: int) -> dict:
    """默认执行通道：复用 shell 的一次性进程，不另起 subprocess。"""
    from ..tools.builtin import shell
    return shell.exec_once(cmd, cwd=cwd, timeout=timeout)


def _contains_patterns(acc: dict) -> tuple[list[str], str | None]:
    """归一化 file 判据的可选 `contains` 片段。

    返回 (patterns, bad_type)；bad_type 非空表示字段类型非法（供 validate 体检）。
    str → 单片段；list[str] → 多片段；其他类型记非法。缺省返回空列表。
    """
    raw = acc.get("contains")
    if raw is None:
        return [], None
    if isinstance(raw, str):
        return [raw] if raw.strip() else [], None
    if isinstance(raw, list):
        pats = [x for x in raw if isinstance(x, str) and x.strip()]
        if len(pats) != len(raw):
            return pats, "contains 列表须全为字符串"
        return pats, None
    return [], "contains 须为字符串或字符串列表"


def _check_file(acc: dict) -> tuple[bool, str]:
    raw = (acc.get("path") or "").strip()
    if not raw:
        return False, "file 判据缺 path"
    try:
        p = registry.resolve(raw)
        if not p.exists():
            return False, f"文件不存在：{p}"
        size = p.stat().st_size
        if p.is_file() and size == 0:
            return False, f"文件为空：{p}"
    except (PermissionError, OSError) as e:
        return False, f"文件检查异常：{_exc_brief(e)}"

    patterns, _bad = _contains_patterns(acc)
    if not patterns:
        return True, f"存在且非空：{p}（{size} 字节）"

    if p.suffix.lower() in _BINARY_EXT or size > _BIG:
        # 二进制 / 超大文件不做文本片段核对，维持存在非空口径，不翻否。
        return True, f"存在且非空：{p}（{size} 字节，二进制/超大文件只核存在非空）"
    try:
        body = p.read_text(encoding="utf-8", errors="replace")
    except OSError as e:
        return False, f"文件读不出来：{_exc_brief(e)}"
    miss = [x for x in patterns if x not in body]
    if miss:
        shown = [x if len(x) <= 24 else x[:24] + "…" for x in miss]
        return False, f"文件未含片段：{', '.join(shown)}"
    return True, f"存在且非空且含全部片段：{p}（{size} 字节）"


def _check_command(acc: dict, runner, work_dir: str = "") -> tuple[bool, str, str]:
    """跑命令类判据。返回 (ok, evidence, bad)。"""
    cmd = (acc.get("cmd") or "").strip()
    if not cmd:
        return False, "", "命令为空"
    cwd = (acc.get("cwd") or work_dir or "").strip()
    timeout = _int(acc.get("timeout"), 120)
    r = runner(cmd, cwd, timeout)  # 调用异常交由 evaluate 外层兜底归类
    if not isinstance(r, dict):
        return False, "", f"执行器返回结构异常：{type(r).__name__}"
    try:
        code = int(r.get("code", -1))
    except (TypeError, ValueError):
        code = -1
    out = r.get("out", "") or ""
    evidence = f"exit={code}\n{_tail(out)}"

    if code != 0:
        return False, evidence, f"退出码 {code}"

    kind = acc.get("kind")
    if kind == TESTS:
        if _is_empty_collection(out):
            return False, evidence, "没收集到任何测试（命令没验到本轮产物）"
        if not _has_pass_mark(out):
            return False, evidence, "退出码 0 但输出未见通过标记，无法确认测试跑绿"
        low = out.lower()
        hit = [m for m in _FAIL_MARKS if m in low]
        if hit:
            return False, evidence, f"输出含失败标记：{', '.join(hit)}"
        expect = (acc.get("expect") or "").strip()
        if expect and expect.lower() not in low:
            return False, evidence, f"输出未含期望字样：{expect}"

    return True, evidence, ""


def _check_build_exe(acc: dict, runner, work_dir: str = "") -> tuple[bool, str, str]:
    """打包产物验收：exe 存在非空；可选跑一条冒烟命令验证 exe 真能启动。"""
    path = (acc.get("path") or "").strip()
    if not path:
        return False, "", "build_exe 判据缺 path（exe 路径）"

    ok, msg = _check_file(acc)
    if not ok:
        return False, msg, msg
    evidence = msg

    smoke = (acc.get("smoke") or "").strip()
    if not smoke:
        return True, evidence, ""

    cwd = (acc.get("cwd") or work_dir or "").strip()
    timeout = _int(acc.get("timeout"), 60)
    r = runner(smoke, cwd, timeout)  # 调用异常交由 evaluate 外层兜底归类
    if not isinstance(r, dict):
        return False, evidence, f"执行器返回结构异常：{type(r).__name__}"
    try:
        code = int(r.get("code", -1))
    except (TypeError, ValueError):
        code = -1
    out = r.get("out", "") or ""
    evidence += f"\n冒烟 exit={code}\n{_tail(out)}"
    if code != 0:
        return False, evidence, f"exe 冒烟退出码 {code}"
    expect = (acc.get("expect") or "").strip()
    if expect and expect.lower() not in out.lower():
        return False, evidence, f"冒烟输出未含期望字样：{expect}"
    return True, evidence, ""


VALID_KINDS = {EXIT_CODE, TESTS, FILE, BUILD_EXE}


def validate(acceptance: list[dict]) -> dict:
    """执行前体检：判据类型合法、必填字段齐、超时合理。不跑命令、不动文件。

    返回 `{valid, issues}`；issues 每条 `{index, kind, msg}`。规划确认前先过一遍，
    把不可执行的判据提前点出来，而不是等到执行轮验收挂掉才发现。
    """
    issues: list[dict] = []
    for i, acc in enumerate(acceptance or []):
        if not isinstance(acc, dict):
            issues.append({"index": i, "kind": type(acc).__name__,
                           "msg": "判据条目格式非法，已跳过"})
            continue
        kind = str(acc.get("kind") or "").strip()
        if kind not in VALID_KINDS:
            issues.append({"index": i, "kind": kind,
                           "msg": f"未知判据类型：{kind or '（空）'}"})
            continue
        if kind in (EXIT_CODE, TESTS):
            if not str(acc.get("cmd") or "").strip():
                issues.append({"index": i, "kind": kind, "msg": "命令类判据缺 cmd"})
        if kind in (FILE, BUILD_EXE):
            if not str(acc.get("path") or "").strip():
                issues.append({"index": i, "kind": kind, "msg": f"{kind} 判据缺 path"})
        if kind == FILE:
            _pats, cbad = _contains_patterns(acc)
            if cbad:
                issues.append({"index": i, "kind": kind, "msg": cbad})
        timeout = acc.get("timeout")
        if timeout is not None:
            try:
                t = int(timeout)
                if t <= 0:
                    issues.append({"index": i, "kind": kind,
                                   "msg": f"timeout 必须大于 0：{timeout}"})
            except (TypeError, ValueError):
                issues.append({"index": i, "kind": kind,
                               "msg": f"timeout 不是数字：{timeout}"})
    return {"valid": not issues, "issues": issues}


def evaluate(acceptance: list[dict], runner=None, artifacts=None,
             work_dir: str = "") -> dict:
    """跑全部判据。返回 `{ok, results, bad, evidence}`。

    runner 可注入（测试用假执行器）；默认走 shell.exec_once。
    artifacts 为任务账产物 dict 列表（跨轮合并结果）：file/build_exe 判据路径
    不在产物清单时，证据追加脱钩提示——先提示不翻否（产物漏登记是已知薄弱点）。
    work_dir 为本轮隔离目录：命令类判据 cwd 缺省时回落这里，避免扫到工作目录根
    的历史测试。`artifacts=None` 时行为与旧版一致。
    """
    runner = runner or _default_runner
    art_set = _artifact_set(artifacts) if artifacts is not None else None
    work_dir = (work_dir or "").strip()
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
        kind = acc.get("kind") if isinstance(acc, dict) else None
        note = acc.get("note") or "" if isinstance(acc, dict) else ""
        try:
            if kind == FILE:
                ok, msg = _check_file(acc)
                evidence = msg
                b = "" if ok else msg
            elif kind == BUILD_EXE:
                ok, evidence, b = _check_build_exe(acc, runner, work_dir)
            elif kind is None:
                # 非 dict 条目：跳过可见，不静默吞（P1-2）。
                ok = False
                evidence = "验收条目格式非法，已跳过"
                b = evidence
            else:
                ok, evidence, b = _check_command(acc, runner, work_dir)
        except Exception as e:                    # noqa: BLE001
            # 单条判据执行异常：记未过 + 可见证据 + 归类标签，继续后续判据；
            # 不打断整轮验收、不一路撞到 advance 兜底落 FAILED。
            brief = _exc_brief(e)
            cat = classify_fail(kind or "", brief, "")
            ok = False
            evidence = f"验收执行异常：{brief}"
            b = f"【{cat}】{brief}"
            results.append({"index": i, "kind": kind, "ok": ok,
                            "evidence": evidence, "bad": b, "note": note})
            bad.append(f"#{i + 1} [{kind or CAT_OTHER}] {b or note}")
            continue

        # 文件 / exe 类判据挂钩本轮产物：路径不在清单里追加脱钩提示。
        # 只提示、不翻否；命令类判据（exit_code/tests）不挂钩。
        if art_set is not None and kind in (FILE, BUILD_EXE):
            np = _norm_path(acc.get("path"))
            if np and np not in art_set:
                hint = "未列入本轮产物清单，请确认是否本次交付"
                evidence = f"{evidence}\n{hint}" if evidence else hint
                # 已未过的坏项补一句脱钩提示；已通过的不在 bad 里复述。
                if not ok:
                    b = f"{b}；{hint}" if b else hint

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
