"""界面-内核门面：MainWindow 只经这里碰 Agent / Runtime / Session。

为什么要它：窗口代码原先直接戳 `agent.session`、`agent.client.cfg`、
`runtime.task`，面板和窗口混着读写内核对象，换皮前必须先把这层收口。

边界：
  - 事件订阅仍在窗口侧接线（信号槽原样保留），这层不管事件；
  - 只收状态读取与动作调用，不让窗口代码直接摸 agent 内部字段；
  - 内核一行不动。

`agent` 引用保留给 Worker 构造与既有测试透传；新代码一律走门面方法。
"""
from __future__ import annotations

from core import context
from core.autonomous import task as auto_task
from core.autonomous.runtime import Runtime


class Controller:
    def __init__(self, agent):
        self.agent = agent
        self.runtime: Runtime | None = None

    # ── 会话状态读取 ──────────────────────────────────────────────

    @property
    def session(self):
        """当前会话对象（只读访问；需要换会话走下面的动作方法）。"""
        return self.agent.session

    def session_id(self) -> str:
        return self.agent.session.id

    def session_messages(self) -> list:
        return self.agent.session.messages

    def session_usage(self) -> dict:
        return self.agent.session.usage or {}

    # ── 会话动作 ──────────────────────────────────────────────────

    def new_session(self) -> None:
        from core.session import Session
        self.agent.use_session(Session())

    def load_session(self, sess) -> None:
        self.agent.use_session(sess)

    # ── 对话动作 ─────────────────────────────────────────────────

    def send(self, text: str, images: list = None) -> None:
        self.agent.add_user(text, images)

    def stop(self) -> None:
        self.agent.stop()

    def resolve_approval(self, call_id: str, allowed: bool) -> None:
        self.agent.resolve_approval(call_id, allowed)

    def resolve_answer(self, call_id: str, picks: list) -> None:
        self.agent.resolve_answer(call_id, picks)

    def resolve_grant(self, call_id: str, allowed: bool) -> None:
        self.agent.resolve_grant(call_id, allowed)

    # ── 配置/运行时同步 ──────────────────────────────────────────

    def sync_cfg(self, cfg: dict) -> None:
        """只把窗口 cfg 同步进 agent / client（不重算窗口比例那套）。"""
        self.agent.cfg = cfg
        self.agent.client.cfg = cfg

    def sync_runtime_cfg(self, cfg: dict, active: dict) -> None:
        """换服务商/模型后，把窗口那份 cfg 同步进 agent 内部账。

        收口原先散在窗口里的 `agent._pname / _pname_raw / session.ctx_ratio
        / cfg / client.cfg` 直写。`active` 是 config.active(cfg) 那一条。
        """
        pname = self.agent._ratio_key()
        self.agent._pname = pname
        self.agent._pname_raw = active["name"]
        self.agent.session.ctx_ratio = context.load_ratio(pname, active["name"])
        self.agent.cfg = cfg
        self.agent.client.cfg = cfg

    # ── 自治长程任务 ─────────────────────────────────────────────

    def start_autonomous(self, goal: str, session_id: str) -> Runtime:
        self.runtime = Runtime(self.agent, emit=None)
        self.runtime.start(goal, session_id)
        return self.runtime

    def resume_autonomous(self, tid: str) -> Runtime:
        """从存盘账恢复一条未完成任务（4.1）。只装账 + 核对，不自动推进。"""
        self.runtime = Runtime(self.agent, emit=None)
        self.runtime.load(tid)
        return self.runtime

    def stop_autonomous(self) -> None:
        if self.runtime:
            self.runtime.stop()

    def delete_autonomous(self, tid: str) -> None:
        """停止并物理删除一条自治任务账。

        当前 runtime 正好是这条时先停线程/置终态，再删文件；删完把门面持有的
        runtime 清掉，避免面板接着显示一条已经不存在的任务。
        """
        if self.runtime and self.runtime.task and self.runtime.task.get("id") == tid:
            self.runtime.stop()
        auto_task.delete(tid)
        if self.runtime and self.runtime.task and self.runtime.task.get("id") == tid:
            self.runtime = None

    def confirm_acceptance(self, acceptance: list) -> None:
        if self.runtime:
            self.runtime.confirm_acceptance(acceptance)

    def runtime_task(self):
        return self.runtime.task if self.runtime else None
