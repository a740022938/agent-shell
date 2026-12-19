"""会话状态：对话历史 + 标题 + 时间戳。

这里只管数据结构，落盘读写交给 core/store.py。
存进 messages 的只有对话级别内容（用户说的 + Agent 最终答复），
中间的工具调用不入档——旧工具输出对续聊没用，还会撑爆上下文。
"""
import time
import uuid


class Session:
    def __init__(self, sid: str = None):
        self.id = sid or time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:4]
        self.created = time.time()
        self.updated = self.created
        self.title = ""
        self.messages = []          # [{"role": "user"|"assistant", "content": str}]
        self.usage = {"prompt": 0, "completion": 0, "total": 0}
        self.ctx_ratio = 1.0        # token 估算的校正系数，攒几次真实用量后变准

    def make_title(self, limit: int = 18) -> str:
        for m in self.messages:
            if m.get("role") == "user":
                t = " ".join((m.get("content") or "").split())
                if t:
                    return t[:limit] + ("…" if len(t) > limit else "")
        return "新会话"

    def add_user(self, text: str, images: list = None) -> None:
        m = {"role": "user", "content": text}
        if images:
            m["images"] = list(images)     # 只存 id，图在 data/attachments 里
        self.messages.append(m)
        self.updated = time.time()
        if not self.title:
            self.title = self.make_title()

    def add_assistant(self, text: str) -> None:
        self.messages.append({"role": "assistant", "content": text})
        self.updated = time.time()

    def add_note(self, text: str) -> None:
        """在会话里留一条"系统说的事实"（收尾自检的结论）。

        role 用 note：界面会把它渲染成一行淡提示，**但不回灌给模型**——
        它是给人看的历史证据，不是对话内容，塞进上下文只会白烧 token。
        """
        self.messages.append({"role": "note", "content": text})
        self.updated = time.time()

    def clear(self) -> None:
        self.messages.clear()
        self.updated = time.time()

    @property
    def is_empty(self) -> bool:
        return not self.messages

    # ---------- 序列化 ----------

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "title": self.title or self.make_title(),
            "created": self.created,
            "updated": self.updated,
            "usage": self.usage,
            "ctx_ratio": self.ctx_ratio,
            "messages": self.messages,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "Session":
        s = cls(data.get("id"))
        s.created = data.get("created") or time.time()
        s.updated = data.get("updated") or s.created
        s.title = data.get("title") or ""
        s.messages = data.get("messages") or []
        s.usage = data.get("usage") or {"prompt": 0, "completion": 0, "total": 0}
        s.ctx_ratio = float(data.get("ctx_ratio") or 1.0)
        return s
