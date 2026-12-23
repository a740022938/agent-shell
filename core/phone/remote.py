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

from core import config, context, events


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

    # ── 运行时设置（手机端基础设置）────────────────────────────

    def _sync_runtime(self, active: dict) -> None:
        """切服务商/模型后，把手机 agent 的内部账对齐（同桌面 Controller 口径）。"""
        ag = self._agent
        ag._pname = ag._ratio_key()
        ag._pname_raw = active["name"]
        ag.session.ctx_ratio = context.load_ratio(ag._pname, active["name"])
        ag.cfg = self.cfg
        ag.client.cfg = self.cfg

    def providers(self) -> list[dict]:
        """可选服务商清单（只读，给前端下拉）。"""
        out = []
        for name, p in (self.cfg.get("providers") or {}).items():
            out.append({
                "name": name,
                "label": p.get("label") or name,
                "models": [m for m in (p.get("models") or []) if m],
                "active": name == self.cfg.get("provider"),
            })
        return out

    def current(self) -> dict:
        """当前服务商/模型/思考开关 + 忙碌态，给前端设置面板回填。"""
        act = config.active(self.cfg)
        return {
            "provider": act["name"],
            "label": act["label"],
            "model": act["model"],
            "models": act["models"],
            "providers": self.providers(),
            "thinking": (self.cfg.get("ui") or {}).get("thinking", True),
            "busy": self._busy,
        }

    def switch_provider(self, name: str) -> None:
        if self._busy:
            raise RuntimeError("这一轮还没跑完，等它说完再切")
        if name not in (self.cfg.get("providers") or {}):
            raise ValueError("没有这个服务商")
        self.cfg["provider"] = name
        act = config.active(self.cfg)
        config.apply_model_ctx(self.cfg, act["name"], act["model"])
        self._sync_runtime(act)
        config.save(self.cfg)

    def switch_model(self, model: str) -> None:
        act = config.active(self.cfg)
        if model not in act["models"]:
            raise ValueError("这个模型不属于当前服务商")
        if self._busy:
            raise RuntimeError("这一轮还没跑完，等它说完再切")
        (self.cfg.setdefault("providers", {})
            .setdefault(act["name"], {}))["model"] = model
        act2 = config.active(self.cfg)
        config.apply_model_ctx(self.cfg, act2["name"], act2["model"])
        self._sync_runtime(act2)
        config.save(self.cfg)

    def set_thinking(self, value) -> None:
        # True 开 / False 关 / None 自动（不下发 thinking 参数）
        self.cfg.setdefault("ui", {})["thinking"] = value
        config.save(self.cfg)

    def new_session(self) -> None:
        if self._busy:
            raise RuntimeError("这一轮还没跑完，等它说完再开新对话")
        from core.session import Session
        self._agent.use_session(Session())

    # ── 内部 ─────────────────────────────────────────────────

    @staticmethod
    def _safe(cb: Callable[[dict], None], ev: dict) -> None:
        try:
            cb(ev)
        except Exception:
            # 订阅者掉线不影响其它订阅者，也不拖垮执行流
            pass
