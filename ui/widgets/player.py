"""右栏里的播放位：视频给画面，音频给一张「正在响」的脸，底下一条控制行。

为什么自己写而不调系统播放器：用户要的是「在右栏里看一眼/听一耳朵」，
弹一个 PotPlayer 出来会把刚建立的三栏版式顶掉。而 QtMultimedia 随 PySide6
一起装好了（QtMultimediaWidgets + windowsmedia/ffmpeg 两个后端插件），
零新增依赖、零额度。

**能力边界写在脸上**：放不了就报错、退回「用系统打开」，不做静默失败。
实测（2026-12-21，本机 venv 6.12.1）：
  mp4 H.264/AAC 720p·1080p·4K  能放
  mp4 HEVC（系统无 HEVC 扩展）  能放（ffmpeg 软解，吃 CPU）
  mp3 / wav / AAC               能放，且是实时的
  AV1                           未验（本机没有 AV1 编码器做样片）

音频不画波形：波形要额外解码一遍采样点，右栏 380 宽也看不出什么，
一条进度条 + 时间已经够「听一耳朵」了。
"""
from pathlib import Path

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer, QVideoSink
from PySide6.QtWidgets import (QHBoxLayout, QLabel, QPushButton, QSlider,
                               QStackedWidget, QVBoxLayout, QWidget)

from ui.widgets.chat_view import _kind_badge, _mmss
from ui.widgets.fit import FitLabel


