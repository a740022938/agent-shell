"""手机远程会话：独立 Agent + 独立 Session，单轮串行，事件广播给网页。

为什么单独封一层：
- 桌面 GUI 那份会话不能动，手机端自己 new 一个 Session，两边互不串上下文；
- 一轮没跑完，新的发送请求直接拒绝（单轮串行，不并发两个执行流）；
- 内核事件（流式片段、工具步骤、审批/提问/授权闸门）原样缓冲并推给所有订阅的网页。

这个模块不碰 Qt、不碰 HTTP，只负责「一个后台跑着的 Agent + 事件订阅」，
网页层在 server.py 里接它。
"""
from __future__ import annotations

import threading
from typing import Callable

from core import events


class RemoteAgent:
    """包住一个跑在后台线程里的 Agent；网页经它发消息、收回调事件。"""

    MAX_BUFFER = 500          # 事件缓冲上限：断连重连时回填最近一段，撑爆内存

    def __init__(self, cfg: dict):
        self.cfg = cfg
        self._lock = threading.RLock()
        self._busy = False
        self._subs: set[Callable[[dict], None]] = set()
        self._buffer: list[dict] = []
        self._thread: threading.Thread | None = None
        self._agent = self._build_agent(cfg)

    def _build_agent(self, cfg: dict):
        from core.agent import Agent
        from core.session import Session
        # emit 回调直接用本对象：事件先进缓冲，再广播给订阅者
        return Agent(cfg, self._on_event, session=Session())

    # ── 事件 ──────────────────────────────────────────────────

    def _on_event(self, ev: dict) -> None:
        with self._lock:
            self._buffer.append(ev)
            if len(self._buffer) > self.MAX_BUFFER:
                self._buffer.pop(0)
            subs = list(self._subs)
        for cb in subs:
            self._safe(cb, ev)

    def subscribe(self, cb: Callable[[dict], None]) -> list[dict]:
        """订阅事件，返回当前缓冲的历史事件（先回填再收后续）。"""
        with self._lock:
            self._subs.add(cb)
            return list(self._buffer)

    def unsubscribe(self, cb: Callable[[dict], None]) -> None:
        with self._lock:
            self._subs.discard(cb)

    def events_history(self) -> list[dict]:
        with self._lock:
            return list(self._buffer)

    @property
    def busy(self) -> bool:
        return self._busy

    def history(self) -> list:
        return self._agent.session.messages

    # ── 动作 ──────────────────────────────────────────────────

    def send(self, text: str, images: list = None) -> None:
        text = (text or "").strip()
        images = list(images or [])
        if not text and not images:
            raise ValueError("说点什么再发")
        if self._busy:
            raise RuntimeError("这一轮还没说完，等它说完再发")
        self._agent.add_user(text, images or None)
        self._busy = True
        self._thread = threading.Thread(
            target=self._run, daemon=True, name="phone-agent")
        self._thread.start()

    def _run(self) -> None:
        try:
            self._agent.run()
        except Exception as e:  # 兜底，别让线程静默死掉（与 GUI worker 同口径）
            self._on_event({"type": events.ERROR, "message": f"线程内部异常：{e}"})
        finally:
            self._busy = False

    def resolve_approval(self, call_id: str, allow: bool) -> None:
        self._agent.resolve_approval(call_id, bool(allow))

    def resolve_answer(self, call_id: str, picks: list) -> None:
        self._agent.resolve_answer(call_id, list(picks or []))

    def resolve_grant(self, call_id: str, allow: bool) -> None:
        self._agent.resolve_grant(call_id, bool(allow))

    def stop(self) -> None:
        self._agent.stop()

    # ── 内部 ─────────────────────────────────────────────────

    @staticmethod
    def _safe(cb: Callable[[dict], None], ev: dict) -> None:
        try:
            cb(ev)
        except Exception:
            # 订阅者掉线不影响其它订阅者，也不拖垮执行流
            pass
