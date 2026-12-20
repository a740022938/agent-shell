"""右栏播放位（第八十三刀）：音频/视频在右栏里直接放。

用户口径：「视频，图片，音频。文件等等，可以暂时用电脑自带的打开」——
「暂时」到期了：QtMultimedia 本来就在 venv 里（实测能放 H.264/HEVC/MP3/WAV/AAC），
接上就是零新装、零额度。

这里盯六件事：
1. 装一件音频就开始走（position 真的在涨，不是空转）
2. 暂停 / 继续 / 静音 / 拖进度 都动得起来
3. 换件、回进度页、换会话都收声（不能「关不掉」）
4. 放不出来的编码 → failed → 退回「用系统打开」，不留黑屏
5. 全场只许一处出声：卡片开始播时右栏让位（_hush_hook）
6. 回进度页再回来，音视频重新装源（不重装就是黑框、按播放没反应）

跑法：venv\\Scripts\\python.exe tests\\test_media_play.py
"""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
import time
import wave
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")      # 不弹窗

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

PASS = FAIL = 0


def ok(cond, what: str) -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ok   {what}")
    else:
        FAIL += 1
        print(f"  FAIL {what}")


TMP = Path(tempfile.mkdtemp(prefix="mediaplay-test-"))


def make_wav(name: str = "配音.wav", secs: float = 1.0) -> Path:
    """自己造一段静音 wav：测试不该依赖用户某个音频文件还在不在。"""
    p = TMP / name
    with wave.open(str(p), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(b"\x00\x00" * int(16000 * secs))
    return p


from PySide6.QtCore import Qt, QEventLoop, QTimer               # noqa: E402
from PySide6.QtMultimedia import QMediaPlayer                    # noqa: E402
from PySide6.QtTest import QTest                                 # noqa: E402
from PySide6.QtWidgets import QApplication                       # noqa: E402

from core import config                                          # noqa: E402
from ui.widgets import chat_view                                 # noqa: E402
from ui.widgets.player import MediaPane                          # noqa: E402
from ui.widgets.preview import PreviewPanel                      # noqa: E402

app = QApplication.instance() or QApplication([])


def pump(secs: float = 0.6) -> None:
    """跑一小会儿事件循环——播放是异步的，不转就永远是 0。"""
    loop = QEventLoop()
    QTimer.singleShot(int(secs * 1000), loop.quit)
    loop.exec()


wav = make_wav(secs=3.0)          # 3 秒：够验暂停/继续，又不至于拖慢测试
print("\n[1] 装上就放：位置真的在涨")
mp = MediaPane()
mp.resize(360, 300)
mp.show()
mp.load(str(wav), "audio")
pump(0.8)
pos = mp.player.position()
ok(mp.player.playbackState() == QMediaPlayer.PlayingState, "状态是「在播」")
ok(pos > 0, f"位置走到了 {pos} ms")
ok(mp.btn_play.text() == "暂停", "按钮变成暂停")
ok("/" in mp.clock.text() and mp.clock.text() != "0:00 / 0:00",
   f"时间在走：{mp.clock.text()}")
ok(mp.seek.maximum() > 0, f"进度条拿到了时长 {mp.seek.maximum()}")
ok(mp.stack.currentWidget() is mp.face_box, "音频给「脸」不给画面")
ok(mp.face.text() == "音", f"脸上写着类型，实际 {mp.face.text()!r}")

print("\n[2] 暂停 / 继续 / 静音 / 拖进度")
mp.toggle()
pump(0.2)
ok(mp.player.playbackState() == QMediaPlayer.PausedState, "再点一下停")
ok(mp.btn_play.text() == "播放", "按钮回到播放")
p0 = mp.player.position()
pump(0.3)
ok(mp.player.position() == p0, "暂停时位置不动")
mp.toggle()
pump(0.3)
ok(mp.player.playbackState() == QMediaPlayer.PlayingState, "还能再放")
mp.seek.setValue(500)
mp._drop_seek()
pump(0.2)
ok(mp.player.position() >= 480, f"拖到 0.5s 真的到了 {mp.player.position()}ms")
mp.toggle_mute()
ok(mp.sound.isMuted() and mp.btn_mute.text() == "开声", "静音")
mp.toggle_mute()
ok(not mp.sound.isMuted() and mp.btn_mute.text() == "静音", "恢复")

print("\n[3] 收声：换件 / 停")
mp.stop()
ok(mp.player.playbackState() == QMediaPlayer.StoppedState, "停了")
ok(not mp.path and mp.player.source().isEmpty(), "源也断了（不然还在偷偷缓冲）")

print("\n[4] 预览面板：音视频占主位，别的让位；放不了就退回「系统打开」")
pv = PreviewPanel()
pv.resize(380, 600)
pv.show()
pv.show_artifact(str(wav), "配音.wav", wav.stat().st_size, "audio")
pump(0.5)
ok(not pv.media.isHidden(), "播放位顶上来")
ok(pv.image.isHidden() and pv.text.isHidden() and pv.badge.isHidden(),
   "图/文本/徽标都让位")
ok(pv.media.player.playbackState() == QMediaPlayer.PlayingState, "点开就出声")

bad = TMP / "坏片.mp4"
bad.write_bytes(b"\x00" * 512)
pv.show_artifact(str(bad), "坏片.mp4", 512, "video")
pump(0.8)
ok(not pv.hint.isHidden() and "系统" in pv.hint.text(),
   f"坏文件要说人话并指路：{pv.hint.text()!r}")
ok(not pv.badge.isHidden() and pv.badge.text() == "影", "退回徽标，不装能播")
ok(pv.media.player.playbackState() != QMediaPlayer.PlayingState, "坏文件别在那儿空转")

print("\n[5] 换件就收声（图/文本不该还挂着上一段音频）")
pv.show_artifact(str(wav), "配音.wav", wav.stat().st_size, "audio")
pump(0.4)
png = TMP / "图.png"
from PySide6.QtGui import QColor, QPixmap                        # noqa: E402
pm = QPixmap(80, 60)
pm.fill(QColor("#3366cc"))
pm.save(str(png))
pv.show_artifact(str(png), "图.png", png.stat().st_size, "image")
pump(0.2)
ok(pv.media.isHidden() and not pv.media.path, "音频收声、断源")
ok(pv.media.player.playbackState() != QMediaPlayer.PlayingState, "确实不响了")

print("\n[6] 全场只许一处出声：卡片开始播 → 右栏让位")
calls = []
chat_view.set_hush_hook(lambda: calls.append(1))
chat_view._hush(object())                 # 装作有张卡接管了播放
ok(calls, "钩子被叫到了（主窗口就是这样把右栏按停的）")
chat_view.set_hush_hook(None)

print("\n[7] 主窗口：出音频 → 右栏播；回进度页收声；「上次看的」回来重新装源")
REAL = (config.CONFIG_DIR, config.CONFIG_FILE, config.DATA_DIR)
config.CONFIG_DIR = TMP
config.CONFIG_FILE = TMP / "config.json"
config.DATA_DIR = TMP / "data"

from ui.main_window import MainWindow                             # noqa: E402

w = MainWindow()
w.resize(1280, 900)
w.show()
app.processEvents()
w._preview_artifact(str(wav), "配音.wav", wav.stat().st_size, "audio", auto=True)
pump(0.5)
ok(w.right_stack.currentWidget() is w.preview, "右栏切到预览")
ok(w.preview.media.player.playbackState() == QMediaPlayer.PlayingState, "在放")
w._show_progress(manual=True)
pump(0.2)
ok(w.preview.media.player.playbackState() != QMediaPlayer.PlayingState, "回进度页就收声")
ok(not w.preview.media.path, "连源也断了")
w._back_to_preview()
pump(0.3)
ok(w.preview.media.path == str(wav), "回来时重新装上了源")
ok(w.preview.media.player.playbackState() != QMediaPlayer.PlayingState,
   "重装但不自动播（接着响会吓人）")
w.close()
app.processEvents()

config.CONFIG_DIR, config.CONFIG_FILE, config.DATA_DIR = REAL
print(f"\n{PASS}/{PASS + FAIL} 通过，{FAIL} 失败")
shutil.rmtree(TMP, ignore_errors=True)
sys.exit(1 if FAIL else 0)