class MediaPane(QWidget):
    """一件音频/视频的播放位。**只放一件**：换文件就换源，不留第二条播放器。"""

    failed = Signal(str)          # 放不了：报一句话，让上层退回「用系统打开」

    def __init__(self, parent=None):
        super().__init__(parent)
        self.path = ""
        self.kind = ""
        self._seeking = False

        self.player = QMediaPlayer(self)
        self.sound = QAudioOutput(self)
        self.sound.setVolume(0.8)
        self.player.setAudioOutput(self.sound)

        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(6)

        # 画面 / 音频脸：二选一
        # 画面**不用 QVideoWidget**：它是独立的合成层，`grab()` 拿不到（截出来全黑），
        # 而且缩放行为不归我们管。改成自己收 QVideoSink 的帧、塞进 FitLabel——
        # 跟图片预览同一套缩放逻辑，截图能截到，窄了也不会横向溢出。
        self.stack = QStackedWidget(self)
        self.video = FitLabel(self)
        self.video.setAlignment(Qt.AlignHCenter | Qt.AlignTop)
        self.video.setMinimumHeight(120)
        self.sink = QVideoSink(self)
        self.sink.videoFrameChanged.connect(self._on_frame)
        self.player.setVideoSink(self.sink)

        self.face = QLabel("", self)
        self.face.setObjectName("mediaFace")
        self.face.setAlignment(Qt.AlignCenter)
        self.face.setFixedSize(120, 120)     # 一块牌子，不是一整面墙
        # 音频没有画面，但不该让一块色块铺满右栏——居中立一块牌子就够
        self.face_box = QWidget(self)
        fb = QVBoxLayout(self.face_box)
        fb.setContentsMargins(0, 0, 0, 0)
        fb.addStretch(1)
        fh = QHBoxLayout()
        fh.addStretch(1)
        fh.addWidget(self.face)
        fh.addStretch(1)
        fb.addLayout(fh)
        fb.addStretch(1)
        self.stack.addWidget(self.video)
        self.stack.addWidget(self.face_box)
        v.addWidget(self.stack, 1)

        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)

        self.btn_play = QPushButton("播放", self)
        self.btn_play.setObjectName("previewBtn")
        self.btn_play.setCursor(Qt.PointingHandCursor)
        self.btn_play.setFixedSize(46, 24)
        self.btn_play.setToolTip("播放 / 暂停（空格也行）")
        self.btn_play.clicked.connect(self.toggle)
        row.addWidget(self.btn_play)

        self.seek = QSlider(Qt.Horizontal, self)
        self.seek.setObjectName("mediaSeek")
        self.seek.setRange(0, 0)
        self.seek.setCursor(Qt.PointingHandCursor)
        self.seek.sliderPressed.connect(self._grab_seek)
        self.seek.sliderReleased.connect(self._drop_seek)
        self.seek.sliderMoved.connect(self._preview_seek)
        row.addWidget(self.seek, 1)

        self.clock = QLabel("0:00 / 0:00", self)
        self.clock.setObjectName("previewInfo")
        row.addWidget(self.clock)

        self.btn_mute = QPushButton("静音", self)
        self.btn_mute.setObjectName("previewBtn")
        self.btn_mute.setCursor(Qt.PointingHandCursor)
        self.btn_mute.setFixedSize(40, 24)
        self.btn_mute.setToolTip("静音 / 恢复")
        self.btn_mute.clicked.connect(self.toggle_mute)
        row.addWidget(self.btn_mute)

        v.addLayout(row)

        self.player.positionChanged.connect(self._on_pos)
        self.player.durationChanged.connect(self._on_dur)
        self.player.playbackStateChanged.connect(self._on_state)
        self.player.errorOccurred.connect(self._on_error)

    # ---------- 装 ----------

    def load(self, path: str, kind: str = "") -> None:
        self.path = str(path or "")
        self.kind = kind or ("video" if Path(self.path).suffix.lower() in
                             (".mp4", ".mkv", ".mov", ".webm", ".avi", ".m4v")
                             else "audio")
        if self.kind == "video":
            self.stack.setCurrentWidget(self.video)
            self.video.set_source(None)          # 上一个文件的最后一帧不该留在这儿
        else:
            self.face.setText(_kind_badge(Path(self.path).name) or "音")
            self.stack.setCurrentWidget(self.face_box)
        self.clock.setText("0:00 / 0:00")
        self.seek.setRange(0, 0)
        self.player.setSource(QUrl.fromLocalFile(self.path))
        self.player.play()               # 点开就想看/听，不让人再点一次

    def stop(self) -> None:
        """收声、断源。右栏换件、回进度页、换会话都得走这儿。"""
        self.player.stop()
        self.player.setSource(QUrl())
        self.path = ""

    # ---------- 控制 ----------

    def toggle(self) -> None:
        if self.player.playbackState() == QMediaPlayer.PlayingState:
            self.player.pause()
            return
        # 放完了再点 ▶ 该从头放，不然按下去没反应，像坏了
        dur = self.player.duration()
        if dur and self.player.position() >= dur - 50:
            self.player.setPosition(0)
        self.player.play()

    def toggle_mute(self) -> None:
        m = not self.sound.isMuted()
        self.sound.setMuted(m)
        self.btn_mute.setText("开声" if m else "静音")

    def _grab_seek(self) -> None:
        self._seeking = True

    def _drop_seek(self) -> None:
        self._seeking = False
        self.player.setPosition(self.seek.value())

    def _preview_seek(self, v: int) -> None:
        self._seeking = True
        self.clock.setText(f"{_mmss(v)} / {_mmss(self.player.duration())}")

    # ---------- 回话 ----------

    def _on_pos(self, pos: int) -> None:
        if not self._seeking:
            self.seek.setValue(pos)
        self.clock.setText(f"{_mmss(pos)} / {_mmss(self.player.duration())}")

    def _on_dur(self, dur: int) -> None:
        if not self._seeking:
            self.seek.setRange(0, max(0, dur))
        self.clock.setText(f"{_mmss(self.player.position())} / {_mmss(dur)}")

    def _on_state(self, st) -> None:
        playing = st == QMediaPlayer.PlayingState
        self.btn_play.setText("暂停" if playing else "播放")

    def _on_frame(self, frame) -> None:
        if frame.isValid():
            self.video.set_source(QPixmap.fromImage(frame.toImage()))

    def _on_error(self, err, text: str) -> None:
        if err == QMediaPlayer.NoError:
            return
        self.failed.emit(text or str(err))
