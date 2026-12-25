"""多媒体产物：图能看、声能听、影能认。

考三件事，各管一段，互不牵连：

  标记  —— core/artifacts.py 认不认 __ART__、会不会误认日志里的「产物：」
  记账  —— 工具回执里的产物有没有变成卡，标记行有没有从回灌文本里剥掉
  长相  —— 三种卡长对了没：图有缩略、音有播放条、影有封面位

界面全走 offscreen，不出声（音频只 build 不 play——测试不该占着音箱）。
跑法：venv\\Scripts\\python.exe tests\\test_artmedia.py
"""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QSlider   # noqa: E402

from core import artifacts, events                                        # noqa: E402
from core.agent import Agent                                              # noqa: E402
from ui.widgets import chat_view as cv                                    # noqa: E402
from ui.widgets.chat_view import ArtifactCard, ChatView                    # noqa: E402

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
    def __init__(self):
        self.evs = []

    def emit(self, ev):
        self.evs.append(ev)


def bare_agent():
    a = Agent.__new__(Agent)
    h = Hub()
    a.emit = h.emit
    return a, h


tmp_root = Path(tempfile.mkdtemp(prefix="artmedia_"))


def make(name: str, data: bytes = b"x" * 32) -> Path:
    p = tmp_root / name
    p.write_bytes(data)
    return p


