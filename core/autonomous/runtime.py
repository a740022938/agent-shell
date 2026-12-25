"""自治运行时：状态机 + 反复唤起 Agent + 事件上抛。

在现有单轮聊天循环**之外**加一层自治外壳：`Agent.run()` 内核不动，普通聊天照旧。
Runtime 只负责：推状态、把回炉材料喂回去、调验收、过护栏、把事件抛给界面。

状态流转（见 task.py）：
  PLANNING → AWAITING → RUNNING → CHECKING →（REWORK → RUNNING）/ DONE
  旁路：BLOCKED / STOPPED / FAILED

`advance()` 推一步，由调用方（worker 线程）循环调用；轮间停顿由上层按
`pause_seconds` 安排，内核不自己 sleep。
"""
from __future__ import annotations

import re
import shutil
import time
from pathlib import Path

from .. import config, events, memory, projects
from ..tools import registry as treg
from . import critic, guard, task as taskmod
from .guard import Guard

# 规划轮只给只读工具。下列 read 档工具会挂起等人 / 写记忆 / 改计划面板 /
# 动态挂组，规划轮一并不给——尤其 enable_group 是放开写工具的口子，不能留。
_PLAN_READ_EXCLUDE = {"ask_user", "remember", "update_plan", "enable_group"}

# 计划步骤开放态：验收通过收口时兜底收成 done；skip 跳过项不在内，原样保留。
_PLAN_OPEN = {"todo", "doing", ""}


def _plan_tool_allow() -> set[str]:
    """规划轮可见的工具白名单：只读、非副作用/非挂起类。"""
    return {t.name for t in treg.REGISTRY.values()
            if t.mode == "read" and t.name not in _PLAN_READ_EXCLUDE}

# 规划轮给模型的提示：要它围绕目标出计划，并建议可执行的验收方式。
_PLAN_PROMPT = (
    "这是一个需要你独立完成的自治长任务。\n"
    "目标：{goal}\n"
    "本轮专用工作目录：{workdir}（本轮所有产物、代码和自检测试都只落这个目录，"
    "不要写到别处，也不要引用别的任务留下的旧文件）。\n"
    "请只输出编号步骤条目（第一步做什么、第二步做什么）；不要写开场白、"
    "结束语或额外总结句。列完步骤后，另起一行用一两句话说明「怎样算做成」"
    "（比如跑哪条命令、看什么输出、落哪个文件）；这句验收说明不要编号、"
    "不要写成第几步，单独放在步骤清单之后。\n"
    "如果需要自检测试，为本轮产物单独写一份专属 `test_*.py` 放进专用目录，"
    "验收命令只跑这份本轮测试，不复用别处的历史测试。不要现在就动手改，先把计划说清楚。"
)

# 计划行里要剥掉的非步骤内容：Markdown 表格、分隔线、验收描述句。
_PLAN_SKIP_PREFIXES = ("怎样算做成", "完成标准", "验收标准")
_TABLE_SEP = re.compile(r"^\|?[\s:|-]+\|?$")
_HR = re.compile(r"^([-*_])\1{2,}$")
# 行首 Markdown 装饰：标题/引用/列表符/序号/加粗斜体星号下划线反引号波浪线。
_LEAD_DECOR = re.compile(r"^[\s#>*+\-`~_]*(?:\d+[.)、])?[\s*_~`]*")

# 引导句 / 收尾总结句：不是可执行步骤，规划回复里常混在步骤前后。
# 只剥强模式（特定开头/结尾的判断句），祈使动词开头的真步骤不动。
_LEAD_IN_RE = re.compile(
    r"^\s*(下面是|以下是|完成这个|这个任务|该任务|为完成|目标|计划|步骤|方案|安排|"
    r"我将|我们将|可以|这是|这是一份).{0,24}"
    r"(计划|步骤|方案|安排|部分|如下|计划如下|步骤如下)[:：]\s*$")
_TAIL_RE = re.compile(
    r"^\s*(以上|按照以上|按以上|综上|按此|按照此|按照这个|按这个|这个计划|本计划|"
    r"整个计划|整体计划|计划)"
    r".{0,30}(即可|就能|就可以|即可完成|就能完成|即可交付|就能交付|达成目标|完成目标|"
    r"完成任务|达成|做完|收尾)")


