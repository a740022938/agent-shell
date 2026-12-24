"""跨轮护栏：自治任务跑久了最容易烧穿的几件事，这里统一拦。

护判决不靠模型自觉——每轮结束由 runtime 把状态账喂进来，Guard 按硬数值判：
  timeout  总时长超了
  budget   累计 token 超了（0 = 不判预算，由上层按上下文自动给值）
  steps    跨轮累计工具步数超全局上限（0 = 不判总步数）
  rework   回炉次数超了
  stuck    同一动作 + 同一报错连续 N 次，判死循环
  empty    连续几轮空回（没正文也没工具调用）
  stall    连续几轮没有落新产物（有正文 / 有动作但原地打转，0 = 不判）

触顶一律停并交代卡点，不硬烧、不静默换路子。
"""
from __future__ import annotations

import time

TIMEOUT = "timeout"
BUDGET = "budget"
STEPS = "steps"
REWORK = "rework"
STUCK = "stuck"
EMPTY = "empty"
STALL = "stall"

# 与 config.autonomous 对齐的起步值；上层可注入自己的 limits 覆盖。
DEFAULTS = {
    "max_seconds": 7200,
    "max_tokens": 0,
    "max_total_steps": 0,
    "max_rework": 5,
    "max_stuck": 3,
    "max_empty": 2,
    "max_stall": 3,
}


class Guard:
    def __init__(self, limits: dict = None):
        self.limits = {**DEFAULTS, **(limits or {})}

    @staticmethod
    def _int(value, fallback: int) -> int:
        """阈值取数：取不到 / 转不成整数回落默认；负数收口 ≥0，不把脏值抛穿。"""
        try:
            n = int(value)
        except (TypeError, ValueError):
            return fallback
        return n if n >= 0 else 0

    # ── 记账 ──

    def record_usage(self, task: dict, total: int) -> None:
        g = task.setdefault("guard", {})
        g["usage_total"] = int(g.get("usage_total", 0)) + int(total or 0)

    def record_steps(self, task: dict, steps: int) -> None:
        """跨轮累计工具步数。与单轮步长（agent.cfg.max_steps）不同口径：
        这是整个任务从头到尾的总步数，供全局步数上限判决。"""
        g = task.setdefault("guard", {})
        g["steps_total"] = int(g.get("steps_total", 0)) + int(steps or 0)

    def note_stall(self, task: dict, has_progress: bool) -> None:
        """记本轮是否有新进展。

        有新产物（或仍有正文交代）→ 连续无进展计数清零；
        既无新产物也无正文 → 连续无进展累加，供 stall 判决。与 empty 的区别：
        empty 是真空回（无正文也无工具调用），stall 是有动作 / 有正文但没落新文件。
        """
        g = task.setdefault("guard", {})
        g["stall_rounds"] = 0 if has_progress else int(g.get("stall_rounds", 0)) + 1

    def note_action(self, task: dict, key: str) -> None:
        """记一个动作指纹。key 是「命令 / 工具 + 关键报错」的归一化串。

        同一指纹连续出现 → 死循环计数累加；换了动作 → 计数归零。
        空 key（本轮无工具调用、无失败条目）不臆造死循环，计数保持不涨。
        """
        g = task.setdefault("guard", {})
        if not key:
            g["stuck_key"] = ""
            g["stuck_count"] = 0
            return
        if key == g.get("stuck_key"):
            g["stuck_count"] = int(g.get("stuck_count", 0)) + 1
        else:
            g["stuck_key"] = key
            g["stuck_count"] = 1

    def note_empty(self, task: dict) -> None:
        g = task.setdefault("guard", {})
        g["empty_rounds"] = int(g.get("empty_rounds", 0)) + 1

    def note_progress(self, task: dict) -> None:
        """这一轮有实际产出 / 有动作：空回计数清零（死循环指纹另算）。"""
        g = task.setdefault("guard", {})
        g["empty_rounds"] = 0

    # ── 判决 ──

    def check(self, task: dict, now: float = None) -> tuple[bool, str, str]:
        """返回 (ok, reason, kind)。ok=False 时按命中的第一条返回。"""
        g = task.get("guard") or {}
        lim = self.limits
        now = now if now is not None else time.time()

        max_seconds = self._int(lim.get("max_seconds"), DEFAULTS["max_seconds"])
        if max_seconds and now - float(g.get("started", now)) > max_seconds:
            return False, f"已跑 {now - g['started']:.0f}s，超过总时长上限 {max_seconds}s", TIMEOUT

        max_tokens = self._int(lim.get("max_tokens"), DEFAULTS["max_tokens"])
        if max_tokens and int(g.get("usage_total", 0)) > max_tokens:
            return False, f"累计用量 {g['usage_total']} 超预算 {max_tokens}", BUDGET

        max_total_steps = self._int(lim.get("max_total_steps"), DEFAULTS["max_total_steps"])
        if max_total_steps and int(g.get("steps_total", 0)) >= max_total_steps:
            return False, f"累计工具步数 {g['steps_total']} 超全局上限 {max_total_steps}", STEPS

        if int(task.get("rework", 0)) >= self._int(lim.get("max_rework"), DEFAULTS["max_rework"]):
            return False, f"已回炉 {task['rework']} 次，触顶", REWORK

        if int(g.get("stuck_count", 0)) >= self._int(lim.get("max_stuck"), DEFAULTS["max_stuck"]):
            return False, "同一动作 + 同一报错反复出现，判为死循环", STUCK

        if int(g.get("empty_rounds", 0)) >= self._int(lim.get("max_empty"), DEFAULTS["max_empty"]):
            return False, "连续多轮无正文也无工具调用，卡死", EMPTY

        max_stall = self._int(lim.get("max_stall"), DEFAULTS["max_stall"])
        if max_stall and int(g.get("stall_rounds", 0)) >= max_stall:
            return False, "连续多轮没落新产物，原地打转", STALL

        return True, "", ""