def main() -> None:
    print("\n[1] 分档：后缀 → 卡的种类")
    cases = {"a.png": "image", "b.JPG": "image", "c.webp": "image",
             "d.wav": "audio", "e.mp3": "audio", "f.m4a": "audio",
             "g.mp4": "video", "h.MKV": "video",
             "i.md": "file", "j.py": "file", "k": "file"}
    for nm, want in cases.items():
        got = artifacts.kind_of(nm)
        ok(got == want, f"{nm} → {got}（要 {want}）")

    print("\n[2] 标记：只认 __ART__，不认日志里那种「产物：」")
    wav = make("配音.wav")
    text = (f"【tts_speak】成功，用时 12.3s\n"
            f"产物（可以直接用绝对路径引用）：\n  {wav}\n"
            f"__ART__ {wav}\n")
    got = artifacts.scan(text)
    ok(got == [str(wav)], f"捞出一条，实际 {got}")

    decoy = ("输出：检测到 3 个边框\n产物：C:\\不存在\\假.wav\n"
             "成片：D:\\x\\y.mp4\n")
    ok(artifacts.scan(decoy) == [], "裸的产物/成片/输出行一律不认（会误报）")

    png = make("图.png")
    ok(artifacts.scan(f'__ART__ "{png}"') == [str(png)], "带引号也认（脚本爱给路径加引号）")
    ok(artifacts.scan(f"__ART__ {png}\n__ART__ {png}") == [str(png)], "同一行重复只算一条")

    print("\n[3] 剥标记：回灌给模型的文本里不该有协议噪音")
    body = artifacts.strip(text)
    ok("__ART__" not in body, "标记没了")
    ok(str(wav) in body, "正文那句「产物：路径」还在——模型要知道东西落在哪")
    ok(body.startswith("【tts_speak】"), "其余行没被动")

    print("\n[4] 挑：文件不在盘上的不给（点不开的卡是噪音）")
    ghost = tmp_root / "没这个.wav"
    got = artifacts.pick(f"__ART__ {wav}\n__ART__ {ghost}")
    ok(len(got) == 1 and got[0]["path"] == str(wav), f"只留真实存在的，实际 {got}")
    if got:
        a = got[0]
        ok(a["name"] == "配音.wav", f"name = {a['name']!r}")
        ok(a["size"] == 32, f"size 按真实字节 = {a['size']}")
        ok(a["kind"] == "audio", f"kind = {a['kind']!r}")

    print("\n[4b] 不套越界检查：工具箱默认把成品丢在「桌面\\已处理」，那儿不在可访问目录里")
    outside = Path(tempfile.gettempdir()) / "artmedia_outside.wav"
    outside.write_bytes(b"z" * 8)
    try:
        got = artifacts.pick(f"__ART__ {outside}")
        ok(len(got) == 1, "目录外的产物照样出卡（不然多媒体一张都出不来）")
    finally:
        outside.unlink(missing_ok=True)

    print("\n[5] 记账：工具在回执里报的产物也变成卡")
    ag, hub = bare_agent()
    ag._emit_marked(text)
    q = ag.__dict__.get("_out_cards") or []
    ok(len(q) == 1, f"记了一条，实际 {len(q)}")
    ok(hub.evs == [], "当场不发，攒到收尾")
    if q:
        ok(q[0]["type"] == events.ARTIFACT, "type 是 artifact")
        ok(q[0]["kind"] == "audio", f"带 kind = {q[0]['kind']!r}")
        ok("tool" not in q[0] or not q[0]["tool"], "不从参数来的，不硬编一个 tool 名")

    print("\n[5b] 收尾统一发：还是「卡 → 完成」的顺序")
    from types import SimpleNamespace
    ag2, hub2 = bare_agent()
    ag2.session = SimpleNamespace(id="t")
    ag2._emit_marked(text)
    ag2._finish("完成")
    ok([x["type"] for x in hub2.evs] == [events.ARTIFACT, events.DONE],
       f"顺序对，实际 {[x['type'] for x in hub2.evs]}")
    ok("_out_cards" not in ag2.__dict__, "发完清账")

    print("\n[6] 图片卡：出缩略图，不只是一行字")
    png_path = make("大图.png")
    from PySide6.QtGui import QImage
    img = QImage(900, 600, QImage.Format_RGB32)
    img.fill(0x336699)
    img.save(str(png_path))
    c = ArtifactCard(str(png_path), "大图.png", png_path.stat().st_size)
    ok(c.kind == "image", f"kind = {c.kind}")
    thumb = c.findChild(QLabel, "artThumb")
    ok(thumb is not None, "有缩略图位")
    if thumb is not None and thumb.pixmap() is not None:
        s = thumb.pixmap().size()
        ok(s.width() <= 420 and s.height() <= 260,
           f"收进 420×260 以内，实际 {s.width()}×{s.height()}")
        ok(s.width() > 100, "又不是缩成一条线——宽度按图走")

    print("\n[7] 音频卡：播放按钮 + 进度条 + 时间")
    c = ArtifactCard(str(wav), "配音.wav", 32)
    ok(c.kind == "audio", f"kind = {c.kind}")
    btn = c.findChild(QPushButton, "artPlay")
    bar = c.findChild(QSlider, "artBar")
    ok(btn is not None and btn.text() == "▶", f"播放按钮在，字 = {btn.text() if btn else '（没）'!r}")
    ok(bar is not None, "进度条在")
    texts = [lb.text() for lb in c.findChildren(QLabel)]
    ok("0:00 / 0:00" in texts, f"时间显示在，实际 {texts}")
    ok(cv._mmss(187000) == "3:07", f"187 秒 → {cv._mmss(187000)!r}")
    ok(cv._mmss(0) == "0:00" and cv._mmss(-5) == "0:00", "负数不炸")

    print("\n[7b] 点法：单击送右栏预览，双击才拉系统程序（第七十七刀改的）")
    opened = []
    previews = []

    real_startfile, real_popen = artifacts._startfile, artifacts._popen

    def fake_startfile(p):
        opened.append(p)

    def fake_popen(argv):
        opened.append(argv)

        class _P:
            pass

        return _P()

    artifacts._startfile = fake_startfile
    artifacts._popen = fake_popen
    try:
        from PySide6.QtGui import QMouseEvent
        from PySide6.QtCore import QEvent, QPointF, Qt

        def click(widget, dbl=False):
            t = QEvent.MouseButtonDblClick if dbl else QEvent.MouseButtonPress
            ev = QMouseEvent(t, QPointF(2, 2), QPointF(2, 2), Qt.LeftButton,
                             Qt.LeftButton, Qt.NoModifier)
            (widget.mouseDoubleClickEvent if dbl else widget.mousePressEvent)(ev)

        c.preview_requested.connect(lambda p, n, s, k: previews.append(p))
        click(c)
        ok(opened == [], "单击音频卡不弹窗（要挑，窗一弹就没法挑了）")
        ok(previews == [c.path], "单击把这张送进右栏")
        click(c, dbl=True)
        ok(len(opened) == 1, "双击才开系统播放器")

        plain = ArtifactCard(str(Path(__file__)), "test_artmedia.py", 0)
        click(plain)
        ok(len(opened) == 1, "普通卡单击也不弹窗了")
        click(plain, dbl=True)
        ok(len(opened) == 2, "普通卡双击照样一步打开")
    finally:
        artifacts._startfile = real_startfile
        artifacts._popen = real_popen

    print("\n[8] 视频卡：封面位 + 明白的指引")
    mp4 = make("成片.mp4", b"fake")
    c = ArtifactCard(str(mp4), "成片.mp4", 4)
    ok(c.kind == "video", f"kind = {c.kind}")
    cover = c.findChild(QLabel, "artCover")
    ok(cover is not None and cover.text() == "▶", "有个播放三角的封面位")
    texts = [lb.text() for lb in c.findChildren(QLabel)]
    ok(any("系统播放器" in t for t in texts), f"说清了点一下会怎样，实际 {texts}")

    print("\n[9] 普通文件还是老样子（别为了多媒体把老卡改坏）")
    md = make("报告.md", "内容".encode("utf-8"))
    c = ArtifactCard(str(md), "报告.md", md.stat().st_size)
    ok(c.kind == "file", f"kind = {c.kind}")
    ok(c.findChild(QLabel, "artifactBadge") is not None, "角标还在")
    ok(c.cursor().shape() == cv.Qt.PointingHandCursor, "光标还是手")

    print("\n[10] ChatView.append_artifact 把 kind 传下去")
    chat = ChatView()
    chat.append_artifact(str(wav), "配音.wav", 32, "audio")
    cards = chat.findChildren(ArtifactCard)
    ok(len(cards) == 1 and cards[0].kind == "audio", "传 kind 生效")
    chat.reset()
    chat.append_artifact(str(mp4), "成片.mp4", 4)          # 不传，自己认
    cards = chat.findChildren(ArtifactCard)
    ok(len(cards) == 1 and cards[0].kind == "video", "不传 kind 也能按后缀认出来")

    print("\n[11] 转接器那一侧真的会打标记")
    src = (ROOT / "mcp" / "media_server.py").read_text(encoding="utf-8")
    ok("__ART__" in src, "media_server.py 里有标记")
    ok(artifacts.MARK.strip() == "__ART__", f"两边常量一致：{artifacts.MARK.strip()!r}")

    print("\n[12] 样式齐（浅深两套都要有，不然深色底上白字压白条）")
    from ui import theme

    for sch in ("light", "dark"):
        theme.force(sch)
        q = theme.qss()
        ok(all(k in q for k in ("#artThumb", "#artPlay", "#artBar", "#artCover")),
           f"{sch} 有四个新样式")

    print("\n[13] 播放器真能读出这段 wav 多长（不是个空壳按钮）")
    if cv.QMediaPlayer is None:
        ok(True, "这台机器没 QtMultimedia 后端，跳过（卡片会自动退回系统播放器）")
    else:
        import math
        import struct
        import wave

        real = tmp_root / "真配音.wav"
        rate, sec = 16000, 1.2
        with wave.open(str(real), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(rate)
            w.writeframes(b"".join(
                struct.pack("<h", int(12000 * math.sin(2 * math.pi * 440 * i / rate)))
                for i in range(int(rate * sec))))
        c = ArtifactCard(str(real), "真配音.wav", real.stat().st_size)
        ok(c._ensure_player(), "播放器建起来了")
        from PySide6.QtCore import QEventLoop, QTimer

        loop = QEventLoop()
        QTimer.singleShot(1500, loop.quit)      # 解码是异步的，给它一点时间
        loop.exec()
        ms = c._player.duration() if c._player else 0
        ok(ms > 900, f"读到时长了：{ms} ms（造的是 {int(sec * 1000)} ms）")
        ok(c._player.source().toLocalFile().endswith("真配音.wav"), "源设的是这个文件")
        c._player.stop()

    print("\n[14] 存盘摘要带上产物（不然重开会话，昨天的配音一张卡都不剩）")
    ag3, _ = bare_agent()
    ag3._emit_marked(text)
    d = ag3._ui_brief_data()
    ok(bool(d and d.get("arts")), f"摘要里有 arts：{d}")
    if d and d.get("arts"):
        ok(d["arts"][0]["path"] == str(wav), "路径存的是绝对路径")
        ok(d["arts"][0]["kind"] == "audio", "带 kind，重开不用再猜")

    ag4, _ = bare_agent()
    ok(ag4._ui_brief_data() is None, "什么都没干就返回 None，不往会话里塞空摘要")

    print("\n[15] 历史还原：卡回来；文件已删的不画")
    gone = tmp_root / "早删了.wav"
    chat = ChatView()
    chat.render_history([
        {"role": "user", "content": "配个音"},
        {"role": "assistant", "content": "好了。",
         "ui": {"arts": [
             {"path": str(wav), "name": "配音.wav", "size": 32, "kind": "audio"},
             {"path": str(gone), "name": "早删了.wav", "size": 1, "kind": "audio"}]}},
    ])
    cards = chat.findChildren(ArtifactCard)
    ok(len(cards) == 1, f"只重建真实存在的，实际 {len(cards)} 张")
    ok(bool(cards) and cards[0].kind == "audio", "重建出来的也是音频卡，不是一行字")

    chat2 = ChatView()
    chat2.render_history([{"role": "assistant", "content": "老会话，没有 ui 字段"}])
    ok(chat2.findChildren(ArtifactCard) == [], "老会话（改动前落的盘）不炸也不编卡")

    print(f"\n{PASS} 过 / {FAIL} 挂")
    return 0 if not FAIL else 1


try:
    code = main()
finally:
    shutil.rmtree(tmp_root, ignore_errors=True)

sys.exit(code)