def _bare(t: str) -> str:
    """剥掉行首装饰后做关键词匹配用的裸文本（不改变落账原文形态）。"""
    return _LEAD_DECOR.sub("", t).strip().strip("*_~`").strip()


def clean_plan(text: str) -> list[str]:
    """把规划轮回复剥成纯步骤条目：去掉表格行、分隔线、验收描述句。

    只做确定性规则过滤，不靠模型自觉；全被剥光时兜底保留首行，避免计划空账。
    """
    out: list[str] = []
    for raw in (text or "").splitlines():
        t = raw.strip()
        if not t:
            continue
        if t.startswith("|"):                    # Markdown 表格行（表头/分隔/内容）
            continue
        if _TABLE_SEP.match(t) or _HR.match(t):   # 纯分隔线
            continue
        bare = _bare(t)
        if bare.startswith(_PLAN_SKIP_PREFIXES):  # 验收描述，不算步骤
            continue
        if _LEAD_IN_RE.match(bare) or _TAIL_RE.match(bare):  # 引导句/收尾总结
            continue
        out.append(t)
    if not out and text.strip():
        out.append(text.strip().splitlines()[0].strip())
    return out


# STUCK 指纹：去路径 / 数字 / 多余空白后压成短关键词，避免同样的报错因
# 绝对路径、行号、计数不同而判成两个动作；只存归一化短串，不存原文。
_ERR_PATH = re.compile(r"[A-Za-z]:[\\/][^\s]*|/[^\s]+")
_ERR_DIGIT = re.compile(r"\d+")
_ERR_SPACE = re.compile(r"\s+")


def _norm_brief(brief: str) -> str:
    """把失败摘要归一化成短关键词：首行、小写、去路径/数字/空白、截 80 字。"""
    line = ""
    for ln in str(brief or "").splitlines():
        if ln.strip():
            line = ln.strip()
            break
    line = line.lower()
    line = _ERR_PATH.sub(" ", line)
    line = _ERR_DIGIT.sub(" ", line)
    line = _ERR_SPACE.sub(" ", line).strip()
    return line[:80]


def _stuck_key(trace: list[dict]) -> str:
    """从本轮工具留痕归一化出「动作 + 报错」指纹。

    工具名排序去重；失败条目取归一化摘要。只在出现失败条目时才构成死循环
    指纹（反复在同一报错上打转）；纯成功轮、无工具调用都返回空串，不臆造
    死循环。
    """
    tools: set[str] = set()
    errs: list[str] = []
    for t in (trace or []):
        if not isinstance(t, dict):
            continue
        name = t.get("name")
        if name:
            tools.add(str(name))
        if not t.get("ok"):
            eb = _norm_brief(t.get("brief") or "")
            if eb:
                errs.append(eb)
    if not errs:
        return ""
    tools_s = ",".join(sorted(tools))
    errs_s = ",".join(sorted(set(errs)))
    return f"tools={tools_s}|err={errs_s}"


