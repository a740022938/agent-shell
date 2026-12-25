"""右栏预览 + 「进度让位」（第七十七刀）。

用户口径：
- 「右边可以默认宽度也可以鼠标自由大小」——能拖，默认 380，不做 0 宽一开局
- 「视频，图片，音频。文件等等，可以暂时用电脑自带的打开」——不内嵌播放器
- 「生文件的时候，让他自动最小化，放在角落，点击再展开」——进度收成角标，点回进度

这里盯四件事：
1. 三种长相各自到位（图给图、文本给字、其余给徽标+「用系统打开」），且互不重叠
2. 另存为：真复制一份出去，返回落点
3. 产物卡：单击只送预览（不弹窗），双击才开系统程序
4. 主窗口：出产物 → 右栏换预览、底行出角标 `▤ 1/3`；点角标/✕ → 回进度；
   用户手动回进度后，这一轮后面的产物不再抢画面；下一条消息重新放行

跑法：venv\\Scripts\\python.exe tests\\test_preview.py
"""
from __future__ import annotations

import os
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")      # 不弹窗

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import Qt                                    # noqa: E402
from PySide6.QtGui import QColor, QPainter, QPixmap              # noqa: E402
from PySide6.QtTest import QTest                                 # noqa: E402
from PySide6.QtWidgets import QApplication                       # noqa: E402

from core import artifacts                                        # noqa: E402
from ui.widgets.chat_view import ArtifactCard                    # noqa: E402
from ui.widgets.preview import PreviewPanel                      # noqa: E402

app = QApplication.instance() or QApplication([])

PASS = FAIL = 0


def ok(cond, what: str) -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ok   {what}")
    else:
        FAIL += 1
        print(f"  FAIL {what}")


tmp = Path(tempfile.mkdtemp(prefix="preview-test-"))


