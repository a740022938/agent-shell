"""会话状态：对话历史 + 标题 + 摘要 + 时间戳。

这里只管数据结构，落盘读写交给 core/store.py。
存进 messages 的只有对话级别内容（用户说的 + Agent 最终答复），
中间的工具调用不入档——旧工具输出对续聊没用，还会撑爆上下文。
"""
import re
import time
import uuid

# 摘要开头的记号：表格的竖线、标题井号、列表星号——对「这是哪件事」没帮助
_GIST_LEAD = re.compile(r"^[#>\s|*\-+·]+")
_GIST_CUT = re.compile(r"[。！？；：\n]")
# 摘要里不该出现的 markdown 记号：真跑拿到的第一条摘要长这样——
# 「结果：以下是当前可用的 **65 个工具**，按分组整理： --- ### 🗂️ 文件（8 个） | 工具 | 用途 |」
# 星号井号竖线对认事没帮助，只占位置
_MD_MARK = re.compile(r"[*#>`~]+")
_MD_RULE = re.compile(r"-{3,}")
_MD_PIPE = re.compile(r"\|+")


def _plain(text: str) -> str:
    """把 markdown 记号洗掉，只留话。"""
    text = _MD_MARK.sub("", text)
    text = _MD_RULE.sub(" ", text)
    text = _MD_PIPE.sub(" ", text)
    return " ".join(text.split())


def gist_of(messages: list, limit: int = 60) -> str:
    """从消息列表里抽「最后干成了什么」：最后一条答复的第一句。

    为什么不调模型来总结：要花钱、要多等一次往返，而且这一行的用途很窄——
    翻旧会话时一眼认出「是哪件事」就够了，不需要漂亮。
    标题取的是**第一句提问**（「动手吧！」「继续」这种常常啥都看不出），
    摘要取的是**最后一句答复**，两者合起来才能定位一件事。

    单独拿出来是因为老会话文件里没有 gist 字段：读的时候现算一份，
    不然升级前的历史就成了「一堆看不出内容的标题」。
    """
    for m in reversed(messages or []):
        if m.get("role") != "assistant":
            continue
        text = " ".join((m.get("content") or "").split())
        text = _plain(_GIST_LEAD.sub("", text).replace("`", "")).strip()
        if not text:
            continue
        # 挑第一句「有内容」的：前面常有一句「以下是…：」这种引导语，
        # 或者干脆是一行分隔线，都不足以认出是哪件事
        head = ""
        for part in _GIST_CUT.split(text):
            part = part.strip()
            if len(part) >= 6:
                head = part
                break
        head = head or text
        if len(head) <= limit:
            return head
        cut = head[:limit]
        # 切点落在英文/路径中间就退回这串字母的开头——「Agent内置工具清单.t」
        # 这种半截名字，看着比直接省略还难受
        if cut and cut[-1].isascii() and not cut[-1].isspace():
            i = len(cut) - 1
            while i > 0 and cut[i - 1].isascii() and not cut[i - 1].isspace():
                i -= 1
            if i > 0:
                cut = cut[:i]
        return cut.rstrip(" \t，,、；;：:.") + "…"
    return ""


class Session:
    def __init__(self, sid: str = None):
        self.id = sid or time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:4]
        self.created = time.time()
        self.updated = self.created
        self.title = ""
        self.gist = ""              # 这轮最后干成了什么，见 auto_gist()
        self.messages = []          # [{"role": "user"|"assistant", "content": str}]
        self.usage = {"prompt": 0, "completion": 0, "total": 0}
        self.ctx_ratio = 1.0        # token 估算的校正系数，攒几次真实用量后变准
        self.mode = "chat"          # chat / autonomous；老会话缺省普通聊天

    def make_title(self, limit: int = 18) -> str:
        for m in self.messages:
            if m.get("role") == "user":
                t = " ".join((m.get("content") or "").split())
                if t:
                    return t[:limit] + ("…" if len(t) > limit else "")
        return "新会话"

    def auto_gist(self, limit: int = 60) -> str:
        """这轮最后干成了什么，见模块级的 gist_of()。"""
        return gist_of(self.messages, limit)

    def add_user(self, text: str, images: list = None) -> None:
        m = {"role": "user", "content": text}
        if images:
            m["images"] = list(images)     # 只存 id，图在 data/attachments 里
        self.messages.append(m)
        self.updated = time.time()
        if not self.title:
            self.title = self.make_title()

    def add_assistant(self, text: str, ui: dict = None, images: list = None) -> None:
        """落一条回答。

        `ui` 是「这一轮在界面上长什么样」的摘要（工具流水、耗时、计费），
        只给 render_history 还原用，**不进请求**——wire_message 会把它剥掉，
        上下文预算也不数它。留这一份的理由：过一周翻旧会话，还能看见当时
        调了几个工具、哪一个失败、跑了多久；只有正文的话，读起来像它凭空
        把活干完了。

        `images` 是这一轮工具回传的附件图 id（只存 id，图在 data/attachments），
        翻历史时照着还原图卡；和用户上传图同一份口径。
        """
        m = {"role": "assistant", "content": text}
        if images:
            m["images"] = list(images)
        if ui:
            m["ui"] = ui
        self.messages.append(m)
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
        self.title = ""
        self.gist = ""              # 清空后旧的「结果」就不作数了，别让列表骗人
        self.updated = time.time()

    @property
    def is_empty(self) -> bool:
        return not self.messages

    # ---------- 序列化 ----------

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "title": self.title or self.make_title(),
            "gist": self.gist,
            "created": self.created,
            "updated": self.updated,
            "usage": self.usage,
            "ctx_ratio": self.ctx_ratio,
            "mode": self.mode,
            "messages": self.messages,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "Session":
        s = cls(data.get("id"))
        s.created = data.get("created") or time.time()
        s.updated = data.get("updated") or s.created
        s.title = data.get("title") or ""
        s.gist = data.get("gist") or ""
        s.messages = data.get("messages") or []
        s.usage = data.get("usage") or {"prompt": 0, "completion": 0, "total": 0}
        s.ctx_ratio = float(data.get("ctx_ratio") or 1.0)
        s.mode = data.get("mode") or "chat"
        return s
