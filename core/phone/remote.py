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

from core import config, context, events, store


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
        # 对齐桌面口径：启动载入最近一条会话，没有就开空会话
        return Agent(cfg, self._on_event, session=self._load_last_session())

    @staticmethod
    def _load_last_session():
        from core.session import Session
        try:
            metas = store.list_meta(limit=1)
            if metas:
                return store.load(metas[0]["id"])
        except Exception:
            pass
        return Session()

    def _save_session(self) -> None:
        """把当前会话落盘；空会话不落，免得列表里堆一堆「新会话」。"""
        s = self._agent.session
        if s.is_empty and not s.title:
            return
        try:
            store.save(s)
        except Exception:
            pass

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
            # 兜底也发 DONE：前端只认 DONE 解锁，漏了会一直卡忙。
            self._on_event({"type": events.DONE,
                            "reason": f"线程内部异常：{type(e).__name__}"})
        finally:
            self._busy = False
            self._save_session()

    def resolve_approval(self, call_id: str, allow: bool) -> None:
        self._agent.resolve_approval(call_id, bool(allow))

    def resolve_answer(self, call_id: str, picks: list) -> None:
        self._agent.resolve_answer(call_id, list(picks or []))

    def resolve_grant(self, call_id: str, allow: bool) -> None:
        self._agent.resolve_grant(call_id, bool(allow))

    def stop(self) -> None:
        self._agent.stop()

    # ── 会话持久化（对齐桌面 data/sessions 同一份库）────────────

    def list_sessions(self) -> list:
        return store.list_meta()

    def current_session(self) -> dict:
        s = self._agent.session
        return {
            "id": s.id,
            "title": s.title or s.make_title(),
            "gist": s.gist,
            "updated": s.updated,
            "count": len(s.messages),
        }

    def load_session(self, sid: str) -> None:
        sid = store.safe_id(sid)
        if not sid:
            raise ValueError("会话编号不对")
        if sid == self._agent.session.id:
            return
        if self._busy:
            raise RuntimeError("这一轮还没跑完，等它说完再切")
        self._save_session()
        sess = store.load(sid)      # 读失败抛 400
        self._agent.use_session(sess)
        self._buffer.clear()        # 清掉上一会话的事件流，别回填到新会话

    def new_session(self) -> None:
        if self._busy:
            raise RuntimeError("这一轮还没跑完，等它说完再开新对话")
        from core.session import Session
        self._save_session()
        self._agent.use_session(Session())
        self._buffer.clear()

    def delete_session(self, sid: str) -> None:
        sid = store.safe_id(sid)
        if not sid:
            raise ValueError("会话编号不对")
        store.delete(sid)
        if sid == self._agent.session.id:
            from core.session import Session
            self._agent.use_session(Session())
            self._buffer.clear()

    # ── 运行时设置（草稿：前端选好后一次性保存，取消不发请求）──

    def _sync_runtime(self, active: dict) -> None:
        """切服务商/模型后，把手机 agent 的内部账对齐（同桌面 Controller 口径）。"""
        ag = self._agent
        ag._pname = ag._ratio_key()
        ag._pname_raw = active["name"]
        ag.session.ctx_ratio = context.load_ratio(ag._pname, active["name"])
        ag.cfg = self.cfg
        ag.client.cfg = self.cfg

    def providers(self) -> list[dict]:
        """服务商清单（只读，给前端下拉）。"""
        out = []
        for name, p in (self.cfg.get("providers") or {}).items():
            out.append({
                "name": name,
                "label": p.get("label") or name,
                "models": [m for m in (p.get("models") or []) if m],
                "model": p.get("model") or "",
                "base_url": p.get("base_url") or "",
                "active": name == self.cfg.get("provider"),
            })
        return out

    def current(self) -> dict:
        """当前服务商/模型/地址/Key/思考 + 忙碌态，给前端设置面板回填。"""
        act = config.active(self.cfg)
        return {
            "provider": act["name"],
            "label": act["label"],
            "model": act["model"],
            "models": act["models"],
            "base_url": act["base_url"],
            "api_key": act["api_key"],
            "temperature": act["temperature"],
            "request_timeout": act["request_timeout"],
            "thinking": (self.cfg.get("ui") or {}).get("thinking", False),
            "providers": self.providers(),
            "busy": self._busy,
        }

    def save_settings(self, draft: dict) -> None:
        """一次性应用设置草稿并落盘。只在校验通过后写配置，取消由前端丢弃草稿。"""
        if self._busy:
            raise RuntimeError("这一轮还没跑完，等它说完再改设置")
        providers = self.cfg.get("providers") or {}
        name = str(draft.get("provider") or self.cfg.get("provider") or "")
        if name not in providers:
            raise ValueError("没有这个服务商")

        p = providers[name]
        base_url = str(draft.get("base_url") or "").strip().rstrip("/")
        model = str(draft.get("model") or "").strip()
        api_key = str(draft.get("api_key") or "").strip()
        if not base_url:
            raise ValueError("接口地址不能为空")
        if not model:
            raise ValueError("模型名不能为空")

        p["base_url"] = base_url
        p["model"] = model
        if api_key:
            p["api_key"] = api_key
        try:
            p["temperature"] = round(float(draft.get("temperature",
                                                  p.get("temperature", 0.6))), 2)
        except (TypeError, ValueError):
            pass
        try:
            p["request_timeout"] = int(draft.get(
                "request_timeout", p.get("request_timeout", 600)))
        except (TypeError, ValueError):
            pass

        models = [m for m in (p.get("models") or []) if m]
        if model not in models:
            models.insert(0, model)
        p["models"] = models[:40]

        self.cfg["provider"] = name
        tv = draft.get("thinking")
        thinking = True if tv == "on" else (False if tv == "off" else "auto")
        self.cfg.setdefault("ui", {})["thinking"] = thinking

        act = config.active(self.cfg)
        config.apply_model_ctx(self.cfg, act["name"], act["model"])
        self._sync_runtime(act)
        config.save(self.cfg)

    # ── 旧即时切换接口（保留兼容，前端已改走 save_settings）────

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
        # True 开 / False 关 / "auto" 自动（不下发 thinking 参数）
        self.cfg.setdefault("ui", {})["thinking"] = value
        config.save(self.cfg)

    # ── 内部 ─────────────────────────────────────────────────

    @staticmethod
    def _safe(cb: Callable[[dict], None], ev: dict) -> None:
        try:
            cb(ev)
        except Exception:
            # 订阅者掉线不影响其它订阅者，也不拖垮执行流
            pass
