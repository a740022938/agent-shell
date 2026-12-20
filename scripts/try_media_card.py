"""真机验收：多媒体产物从工具回执一路走到对话流里的卡。

跑法：venv\\Scripts\\python.exe scripts\\try_media_card.py

验的是**真链路**，不是摆件：
  真 MCP 插头 → 真跑裁边框 → _exec_one → 卡记账 → ChatView 里真有那张卡

不连模型、不碰显存、不动 config。输入图造在临时目录，跑完删干净。
"""
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QLabel        # noqa: E402

app = QApplication.instance() or QApplication([])

from core import config, events, mcp, tools               # noqa: E402
from core.agent import Agent                              # noqa: E402
from ui.widgets.chat_view import ArtifactCard, ChatView    # noqa: E402

ok = fail = 0
fails = []


def chk(name, cond, extra=""):
    global ok, fail
    if cond:
        ok += 1
        print("  ok  " + name)
    else:
        fail += 1
        fails.append(name)
        print("  FAIL " + name + (f"  {extra}" if extra else ""))


class Hub:
    def __init__(self):
        self.evs = []

    def emit(self, ev):
        self.evs.append(ev)


class Bare(Agent):
    """只借 _exec_one 这条流水线，不跑 __init__（那会连客户端、读会话）。"""

    def __init__(self):
        self.evs = Hub()
        self.emit = self.evs.emit
        self.cfg = {"confirm_danger": False}
        self._artifacts = {}
        self._fails = {}
        self._wall = None
        self._out_cards = []
        self.can_see = False
        self._ui_steps = []
        self._ui_t0 = 0.0
        self._ui_t1 = 0.0
        self._ui_reason = 0
        self._last_metrics = {}


print("— 挂插头 —")
cfg = config.load()
mgr = mcp.Manager()
errs = mgr.load(cfg, config.DATA_DIR / "logs")
chk("MCP 加载没报错", not errs, errs)
chk("裁边框工具在表里", "mcp__media__image_trim" in tools.REGISTRY,
    [n for n in tools.REGISTRY if n.startswith("mcp__media")][:3])

print("— 真跑一次，走 _exec_one —")
tmp = Path(tempfile.mkdtemp(prefix="cardtest-"))
try:
    from PIL import Image, ImageDraw                   # noqa: PLC0415

    src = tmp / "白边图.png"
    im = Image.new("RGB", (800, 600), (255, 255, 255))
    ImageDraw.Draw(im).rectangle([120, 90, 680, 510], fill=(30, 30, 30))
    im.save(src)
    out_dir = tmp / "out"

    ag = Bare()
    call = {"id": "c1", "function": {
        "name": "mcp__media__image_trim",
        "arguments": json.dumps({"in": str(src), "outdir": str(out_dir),
                                 "fresh": True}, ensure_ascii=False)}}
    text, imgs = ag._exec_one(call, [])

    head = text.splitlines()[0] if text else ""
    # 转接器的回执头是「【功能标题】」，标题取的是工具箱里的中文名（裁边框），不是工具名
    chk("工具跑成了", head.startswith("【") and "成功" in head, head)
    chk("回灌给模型的文本里没有标记", "__ART__" not in text, text[-160:])
    chk("回灌里仍写着产物在哪", str(out_dir) in text, text[:200])

    cards = ag.__dict__.get("_out_cards") or []
    chk("记了一张卡", len(cards) == 1, cards)
    if cards:
        c = cards[0]
        chk("是图", c.get("kind") == "image", c)
        chk("路径就是那个产物", Path(c["path"]).parent == out_dir, c["path"])
        chk("文件真在盘上", Path(c["path"]).is_file(), c["path"])
        chk("大小对得上", c["size"] == Path(c["path"]).stat().st_size, c["size"])

    print("— 收尾：卡排在「完成」前面 —")

    class FakeSession:
        """只记 add_assistant 收到了什么——要验的是落盘那一刻带了卡没有。"""

        id = "t"

        def __init__(self):
            self.calls = []

        def add_assistant(self, text, ui=None):
            self.calls.append((text, ui))

        def add_note(self, *_a, **_k):
            pass

    ag.session = sess = FakeSession()
    ag._finish("完成")
    types = [e["type"] for e in ag.evs.evs]
    chk("顺序 卡 → 完成", types[-2:] == [events.ARTIFACT, events.DONE], types)
    ui = (sess.calls[-1][1] if sess.calls else None) or {}
    chk("落盘摘要里带了产物（重开会话还在）", bool(ui.get("arts")), ui)
    if ui.get("arts"):
        chk("存的是绝对路径", Path(ui["arts"][0]["path"]).is_absolute(), ui["arts"][0])
        chk("存了 kind，重开不用再猜", ui["arts"][0]["kind"] == "image", ui["arts"][0])

    print("— 界面：卡真进对话流，是能看的那种 —")
    chat = ChatView()
    chat.append_user("把这张图的白边裁掉")
    chat.append_delta("裁好了，看看。")
    for e in ag.evs.evs:
        if e["type"] == events.ARTIFACT:
            chat.append_artifact(e["path"], e["name"], e["size"], e.get("kind", ""))
    got = chat.findChildren(ArtifactCard)
    chk("对话流里有一张卡", len(got) == 1, len(got))
    if got:
        card = got[0]
        chk("是图卡", card.kind == "image", card.kind)
        thumb = card.findChild(QLabel, "artThumb")
        chk("有缩略图位", thumb is not None, "没找到 artThumb")
        if thumb is not None:
            pm = thumb.pixmap()
            chk("缩略图不是空的", pm is not None and not pm.isNull(),
                "pixmap 为 None")
            if pm is not None and not pm.isNull():
                chk("缩略图收进 420×260", pm.width() <= 420 and pm.height() <= 260,
                    (pm.width(), pm.height()))
finally:
    shutil.rmtree(tmp, ignore_errors=True)

mgr.close()
print()
print(f"多媒体产物全链路 {ok}/{ok + fail}" + ("" if not fail else f"，失败：{fails}"))
sys.exit(0 if not fail else 1)