def make_image(name: str = "样图.png", w: int = 640, h: int = 400) -> Path:
    pm = QPixmap(w, h)
    pm.fill(QColor("#3366cc"))
    p = QPainter(pm)
    p.fillRect(0, 0, w // 2, h // 2, QColor("#cc3366"))
    p.end()
    f = tmp / name
    pm.save(str(f))
    return f


print("\n[1] 图片：主位放图，别的都不占地方")
img = make_image()
pv = PreviewPanel()
pv.resize(380, 600)
pv.show_artifact(str(img), "样图.png", img.stat().st_size, "image")
app.processEvents()
ok(pv.kind == "image", "按后缀认成图")
ok(not pv.image.isHidden() and pv.image.pixmap() is not None
   and not pv.image.pixmap().isNull(), "图真画上去了")
ok(pv.badge.isHidden() and pv.text.isHidden(), "徽标和文本框都收着（主位只有一个）")
ok(pv.hint.isHidden(), "没有多余提示语")
ok("640×400" in pv.info.text(), f"信息行报了原尺寸：{pv.info.text()}")
ok(str(img) in pv.info.text(), "路径也在，找文件不用猜")
ok(pv.title.text() == "样图.png", "标题是文件名")

print("\n[2] 文本/代码：直接给字，不为一行字去开记事本")
md = tmp / "说明.md"
md.write_text("# 标题\n\n正文一行\n", encoding="utf-8")
pv.show_artifact(str(md), "说明.md", md.stat().st_size, "")
app.processEvents()
ok(not pv.text.isHidden(), "文本框顶上来")
ok("正文一行" in pv.text.toPlainText(), "内容是原样的")
ok(pv.image.isHidden() and pv.badge.isHidden(), "图和徽标让位")
ok(pv.text.isReadOnly(), "只读——预览不是编辑器")

print("\n[3] 音视频：右栏自己播（第八十三刀）；放不了的编码退回「用系统打开」")
mp4 = tmp / "成片.mp4"
mp4.write_bytes(b"\x00" * 2048)                  # 假 mp4：必然放不出来
pv.show_artifact(str(mp4), "成片.mp4", 2048, "")
app.processEvents()
ok(not pv.media.isHidden(), "音视频有自己的播放位，不再只是给个徽标")
ok(pv.badge.isHidden() or pv.badge.text() == "影", "徽标要么收起、要么就是「影」")
# 报错是异步回来的（解码器要真去开文件），得等它回来，不能当场读
for _ in range(40):
    if not pv.hint.isHidden():
        break
    app.processEvents()
    time.sleep(0.05)
ok(not pv.hint.isHidden() and "系统" in pv.hint.text(),
   f"放不出来就明说并指路，实际 hint={pv.hint.text()!r}")
zipf = tmp / "包.zip"
zipf.write_bytes(b"PK\x03\x04" + b"\x00" * 512)
pv.show_artifact(str(zipf), "包.zip", zipf.stat().st_size, "")
app.processEvents()
ok(pv.badge.text() == "件", "压缩包给「件」")
ok("不装作能预览" in pv.hint.text(), "话说在前面")
ok(pv.media.isHidden(), "文件类不占播放位")

print("\n[4] 另存为：真复制一份出去，落点由调用方给")
target = tmp / "另存-副本.md"
pv.show_artifact(str(md), "说明.md", md.stat().st_size, "")
got = pv.save_as(str(target))
ok(got == str(target), f"返回落点 {got}")
ok(target.is_file() and target.read_text("utf-8") == md.read_text("utf-8"),
   "内容一字不差")
ok(md.is_file(), "原件还在（另存不是搬家）")

print("\n[5] Esc 收起来；空路径不折腾")
seen = {"n": 0}
pv.closed.connect(lambda: seen.__setitem__("n", seen["n"] + 1))
pv.show()
pv.setFocus()
QTest.keyClick(pv, Qt.Key_Escape)
app.processEvents()
ok(seen["n"] == 1, "Esc 发一次 closed")
pv2 = PreviewPanel()
ok(pv2.save_as(str(tmp / "x")) == "", "没装东西时不另存、不报错")

print("\n[6] 产物卡：单击送预览，双击开系统程序")
card = ArtifactCard(str(img), "样图.png", img.stat().st_size, "image")
calls = []
card.preview_requested.connect(lambda p, n, s, k: calls.append((p, n, s, k)))
opened = []
card.open = lambda: opened.append(1)
QTest.mouseClick(card, Qt.LeftButton)
app.processEvents()
ok(len(calls) == 1 and calls[0][0] == str(img), "单击把路径送出去了")
ok(calls[0][3] == "image" and calls[0][2] == img.stat().st_size, "名字/大小/档位一起带上")
ok(not opened, "单击**不**弹窗——挑的时候不该有窗口跳出来")
QTest.mouseDClick(card, Qt.LeftButton)
app.processEvents()
ok(len(opened) == 1, "双击才用系统程序打开（快速路留着）")

print("\n[7] 主窗口：出产物 → 右栏换预览、底行出角标")
from ui.main_window import MainWindow                            # noqa: E402
from core import events                                          # noqa: E402

w = MainWindow()
w.resize(1280, 900)
w.show()
app.processEvents()

ok(w.right_stack.currentWidget() is w.progress_page, "开机时右栏是进度")
ok(w.plan_badge.isHidden(), "进度页自己摆着的时候，角标是多余的装饰")

# 没排计划就出产物：进度页里还有定时任务/流程，这颗门必须照样出现
# （真机第一次试就撞上了：那轮只有两次工具调用、没有计划，预览一开就回不去）
w._on_event({"type": events.ARTIFACT, "path": str(img), "name": "样图.png",
             "size": img.stat().st_size, "kind": "image"})
app.processEvents()
ok(not w.plan_badge.isHidden(), "没计划也出角标——不然预览一开就回不到进度")
ok(w.plan_badge.text() == "▤ 进度", f"没数字就写「进度」，实际 {w.plan_badge.text()}")
w._show_progress(manual=False)
app.processEvents()
w._reset_preview()
app.processEvents()

w.plan.set_steps([{"text": "第一步", "state": "doing"},
                  {"text": "第二步", "state": "todo"},
                  {"text": "第三步", "state": "todo"}], "0/3")
app.processEvents()
ok(w.plan_badge.isHidden(), "还在进度页上，照样不显示")
w._preview_artifact(str(img), "样图.png", img.stat().st_size, "image", auto=True)
app.processEvents()
ok(not w.plan_badge.isHidden() and w.plan_badge.text() == "▤ 0/3",
   f"有步骤就带数：{w.plan_badge.text()}")

w._on_event({"type": events.ARTIFACT, "path": str(img), "name": "样图.png",
             "size": img.stat().st_size, "kind": "image"})
app.processEvents()
ok(w.right_stack.currentWidget() is w.preview, "出产物 → 右栏自动让给预览")
ok(w.preview.path == str(img), "预览里的就是这件")
ok(w.split.sizes()[2] >= 200, "右栏有宽度（默认/自动补宽都算）")

print("\n[8] 点角标 / ✕ → 回进度；这一轮不再被抢")
QTest.mouseClick(w.plan_badge, Qt.LeftButton)
app.processEvents()
ok(w.right_stack.currentWidget() is w.progress_page, "点角标回到进度")
ok(w._preview_pinned, "记住了：这一轮他自己选的进度")

w._on_event({"type": events.ARTIFACT, "path": str(md), "name": "说明.md",
             "size": md.stat().st_size, "kind": ""})
app.processEvents()
ok(w.right_stack.currentWidget() is w.progress_page,
   "同一轮又来一件：画面不抢，只当没发生（进度还在这儿）")

w._preview_pinned = False        # 等同下一条消息开始（_send_text 里就干这个）
w.preview.closed.emit()
app.processEvents()
ok(w.right_stack.currentWidget() is w.progress_page, "✕ 也回进度")
ok(w._preview_pinned, "✕ 同样算「这一轮别再抢」")

print("\n[9] 右栏被拖成 0 时，产物来了要能自己长回来")
w._preview_pinned = False
w.split.setSizes([190, 1090, 0])
app.processEvents()
w._on_event({"type": events.ARTIFACT, "path": str(img), "name": "样图.png",
             "size": img.stat().st_size, "kind": "image"})
app.processEvents()
ok(w.split.sizes()[2] >= 200, f"自动补宽到 {w.split.sizes()[2]}")
ok(w.right_stack.currentWidget() is w.preview, "而且真停在预览上")

print("\n[10] 换会话：预览清干净，右栏回进度")
w._reset_preview()
app.processEvents()
ok(w.preview.path == "" and w.preview.info.text() == "", "上一场的文件不留在右栏")
ok(w.right_stack.currentWidget() is w.progress_page, "右栏回默认态")
ok(not w._preview_pinned, "让位记录也归零")
ok(w.last_seen.isHidden(), "没看过东西时，「上次看的」不出现")

print("\n[11] 回看：产物卡滚出屏幕后，还能从进度页回到那一件")
w._preview_artifact(str(md), "说明.md", md.stat().st_size, "", auto=True)
app.processEvents()
ok(w.last_seen.isHidden(), "正在看预览时，那行不占地方（眼前就是它）")

w._show_progress(manual=True)
app.processEvents()
ok(not w.last_seen.isHidden(), "回到进度后，那行出现了")
ok("说明.md" in w.last_seen.text(), f"写的正是刚才那件：{w.last_seen.text()}")

QTest.mouseClick(w.last_seen, Qt.LeftButton)
app.processEvents()
ok(w.right_stack.currentWidget() is w.preview, "点一下回到预览")
ok(w.preview.path == str(md), "还是刚才那件，没被重装的空壳")
ok(w.last_seen.isHidden(), "回来了它就收起来（同一件事不说两遍）")
ok(not w.plan_badge.isHidden(), "底栏角标随之接手")

w._reset_preview()
app.processEvents()
ok(w.last_seen.isHidden(), "换会话后那行也得消失（上一场的文件已经不在右栏）")

print("\n[12] 产物失效：文件被外部删掉后不显示回门，回看清引用回进度")
lost = tmp / "会被删掉.md"
lost.write_text("临时内容\n", encoding="utf-8")
w._preview_artifact(str(lost), "会被删掉.md", lost.stat().st_size, "", auto=True)
app.processEvents()
w._show_progress(manual=True)
app.processEvents()
ok(not w.last_seen.isHidden(), "文件还在时回门照常出现")
lost.unlink()                                  # 外部删掉 / 移走
ok(not w.preview.exists(), "文件被删后 exists 判失效")
w._sync_plan_badge()
ok(w.last_seen.isHidden(), "失效件不再显示「上次看的」回门")
w._back_to_preview()
app.processEvents()
ok(w.right_stack.currentWidget() is w.progress_page, "失效不翻断源，回进度页")
ok(w.preview.path == "", "回看时清掉断源引用")

print("\n[13] 装件时路径已不存在：明说失效，不装主位、不静默失败")
pv3 = PreviewPanel()
pv3.show_artifact(str(tmp / "压根没有.md"), "压根没有.md", 0, "")
app.processEvents()
ok(not pv3.exists(), "不存在的路径判失效")
ok(not pv3.hint.isHidden() and "不存在" in pv3.hint.text(),
   f"明说文件已不存在：{pv3.hint.text()!r}")
ok(pv3.image.isHidden() and pv3.text.isHidden() and pv3.media.isHidden(),
   "失效件不占图 / 文本 / 播放位")

print("\n[14] 预览「打开」走统一唤起，路径传对；双通道都炸就把原因亮在提示区")
opened = []
real_sf, real_pop = artifacts._startfile, artifacts._popen


def fake_sf(p):
    opened.append(p)


def fake_pop(argv):
    opened.append(argv)

    class _P:
        pass

    return _P()


artifacts._startfile = fake_sf
artifacts._popen = fake_pop
pv4 = PreviewPanel()
pv4.show_artifact(str(md), "说明.md", md.stat().st_size, "")
pv4.open_file()
artifacts._startfile = real_sf
artifacts._popen = real_pop
ok(opened == [str(md)], f"预览打开把本地路径交给 startfile，实际 {opened}")


def boom(p):
    raise OSError("spawn 炸了")


def boom_pop(argv):
    raise OSError("explorer 也炸了")


artifacts._startfile = boom
artifacts._popen = boom_pop
pv4.open_file()
artifacts._startfile = real_sf
artifacts._popen = real_pop
ok(not pv4.hint.isHidden() and "起不来" in pv4.hint.text(),
   f"唤起失败在提示区亮原因：{pv4.hint.text()!r}")

print(f"\n{'=' * 46}\n通过 {PASS} / 失败 {FAIL}\n{'=' * 46}")
sys.exit(1 if FAIL else 0)