class Runtime:
    def __init__(self, agent, emit, limits: dict = None, work_dir: str = None):
        self.agent = agent
        self.emit = emit
        # 自治模式兜底：不依赖调用方（GUI / 无头脚本）提前置会话模式。
        # 否则规划轮模型一个反问，_ask_user 短路分支不命中，自治线程会挂到超时。
        self.agent.session.mode = "autonomous"
        self.work_dir = work_dir or config.load().get("work_dir")
        self.task_dir = self.work_dir   # 本轮隔离产物目录；start/load 后按账覆盖
        self.limits = {**(config.load().get("autonomous") or {}), **(limits or {})}
        self.guard = Guard(self.limits)
        self.task: dict | None = None
        self._pause = float(self.limits.get("round_pause") or 3)
        self.resume_check: dict | None = None   # 恢复时的产物核对结果（4.1）

    @property
    def pause_seconds(self) -> float:
        return self._pause

    # ── 对外入口 ──

    def start(self, goal: str, session_id: str = "") -> dict:
        self.task = taskmod.new(goal, session_id)
        # 本轮隔离子目录：产物与专属测试只落这里，验收 cwd 切进来，
        # 与工作目录根的历史产物 / 旧测试物理隔开，pytest 不会扫到上一轮的 test。
        tdir = Path(self.work_dir) / self.task["id"]
        tdir.mkdir(parents=True, exist_ok=True)
        self.task["workdir"] = str(tdir)
        self.task_dir = str(tdir)
        # 围栏内动作免确认：目录边界仍由文件/路径工具的 resolve 闸门守，
        # 越界路径照样 PermissionError；shell 命令族沿用 enable_shell 开关。
        self.agent.cfg["confirm_danger"] = False
        self._save()
        self._to(taskmod.PLANNING, note="开始规划")
        return self.task

    def load(self, tid: str) -> dict:
        """从存盘账恢复一条未完成任务（4.1 任务恢复中心）。

        只装账 + 核实现场，**不自动重发目标、不自动推状态**；续跑由上层确认后
        再起线程，避免有副作用的操作被自动重放。终态账不接。现场核对结果存
        `self.resume_check`。
        """
        task = taskmod.load(tid)
        if task["state"] in taskmod.TERMINAL:
            raise ValueError(f"任务已是终态（{task['state']}），不恢复")
        self.task = task
        self.task_dir = task.get("workdir") or self.work_dir
        self.agent.session.mode = "autonomous"
        self.agent.cfg["confirm_danger"] = False
        self.resume_check = taskmod.verify_artifacts(task, self.task_dir)
        self._emit(events.TASK_PHASE, {
            "tid": task["id"], "state": task["state"],
            "round": task["round"], "rework": task["rework"],
            "note": (f"已恢复：{task['title']}；产物 "
                     f"{len(self.resume_check['present'])} 在 / "
                     f"{len(self.resume_check['missing'])} 缺"),
        })
        return self.task

    def confirm_acceptance(self, acceptance: list[dict]) -> None:
        """用户在 AWAITING 确认验收标准（可改）。确认后沿用，回炉不放宽。"""
        if not self.task:
            return
        if self.task["state"] != taskmod.AWAITING:
            return
        self.task["acceptance"] = acceptance or []
        # 命令类判据 cwd 缺省落到本轮隔离目录：验收只在本轮子目录收集，
        # 不扫工作目录根的历史测试。
        for acc in self.task["acceptance"]:
            if isinstance(acc, dict) and not str(acc.get("cwd") or "").strip():
                acc["cwd"] = self.task_dir
        self.task["accepted"] = True
        # 执行前体检：判据不可执行的问题落账可见，不硬拦确认（用户可拍板保留）。
        self.task["acceptance_issues"] = critic.validate(self.task["acceptance"])["issues"]
        self._save()
        self._to(taskmod.RUNNING, note="验收标准已确认，开始执行")

    def stop(self) -> None:
        if self.task and self.task["state"] not in taskmod.TERMINAL:
            self.agent.stop()
            self._to(taskmod.STOPPED, note="用户手动停止")
            # 终态收口与 DONE / BLOCKED / FAILED 同口径：清副产物并发 TASK_DONE，
            # 观察窗才翻「已停止」收口态、前端收到结束信号；原先只靠 worker
            # finally 兜底，观察窗终态翻态缺这一刀。
            self._done_event()

    def advance(self) -> dict | None:
        """推进一步。终态不再动；返回任务账（无任务返回 None）。"""
        if not self.task:
            return None
        state = self.task["state"]
        if state in taskmod.TERMINAL:
            return self.task
        try:
            if state == taskmod.PLANNING:
                self._planning()
            elif state == taskmod.AWAITING:
                pass  # 等用户确认验收标准，外部调 confirm_acceptance
            elif state == taskmod.RUNNING:
                self._running()
            elif state == taskmod.CHECKING:
                self._checking()
            elif state == taskmod.REWORK:
                self._to(taskmod.RUNNING, note="回炉，继续修复")
        except Exception as e:                    # noqa: BLE001
            brief = f"运行异常：{type(e).__name__}: {e}"
            # 异常终止时产物 / 证据都空，摘要别留空白——把原因落账，恢复看账才知道挂在哪。
            self.task.setdefault("result", {})["summary"] = brief[:200]
            self._to(taskmod.FAILED, note=brief)
            self._done_event()
        return self.task

    # ── 状态动作 ──

    def _planning(self) -> None:
        # 自治单轮步长单独走 autonomous.max_steps，不污染普通聊天的 8。
        self._apply_step_limit()
        # 规划轮只挂只读工具：模型想写文件 / 跑命令也没有工具可调，
        # 从工具层堵死规划轮越界动手（不靠提示词自觉）。
        self.agent.tool_allow = _plan_tool_allow()
        self.agent.add_user(_PLAN_PROMPT.format(
            goal=self.task["goal"], workdir=self.task_dir))
        self.agent._plan_turn = True
        try:
            self.agent.run()
        finally:
            self.agent._plan_turn = False
        plan = (self.agent._said or "").strip()
        self.task["plan"] = [{"text": t, "state": "todo"} for t in clean_plan(plan)]
        self._collect_artifacts()
        self._collect_usage()
        self.guard.note_progress(self.task)
        self.guard.note_stall(self.task, bool(plan))
        self._save()
        self._to(taskmod.AWAITING, note="等待确认验收标准")
        self._emit(events.TASK_PLAN, {
            "plan": plan, "steps": self.task["plan"],
            "acceptance": self.task["acceptance"]})

    def _running(self) -> None:
        # 护栏先拦一轮：超时 / 预算 / 回炉 / 死循环 / 空回。
        ok, reason, kind = self.guard.check(self.task)
        if not ok:
            self._blocked(kind, reason)
            return
        self._apply_step_limit()
        # 执行轮放开全部工具：清掉只读白名单，并置全量档跳过懒加载收窄
        # （否则写/命令工具留在未激活组，模型想动手也调不到，还得先 enable_group）。
        self.agent.tool_allow = None
        self.agent.tool_full = True

        if self.task["round"] == 0:
            msg = self.task["goal"]
        else:
            msg = self._rework_message()
        # 续跑防重复提醒：已落产物 + 最近验收证据作前缀，不改变回炉坏项主体。
        hint = self._resume_hint()
        dir_note = f"本轮专用工作目录：{self.task_dir}（产物和专属测试只落这里）。"
        msg = f"{dir_note}\n{msg}"
        if hint:
            msg = f"{hint}\n{msg}"
        self.agent.add_user(msg)
        self.task["round"] += 1
        self._save()

        self.agent.run()

        said = (self.agent._said or "").strip()
        # 收集前先记已有产物路径，收集后差集判断本轮是否落了新文件——
        # 累计产物集历史上有过产物，不能再用来判断本轮有无进展。
        before_paths = {a.get("path") for a in self.task["artifacts"] if isinstance(a, dict)}
        self._collect_artifacts()
        after_paths = {a.get("path") for a in self.task["artifacts"] if isinstance(a, dict)}
        new_art = bool(after_paths - before_paths)
        self._collect_usage()
        # 跨轮累计工具步数（全局上限用），与单轮步长 cfg.max_steps 不同口径。
        self.guard.record_steps(self.task, len(getattr(self.agent, "_trace", []) or []))

        # 执行轮 update_plan 的最新步骤状态回写任务账：恢复旧任务时计划栏能
        # 看到真实完成 / 在做，而不是规划期全 todo；本轮没记账刀就沿用规划期计划。
        plan_steps = getattr(self.agent, "_plan_steps", None)
        if plan_steps:
            self.task["plan"] = [dict(s) for s in plan_steps if isinstance(s, dict)]

        # 死循环护栏：按本轮「动作 + 报错」指纹记一笔。指纹没变累加、变了归零，
        # 由 guard.note_action 内部按 key 相等处理；指纹只存归一化短串。
        stuck = _stuck_key(getattr(self.agent, "_trace", []) or [])
        self.guard.note_action(self.task, stuck)

        if not said and not self.task["artifacts"]:
            self.guard.note_empty(self.task)
        else:
            self.guard.note_progress(self.task)
        # 连续无新产物计数：本轮落了新产物，或仍有正文交代，算有进展清零；
        # 否则连续累加，供 stall 护栏（有动作 / 有正文但原地打转）。
        self.guard.note_stall(self.task, bool(said) or new_art)

        self._save()
        self._to(taskmod.CHECKING, note=f"第 {self.task['round']} 轮跑完，验收")

    def _checking(self) -> None:
        # 验收前先归档工作目录根的历史测试，避免旧测试混进本轮收集；
        # 本轮专属测试在 task_dir 子目录，不被扫到。
        self._archive_legacy_tests()
        result = critic.evaluate(self.task["acceptance"],
                                 artifacts=self.task["artifacts"],
                                 work_dir=self.task_dir)
        self.task["evidence"] = result["evidence"]
        self.task["result"]["bad"] = result["bad"]
        self._save()
        self._emit(events.ACCEPTANCE, {
            "ok": result["ok"], "bad": result["bad"],
            "evidence": result["evidence"],
        })

        if result["ok"]:
            self.task["result"]["ok"] = True
            self.task["result"]["summary"] = (self.agent._said or "").strip()
            self._settle_plan_done()
            self._save()
            self._sync_project_card()
            self._to(taskmod.DONE, note="验收通过")
            self._done_event()
            return

        # 没通过：先过护栏再决定要不要回炉。
        ok, reason, kind = self.guard.check(self.task)
        if not ok:
            self._blocked(kind, reason)
            return
        self.task["rework"] += 1
        self._save()
        self._to(taskmod.REWORK, note="验收未通过，回炉修复")

    # ── 内部工具 ──

    def _resume_hint(self) -> str:
        """拼一段续跑防重复提醒：已落产物路径 + 最近一轮验收证据摘要。

        只带路径与短摘要，不贴整段输出；账上无产物、无证据时返回空串。
        这段是防重复副作用操作的可见性兜底，不改变回炉坏项主体。
        """
        lines: list[str] = []
        arts = self.task.get("artifacts") or []
        if arts:
            paths = [a.get("path") for a in arts if isinstance(a, dict) and a.get("path")]
            if paths:
                head = paths[:10]
                more = "" if len(paths) <= 10 else f"（其余 {len(paths) - 10} 项略）"
                lines.append("已落产物（勿重复创建 / 覆盖，先核对现状）：")
                for p in head:
                    lines.append(f"- {p}")
                if more:
                    lines.append(more)

        ev = self.task.get("evidence") or []
        if ev:
            bad_lines: list[str] = []
            ok_lines: list[str] = []
            for e in ev:
                if not isinstance(e, dict):
                    continue
                idx = e.get("index", 0)
                tag = "通过" if e.get("ok") else "未过"
                brief = (e.get("bad") or e.get("evidence") or "").strip().splitlines()
                brief = brief[0].strip() if brief else ""
                if len(brief) > 80:
                    brief = brief[:80] + "…"
                item = f"- #{idx + 1} [{tag}] {brief}".rstrip()
                (ok_lines if e.get("ok") else bad_lines).append(item)
            if bad_lines:
                lines.append("最近验收未过项：")
                lines += bad_lines
            if ok_lines:
                lines.append("最近验收已通过项：")
                lines += ok_lines
        return "\n".join(lines)

    def _rework_message(self) -> str:
        ev = self.task["evidence"] or []
        lines = ["上一轮验收没通过，请针对以下问题修复，不要改动验收标准："]
        for e in ev:
            if not isinstance(e, dict):
                continue
            if not e.get("ok"):
                cat = critic.classify_fail(e.get("kind"), e.get("bad") or "",
                                           e.get("evidence") or "")
                lines.append(f"- #{e['index'] + 1} [{e['kind']}] 【{cat}】"
                             f" {e.get('bad') or ''}")
                if e.get("evidence"):
                    lines.append("证据：\n" + e["evidence"])
        if len(self.task["result"]["bad"]) > len(ev):
            lines += self.task["result"]["bad"]
        return "\n".join(lines)

    def _blocked(self, kind: str, reason: str) -> None:
        self._emit(events.GUARD, {"kind": kind, "remaining": 0, "note": reason})
        # 护栏拦停同样把原因落摘要，终态回执 / 看账不至于只剩一句「已拦截」。
        self.task.setdefault("result", {})["summary"] = reason[:200]
        self._to(taskmod.BLOCKED, note=reason)
        self._done_event()

    def _apply_step_limit(self) -> None:
        steps = int(self.limits.get("max_steps") or 20)
        self.agent.cfg["max_steps"] = steps

    def _collect_artifacts(self) -> None:
        # 同一文件可能被多次记下，按 path 保留首次出现，避免账目重复。
        # 注意：Agent.run() 每轮开头会清空自己的 _artifacts 缓冲，所以这里
        # 必须跨轮合并已登记产物——不能用本轮缓冲整体覆盖，否则上一轮落盘的
        # 文件会被执行轮只读动作清空。
        seen: set[str] = set()
        out: list[dict] = []
        for a in (self.task.get("artifacts") or []):
            if not isinstance(a, dict):
                continue
            p = a.get("path")
            if not p or p in seen:
                continue
            seen.add(p)
            out.append(a)
        for a in (self.agent._artifacts or []):
            p = a.get("path")
            if not p or p in seen:
                continue
            seen.add(p)
            out.append({"path": p, "name": a.get("name"), "tool": a.get("tool")})
        self.task["artifacts"] = out

    def _collect_usage(self) -> None:
        total = int(self.agent.session.usage.get("total", 0))
        self.guard.record_usage(self.task, total - self.task["guard"]["usage_total"])

    def _archive_legacy_tests(self) -> None:
        """验收前把工作目录根平铺的历史 test_*.py 归档到 `_archived_tests/`。

        只扫根层（不递归子目录）：本轮专属测试在 task_dir 子目录里，不会被挪；
        归档目录自身也在根层，里面的旧文件不再二次搬移。只移动不删除，可回退。
        """
        root = Path(self.work_dir)
        if not root.is_dir():
            return
        archive = root / "_archived_tests"
        for f in root.glob("test_*.py"):
            if not f.is_file():
                continue
            archive.mkdir(parents=True, exist_ok=True)
            target = archive / f.name
            n = 1
            while target.exists():
                target = archive / f"{f.stem}-{n}{f.suffix}"
                n += 1
            try:
                shutil.move(str(f), str(target))
            except OSError:
                continue

    def _cleanup_tmp(self) -> None:
        """收尾清掉验收 / 运行留下的已知副产物（pytest 缓存、Python 字节码缓存）。

        覆盖工作目录、本轮隔离目录和产物所在目录——模型可能把测试写进
        会话产物目录，缓存也会跟着落在那边。
        """
        dirs = {Path(self.work_dir)}
        if getattr(self, "task_dir", ""):
            dirs.add(Path(self.task_dir))
        for a in (self.task or {}).get("artifacts") or []:
            if not isinstance(a, dict):
                continue
            p = a.get("path")
            if p:
                dirs.add(Path(p).parent)
        for d in dirs:
            cache = d / ".pytest_cache"
            if cache.is_dir():
                shutil.rmtree(cache, ignore_errors=True)
            pyc = d / "__pycache__"
            if pyc.is_dir():
                shutil.rmtree(pyc, ignore_errors=True)

    def _build_report(self) -> str:
        """终态交付汇总：产物清单 + 执行概览（步数 / 耗时 / 失败步骤 / 触碰文件）
        + 各判据通过状态 + 遗留未过项。

        只汇总现有账字段，不触发新的产物生成或命令执行；不贴完整工具输出。
        无产物 / 无证据时对应段不出现。执行概览取自末轮 trace（agent 每轮清空
        留痕），跨轮累计的产物与判据结果以账目为准；命令退出码见证据段 `exit=` 行。
        """
        lines: list[str] = []
        arts = self.task.get("artifacts") or []
        paths = [a.get("path") for a in arts if isinstance(a, dict) and a.get("path")]
        if paths:
            lines.append(f"交付产物 {len(paths)} 项：")
            lines += [f"- {p}" for p in paths[:10]]
            if len(paths) > 10:
                lines.append(f"（其余 {len(paths) - 10} 项略）")

        # 执行概览：末轮留痕的步数 / 工具耗时 / 失败步骤 / 触碰文件。
        trace = getattr(self.agent, "_trace", []) or []
        if trace:
            steps = [t for t in trace if isinstance(t, dict)]
            n = len(steps)
            secs = round(sum(float(t.get("elapsed") or 0) for t in steps), 2)
            fails = [(i, t) for i, t in enumerate(steps) if not t.get("ok")]
            touched: list[str] = []
            seen: set[str] = set()
            for t in steps:
                for p in (t.get("paths") or []):
                    if p and p not in seen:
                        seen.add(p)
                        touched.append(p)
            for a in arts:
                if isinstance(a, dict) and a.get("path") and a["path"] not in seen:
                    seen.add(a["path"])
                    touched.append(a["path"])
            lines.append(f"执行概览：{n} 步，工具耗时 {secs}s（末轮留痕）")
            if fails:
                lines.append("失败步骤：")
                for i, t in fails[:5]:
                    name = str(t.get("name") or "").strip()
                    kind = str(t.get("kind") or "runtime")
                    brief = str(t.get("brief") or "").strip()
                    lines.append(f"- #{i + 1} {name} [{kind}] {brief}".rstrip())
            if touched:
                lines.append("本轮触碰文件：")
                lines += [f"- {p}" for p in touched[:10]]

        ev = self.task.get("evidence") or []
        if ev:
            ok_n = sum(1 for e in ev if isinstance(e, dict) and e.get("ok"))
            bad_n = len(ev) - ok_n
            if bad_n == 0:
                lines.append(f"验收判据全部通过（{ok_n} 项）。")
            else:
                lines.append(f"验收判据 {ok_n} 项通过、{bad_n} 项未过。")

        bad = self.task.get("result", {}).get("bad") or []
        if bad:
            lines.append("遗留未过项：")
            lines += [f"- {b}" for b in bad[:5]]

        # 异常 / 拦停终态产物与证据都空，上面各段都不出；回带落账的终止原因，
        # 不留一份空白摘要。DONE 路径 summary 是模型交付正文，已有产物 / 概览段，不在此重复。
        if not lines:
            summary = (self.task.get("result", {}) or {}).get("summary") or ""
            if summary.strip():
                lines.append(summary.strip())
        return "\n".join(lines)

    def _to(self, state: str, note: str = "") -> None:
        self.task["state"] = state
        # 进终态时汇总一份交付摘要落账；老账缺 report 字段由 _normalize 兜底。
        if state in taskmod.TERMINAL:
            self.task.setdefault("result", {})["report"] = self._build_report()
        self.task["updated"] = time.time()
        self._save()
        self._emit(events.TASK_PHASE, {
            "tid": self.task["id"], "state": state,
            "round": self.task["round"], "rework": self.task["rework"],
            "note": note,
        })

    def _settle_plan_done(self) -> None:
        """验收通过兜底：计划若还停在进行中/待办，收口标 done，避免终态计划树留 ◐/○。

        skip 跳过项原样保留；只在确实有开放态被收成 done 时才回灌 agent 留存并
        发一次 PLAN 事件刷新界面，全 done / 无计划都不打扰。
        """
        plan = self.task.get("plan") or []
        changed = False
        for s in plan:
            if isinstance(s, dict) and s.get("state") in _PLAN_OPEN:
                s["state"] = "done"
                changed = True
        if not changed:
            return
        settled = [dict(s) for s in plan if isinstance(s, dict)]
        self.agent._plan_steps = settled
        self._emit(events.PLAN, {"steps": settled})

    def _sync_project_card(self) -> None:
        """验收通过后按当前工作目录刷新项目卡「最近改动」。

        只更新命中卡的 last_change；没卡就建一张只带路径 + 最近改动的卡。
        项目卡记项目本身的固定信息，这里只回写最近改动一句；值得长期留的
        决策 / 坑仍由模型在任务里 remember 进 L3，壳侧不自动往长期记忆塞。
        异常不挡自治收尾。
        """
        task = self.task
        if not task or not task.get("result", {}).get("ok"):
            return
        summary = (task["result"].get("summary") or "").strip() or task.get("title") or ""
        arts = [a for a in (task.get("artifacts") or [])
                if isinstance(a, dict) and a.get("path")]
        change = memory.tighten_summary(summary, memory.CARD_CHANGE_CHARS)
        if arts:
            change = f"{change}（产物 {len(arts)} 项）"
        try:
            projects.save(path=self.work_dir, last_change=change)
        except Exception:  # noqa: BLE001 卡片锦上添花，写失败不挡收尾
            pass

    def _done_event(self) -> None:
        self._cleanup_tmp()
        self._emit(events.TASK_DONE, {
            "tid": self.task["id"], "state": self.task["state"],
            "summary": self.task["result"]["summary"],
            "artifacts": self.task["artifacts"],
        })

    def _save(self) -> None:
        if self.task:
            taskmod.save(self.task)

    def _emit(self, type_: str, payload: dict) -> None:
        if not self.emit:
            return
        try:
            ev = {"type": type_}
            ev.update(payload)
            self.emit(ev)
        except Exception:                    # noqa: BLE001
            pass
