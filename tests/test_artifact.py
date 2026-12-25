"""产物卡：文件真写下去了，对话流里就该有一张点得开的卡。

分两半考，互不干扰：

  内核那一半 —— 哪个工具、哪个参数算「产物」，什么情况下必须闭嘴。
  界面那一半 —— 事件进了 _on_event 之后卡有没有出现、会不会重复、点了开不开。

两半都用桩：不弹窗、不联网、不碰用户的真实文件（只在 WORK_DIR 下开个临时夹）。
测试不该替用户点开记事本，所以卡片把「打开」单独抽成 open()，直接调它。

跑法：venv\\Scripts\\python.exe tests\\test_artifact.py
"""
from __future__ import annotations

import io
import os
import shutil
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")      # 不弹窗，也就抢不到前台

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtWidgets import QApplication                              # noqa: E402
from PIL import Image                                                  # noqa: E402

from core import artifacts, attach, events, tools                        # noqa: E402
from core.agent import Agent                                            # noqa: E402
from ui.main_window import MainWindow                                   # noqa: E402
from ui.widgets import chat_view as cv                                  # noqa: E402
from ui.widgets.chat_view import ArtifactCard, ChatView                  # noqa: E402
from ui.widgets.chat_view import _kind_badge, _size_text                 # noqa: E402

# 附件库指临时目录，别往用户真 data\attachments 写孤儿图
attach.DIR = tempfile.mkdtemp(prefix="artifact-attach-")

PASS = FAIL = 0


def ok(cond, what: str) -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ok   {what}")
    else:
        FAIL += 1
        print(f"  FAIL {what}")


app = QApplication.instance() or QApplication([])


class Hub:
    """收事件的口袋。"""

    def __init__(self):
        self.evs = []

    def emit(self, ev):
        self.evs.append(ev)


def bare_agent():
    """只要一个能 emit 的对象：不跑 Agent.__init__，省掉整个客户端和网络。"""
    a = Agent.__new__(Agent)
    h = Hub()
    a.emit = h.emit
    return a, h


# ── 临时工作根：把 WORK_DIR 挪到系统临时夹，测试绝不在项目根里拉屎 ──────────
# 注意必须改 registry.WORK_DIR：core.tools 的 WORK_DIR 是 __getattr__ 代理，
# 往它身上赋值只会盖住代理，registry 里的真值一动不动（踩过）。
tmp_root = Path(tempfile.mkdtemp(prefix="artroot_"))
from core.tools import registry                                        # noqa: E402

registry.WORK_DIR = tmp_root
tmp = tmp_root / "_art_test"


def main() -> None:
    if tmp.exists():
        shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True, exist_ok=True)

    print("\n[1] 事件契约：名字与认账的工具")
    ok(events.ARTIFACT == "artifact", f"events.ARTIFACT = {events.ARTIFACT!r}")
    ok(set(Agent.ARTIFACT_ARGS) == {"write_file", "edit_file", "doc_write", "doc_patch",
                                    "zip_pack", "restore_file", "download_file", "convert_media",
                                    "pdf_patch", "image_ops", "chart_make",
                                    "ppt_write", "ppt_patch"},
       f"认这些落盘工具，实际 {sorted(Agent.ARTIFACT_ARGS)}")
    ok("fs_batch" not in Agent.ARTIFACT_ARGS, "fs_batch 不进（一次几十个，卡片列不下）")

    print("\n[2] 内核：write_file 落盘 → 记一张卡")
    ag, hub = bare_agent()
    f = tmp / "报告.md"
    f.write_text("这是内容", encoding="utf-8")
    ag._emit_artifact("write_file", {"path": str(f)})
    queued = ag.__dict__.get("_out_cards") or []
    ok(len(queued) == 1, f"记了一条，实际 {len(queued)}")
    ok(hub.evs == [], "当场不发——攒到收尾，免得抢在回答前面")
    if queued:
        e = queued[0]
        ok(e["type"] == events.ARTIFACT, "type 对")
        ok(e["name"] == "报告.md", f"name = {e['name']!r}")
        ok(e["size"] == len("这是内容".encode("utf-8")), f"size = {e['size']}（按真实字节）")
        ok(e["tool"] == "write_file", "带上是哪个工具写的")
        ok(Path(e["path"]).is_absolute(), "path 是绝对路径，点得开")

    print("\n[2b] 收尾统一发：卡排在「完成」之前，发完清账")
    ag4, hub4 = bare_agent()
    ag4.session = SimpleNamespace(id="t")
    ag4._emit_artifact("write_file", {"path": str(f)})
    ag4._finish("完成")
    kinds = [x["type"] for x in hub4.evs]
    ok(kinds == [events.ARTIFACT, events.DONE], f"顺序 卡 → 完成，实际 {kinds}")
    ok("_out_cards" not in ag4.__dict__, "发完把账清了，不会带到下一轮")

    print("\n[2c] 新工具也出卡：edit_file / doc_write / zip_pack")
    ag5 = Agent.__new__(Agent)
    for tool, name in (("edit_file", "报告.md"), ("doc_write", "周报.docx"),
                       ("doc_patch", "报价单.docx"), ("zip_pack", "包.zip")):
        p = tmp / name
        p.write_bytes(b"x")
        ag5.__dict__.pop("_out_cards", None)
        ag5._emit_artifact(tool, {"path": str(p)})
        q5 = ag5.__dict__.get("_out_cards") or []
        ok(len(q5) == 1 and q5[0]["tool"] == tool, f"{tool} 出卡，实际 {[x['name'] for x in q5]}")
    ag5.__dict__.pop("_out_cards", None)
    ag5._emit_artifact("zip_extract", {"path": str(tmp / "包.zip")})
    ok(not ag5.__dict__.get("_out_cards"), "zip_extract 不出卡（产物是一目录，不是文件）")

    print("\n[3] 相对路径照认（按工作目录解析）")
    ag2 = Agent.__new__(Agent)
    ag2._emit_artifact("write_file", {"path": "_art_test/报告.md"})
    q2 = ag2.__dict__.get("_out_cards") or []
    ok(len(q2) == 1 and Path(q2[0]["path"]) == f.resolve(),
       f"相对路径解析成了 {q2[0]['path'] if q2 else '（没记）'}")

    print("\n[4] 不该出声的四种情况")
    ag3 = Agent.__new__(Agent)
    ag3._emit_artifact("read_file", {"path": str(f)})          # 读不是产物
    ok(not ag3.__dict__.get("_out_cards"), "读文件不出卡")
    ag3._emit_artifact("write_file", {"path": ""})             # 空路径
    ok(not ag3.__dict__.get("_out_cards"), "空路径不出卡")
    ag3._emit_artifact("write_file", {"path": str(tmp / "没这个.md")})
    ok(not ag3.__dict__.get("_out_cards"), "文件不在磁盘上不出卡（点不开的卡是噪音）")
    ag3._emit_artifact("write_file", {"path": r"C:\Windows\System32\drivers\etc\hosts"})
    ok(not ag3.__dict__.get("_out_cards"), "越界路径不出卡（resolve 拒掉）")
    ag3._emit_artifact("write_file", {})
    ok(not ag3.__dict__.get("_out_cards"), "参数为空也不炸")

    print("\n[5] 界面：事件进 _on_event，落到对话流")
    class Recorder:
        def __init__(self):
            self.calls = []
            self.images = []

        def append_artifact(self, p, n, s, k=""):
            self.calls.append((p, n, s, k))

        def append_images(self, ids):
            self.images.append(list(ids or []))

    class FakeWin:
        def __init__(self):
            # 第七十七刀起，出产物还要往右栏主位送一件（让位预览）
            self.previewed = []

        def _preview_artifact(self, p, n="", s=0, k="", auto=False):
            self.previewed.append((p, n, s, k, auto))

    w = FakeWin()
    w.chat = Recorder()
    MainWindow._on_event(w, {"type": events.ARTIFACT, "path": "C:/a.md",
                             "name": "a.md", "size": 12, "kind": "file"})
    ok(w.chat.calls == [("C:/a.md", "a.md", 12, "file")],
       f"四件事原样传下去，实际 {w.chat.calls}")
    ok(w.previewed == [("C:/a.md", "a.md", 12, "file", True)],
       f"同一件也进了右栏预览，且是「自动让位」那一档，实际 {w.previewed}")

    w.chat.calls.clear()
    w.previewed.clear()
    MainWindow._on_event(w, {"type": events.ARTIFACT, "path": "C:/b.txt"})
    ok(w.chat.calls == [("C:/b.txt", "", 0, "")], "缺字段也接得住（空名、0 字节，不炸）")
    ok(w.previewed == [("C:/b.txt", "", 0, "", True)], "预览那一头同样接得住空字段")

    print("\n[5b] 回传图事件（出图/截图/抽帧）：聊天流出图 + 右栏让位预览")
    buf = io.BytesIO()
    Image.new("RGB", (80, 60), (10, 20, 30)).save(buf, format="PNG")
    aid = attach.save_bytes(buf.getvalue(), ".png")
    w.chat.images.clear()
    w.previewed.clear()
    MainWindow._on_event(w, {"type": events.IMAGE, "images": [aid]})
    ok(w.chat.images == [[aid]], f"附件 id 交给聊天流出缩略，实际 {w.chat.images}")
    ok(len(w.previewed) == 1 and w.previewed[0][0] == attach.local_path(aid)
       and w.previewed[0][3] == "image" and w.previewed[0][4] is True,
       f"第一张送右栏自动让位预览，实际 {w.previewed}")
    # 全是失效 id：不出缩略、不硬送右栏
    w.chat.images.clear()
    w.previewed.clear()
    MainWindow._on_event(w, {"type": events.IMAGE, "images": ["deadbeef01234567"]})
    ok(w.chat.images == [["deadbeef01234567"]], "失效 id 照样转交聊天流（由它判空跳过）")
    ok(w.previewed == [], "失效附件不硬送右栏预览")

    print("\n[6] 同一个文件只出一张卡")
    chat = ChatView()
    n0 = len(chat.findChildren(ArtifactCard))
    chat.append_artifact("C:/x/a.md", "a.md", 10)
    chat.append_artifact("C:/x/a.md", "a.md", 10)
    chat.append_artifact("C:/x/b.md", "b.md", 20)
    cards = chat.findChildren(ArtifactCard)
    ok(len(cards) - n0 == 2, f"两次同路径 + 一次新路径 = 两张，实际 {len(cards) - n0}")
    chat.reset()
    chat.append_artifact("C:/x/a.md", "a.md", 10)
    ok(len(chat.findChildren(ArtifactCard)) - n0 == 1, "reset 之后同一个文件能再出卡")

    print("\n[6b] 同一轮两张卡：都挂在正文下面、按钮上面")
    chat2 = ChatView()
    chat2.resize(600, 400)
    chat2.append_user("写两个文件")
    chat2.append_delta("写好了两个。")
    chat2.append_artifact("C:/x/1.md", "1.md", 10)
    chat2.append_artifact("C:/x/2.md", "2.md", 20)
    cards2 = chat2.findChildren(ArtifactCard)
    ok(len(cards2) == 2, f"两张卡，实际 {len(cards2)}")
    if len(cards2) == 2:
        p1, p2 = cards2[0].parent(), cards2[1].parent()
        ok(p1 is p2, "两张挂在同一个 BotRow 里（第二张没掉到按钮下面）")
        ok(p1 is chat2._round_bot, "挂的就是这一轮的回复")
        bot = chat2._round_bot
        idx = [bot.layout().indexOf(c) for c in cards2]
        bar_i = bot.layout().indexOf(bot._bar)
        ok(all(0 < i < bar_i for i in idx), f"两张都在操作行之前，实际位置 {idx} < {bar_i}")

    print("\n[7] 卡片内容：名字、大小、路径、角标")
    c = ArtifactCard(str(f), "报告.md", 1536)
    texts = [lb.text() for lb in c.findChildren(cv.QLabel)]
    ok("报告.md" in texts, "显示文件名")
    ok("1.5 KB" in texts, f"显示大小，实际 {texts}")
    ok(str(f) in texts, "显示完整路径（提示要看得到才能核对）")
    ok(c.toolTip() == str(f), "悬停也是路径")
    ok(cv._size_text(500) == "500 B", f"500 字节 → {cv._size_text(500)!r}")
    ok(cv._size_text(3 * 1024 * 1024) == "3.0 MB", f"3MB → {cv._size_text(3 * 1024 * 1024)!r}")

    print("\n[8] 角标按后缀认字")
    cases = {"a.md": "文", "a.py": "码", "a.png": "图", "a.pdf": "页", "a.zip": "件", "a": "件",
             "配音.wav": "音", "歌.mp3": "音", "片.mp4": "影", "片.mov": "影"}
    for nm, want in cases.items():
        got = cv._kind_badge(nm)
        ok(got == want, f"{nm} → {got}（要 {want}）")

    print("\n[9] 点一下真的去开文件（这里换掉系统唤起来记账）")
    started, popped = [], []
    real_startfile, real_popen = artifacts._startfile, artifacts._popen

    def fake_startfile(p):
        started.append(p)

    def fake_popen(argv):
        popped.append(argv)

        class _P:
            pass

        return _P()

    artifacts._startfile = fake_startfile
    artifacts._popen = fake_popen
    try:
        ArtifactCard(str(f), "报告.md", 10).open()
    finally:
        artifacts._startfile = real_startfile
        artifacts._popen = real_popen
    ok(started == [str(f)], f"startfile 传了本地文件路径，实际 {started}")
    ok(not popped, "startfile 成功就不走 explorer 兜底")

    print("\n[9b] open_file 内核：前置拦截 + 降级兜底 + 双失败记账")
    ok(artifacts.open_file("")[0] is False, "空路径先拦下，不喊系统")
    ok(artifacts.open_file("不存在.md")[0] is False, "文件不在盘上先拦下")

    def boom(p):
        raise OSError("spawn 炸了")

    artifacts._startfile = boom
    artifacts._popen = fake_popen
    try:
        ok(artifacts.open_file(str(f))[0] is True, "startfile 炸了退 explorer 兜住")
        ok(popped and popped[0][0] == "explorer.exe", f"兜底走 explorer，实际 {popped}")
    finally:
        artifacts._startfile = real_startfile
        artifacts._popen = real_popen

    def boom_popen(argv):
        raise OSError("explorer 也炸了")

    artifacts._startfile = boom
    artifacts._popen = boom_popen
    try:
        ok(artifacts.open_file(str(f))[0] is False, "两条通道都炸判失败")
    finally:
        artifacts._startfile = real_startfile
        artifacts._popen = real_popen

    print("\n[10] 样式在（浅深两套都得有，否则深色模式露白底）")
    from ui import theme

    for sch in ("light", "dark"):
        theme.force(sch)
        q = theme.qss()
        ok("artifactCard" in q and "artifactBadge" in q and "artifactName" in q,
           f"{sch} 有三条产物卡样式")

    print(f"\n{PASS} 过 / {FAIL} 挂")
    return 0 if not FAIL else 1


try:
    code = main()
finally:
    shutil.rmtree(tmp_root, ignore_errors=True)

sys.exit(code)
