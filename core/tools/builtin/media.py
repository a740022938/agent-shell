"""音视频四件事：看元信息、抽帧给模型看、把说话转成字、把文字合成配音。

为什么分成四个工具、而不是一个大 `analyze_video`：
  模型自己知道这一轮要什么——只想报个帧率就调 `media_probe`（几十毫秒）；
  要「看看画面里发生了什么」才抽帧（每帧一张图，费上下文）；要「听听说了什么」才转写
  （CPU 上 30 倍速，但也比读文件慢）；要出旁白/解说才合成配音。合成一个工具，
  它每次都得全跑一遍，白花钱和时间。

抽出来的帧只在工作目录的 `.frames` 下堆着，是中间件不是产物，所以**不出产物卡**；
合成的配音 wav 落在产物目录，走音频产物卡。
"""
import re
import time
from pathlib import Path

from ... import artifacts, asr, config, convert, tts as tts_engine
from ... import media as _m
from ...readers import size_text
from .. import registry
from ..registry import resolve, tool

FRAME_W = 768          # 帧的长边。再大模型也看不细，只是白占上下文
MAX_FRAMES = 12
AUDIO_LIMIT = 600      # 一次最多转 10 分钟；再长就分段，别一口气把上下文塞满


def _frames_dir(stem: str) -> Path:
    base = Path(registry.WORK_DIR) / ".frames"
    stamp = time.strftime("%Y%m%d-%H%M%S") + f"-{int(time.time() * 1000) % 1000:03d}"
    d = base / f"{stem[:24] or 'media'}-{stamp}"
    d.mkdir(parents=True, exist_ok=True)
    return d


@tool(
    "media_probe",
    "读一个音视频 / 图片的**元信息**：时长、帧率、分辨率、编码、码率、有没有音轨、声道采样率。"
    "回答「这视频多少帧」「多长」「什么编码」这类问题用它——几十毫秒，不用解码。"
    "要看画面用 video_frames，要听说话用 audio_text。",
    {
        "type": "object",
        "properties": {"path": {"type": "string", "description": "媒体文件路径"}},
        "required": ["path"],
    },
    group="av",
    mode="read",
    par=True,
)
def media_probe(path: str) -> str:
    f = resolve(path)
    if not f.is_file():
        return f"文件不存在：{f}"
    try:
        info = _m.probe(f)
    except RuntimeError as e:
        return str(e)
    lines = [_m.summary(info), f"容器：{info.get('format') or '?'} · {size_text(info['size'])}"]
    if info.get("kind") == "video":
        bits = []
        if info.get("fps"):
            bits.append(f"帧率 {info['fps']} fps")
        if info.get("frames"):
            bits.append(f"总帧数 {info['frames']}")
        if info.get("duration"):
            bits.append(f"时长 {info['duration']:.3f} 秒")
        lines.append("· ".join(bits))
        lines.append("要看画面里的内容 → video_frames；要听里面说的什么 → audio_text"
                     if info.get("has_audio") else "没有音轨，声音那部分听不了，只能看画面")
        if info.get("rotation") in (90, 270) and info.get("raw_width"):
            lines.append(f"这是竖拍：文件里存的是 {info['raw_width']}×{info['raw_height']}，"
                         f"靠元数据转 {info['rotation']}° 才立起来。上面报的是转正之后的尺寸；"
                         "抽帧会自动摆正，别自己再转一次")
    elif info.get("kind") == "audio":
        lines.append(f"时长 {_m.human_time(info.get('duration'))} · 码率 "
                     f"{((info.get('abitrate') or 0) / 1000):.0f}kbps；要转文字 → audio_text")
    elif info.get("kind") == "image":
        lines.append("图片直接用 read_file 看（能看图 / 会 OCR），这里只是给你尺寸")
    return "\n".join(lines)


@tool(
    "video_frames",
    "从视频里**抽几帧图片给模型看**（按时间均匀取，每张左上角印着时间戳）。"
    "问「这段视频里发生了什么 / 画面怎么变的 / 有没有出现某某」就用它：抽完图会附给你，"
    "你直接看，别去猜。默认 6 帧；帧和帧之间会标「和上一帧几乎一样 / 明显变了」，"
    "另外还会附一张把所有帧并排的联系表——变化看那一张就够，别自己脑补顺序。"
    "只要时长帧率这类数字用 media_probe，别抽帧。",
    {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "视频文件路径"},
            "n": {"type": "integer", "description": "抽几帧，1~12，默认 6"},
            "start": {"type": "string", "description": "从第几秒开始，如 12 或 0:12，可省"},
            "end": {"type": "string", "description": "到第几秒结束，可省"},
            "width": {"type": "integer", "description": "每帧长边像素，默认 768（别超 1280）"},
            "sheet": {"type": "boolean", "description": "要不要多附一张并排联系表，默认要；只想细看单张时设 false"},
        },
        "required": ["path"],
    },
    group="av",
    mode="read",
    par=True,
)
def video_frames(path: str, n: int = 6, start: str = "", end: str = "",
                 width: int = FRAME_W, sheet: bool = True) -> str:
    f = resolve(path)
    if not f.is_file():
        return f"文件不存在：{f}"
    try:
        info = _m.probe(f)
    except RuntimeError as e:
        return str(e)
    if info.get("kind") == "image":
        return f"{f.name} 是图片，直接用 read_file 看就行，不用抽帧"
    if not info.get("width"):
        return f"{f.name} 里没有画面（只有音轨），抽不了帧；要听声音用 audio_text"
    dur = info.get("duration") or 0
    if dur <= 0:
        return f"{f.name} 读不出时长（可能损坏或是流式文件），抽帧没法定位"

    n = max(1, min(MAX_FRAMES, int(n or 6)))
    t0 = _m.parse_time(start)
    t1 = _m.parse_time(end)
    times = _m.sample_times(dur, n, t0 or 0.0, t1)
    try:
        got = _m.grab_frames(f, times, _frames_dir(f.stem), max(320, min(1280, int(width or FRAME_W))))
    except RuntimeError as e:
        return str(e)
    if not got:
        return f"{f.name} 一帧都没抽出来（ffmpeg 没报具体原因，可能文件头损坏）"

    _m.stamp_frames(got)
    diffs = _m.diff_hint(got)
    from ... import attach
    lines = [f"{_m.summary(info)}｜抽了 {len(got)} 帧（长边 {max(320, min(1280, int(width or FRAME_W)))}px）"]
    if sheet:
        # 联系表：变化看一张就够。单帧仍照给——认字、看细节还得靠原尺寸。
        pic = _m.contact_sheet(got, Path(got[0][1]).parent / "sheet.jpg")
        if pic:
            try:
                sid = attach.save_file(str(pic))
                lines.append(f"整段变化看这张联系表（{len(got)} 帧并排，格子上是序号和时间）"
                             f"· [[attach:att://{sid}]]")
            except Exception as e:              # noqa: BLE001
                lines.append(f"（联系表没附上：{type(e).__name__}）")
    for i, ((t, p), dv) in enumerate(zip(got, diffs), 1):
        mark = ""
        if dv is not None:
            mark = " · 和上一帧几乎一样" if dv < 2 else (" · 和上一帧差别较大" if dv > 12 else "")
        try:
            aid = attach.save_file(str(p))
        except Exception as e:                  # noqa: BLE001
            return f"帧抽出来了但附不上：{type(e).__name__}: {e}"
        lines.append(f"第 {i} 帧 · {_m.human_time(t)}{mark} · [[attach:att://{aid}]]")
    lines.append("这些图已经附在你这边，直接看着回答；要看别的时段，给 start / end 再抽。")
    return "\n".join(lines)


@tool(
    "audio_text",
    "把音频 / 视频里**说的话转成文字**（本机 SenseVoice，离线、不花钱）。"
    "视频不用先拆音轨，直接给视频路径就行；长音频自动分段，切点会找说话的空隙、尽量不切在字中间，每段带起始时间。"
    "输出是「识别」结果，可能有错字，引用时注明。没有音轨的文件会直接告诉你。",
    {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "音频或视频文件路径"},
            "start": {"type": "string", "description": "从第几秒开始，如 30 或 0:30，可省"},
            "end": {"type": "string", "description": "到第几秒结束，可省"},
            "limit": {"type": "integer", "description": "最多转多少秒，默认 600（10 分钟）"},
        },
        "required": ["path"],
    },
    group="av",
    mode="read",
    par=True,
)
def audio_text(path: str, start: str = "", end: str = "", limit: int = AUDIO_LIMIT) -> str:
    f = resolve(path)
    if not f.is_file():
        return f"文件不存在：{f}"
    err = asr.available()
    if err:
        return err
    try:
        info = _m.probe(f)
    except RuntimeError as e:
        return str(e)
    if not info.get("has_audio"):
        return (f"{f.name} 里没有音轨："
                + ("这是个纯画面视频（可能是无声录屏 / 监控），要内容只能看画面（video_frames）"
                   if info.get("width") else "这不是音频文件"))

    t0 = _m.parse_time(start) or 0.0
    dur = info.get("duration") or 0
    cap = max(1, int(limit or AUDIO_LIMIT))
    t1 = _m.parse_time(end)
    length = min(cap, (t1 - t0) if t1 and t1 > t0 else (dur - t0 if dur else cap))
    if length <= 0:
        return f"start={start} 已经超过文件长度（{_m.human_time(dur)}）"

    wav = _frames_dir(f.stem) / "audio.wav"
    try:
        _m.extract_wav(f, wav, t0, length)
        res = asr.text_of_wav(wav)
    except RuntimeError as e:
        return str(e)
    finally:
        wav.unlink(missing_ok=True)

    head = (f"[转写 {f.name} · 从 {_m.human_time(t0)} 起 {int(res['seconds'])} 秒 · "
            f"耗时 {res['took']:.1f}s · SenseVoice]")
    if res.get("hard"):
        head += (f"\n（有 {res['hard']} 处是连着说话硬切的，那附近可能缺一两个字；"
                 "要精确就给它 start / end 单独转那一段）")
    if dur and t0 + length < dur - 0.5:
        head += f"\n（后面还有 {int(dur - t0 - length)} 秒没转，要就调 start / limit 接着来）"
    if not res["text"].strip():
        why = (f"其中 {res['noise']} 段是音乐 / 环境音，没有别的内容"
               if res.get("noise") else "可能纯音乐、环境音，或者全是静音")
        return head + f"\n没认出人话（{why}）"
    body = res["text"]
    if res.get("noise"):
        body += f"\n（另有 {res['noise']} 段是纯音乐 / 环境音，没算进来）"
    return head + "\n" + body + "\n（识别结果，可能有个别错字）"


# ── 语音合成：文字 → 配音 wav（对称于上面的 audio_text 转写）──────────────

_BAD_NAME = re.compile(r'[\\/:*?"<>|\r\n\t]')


def _audio_dir() -> Path:
    d = Path(config.DATA_DIR) / artifacts.ROOT_NAME / "tts"
    d.mkdir(parents=True, exist_ok=True)
    return d


@tool(
    "tts_speak",
    "把一段文字合成成中文配音音频（本机 sherpa-onnx 离线语音，不联网不花钱）。"
    "要做旁白、解说、有声稿、提示语这类就用它；合成完附一段可播放音频（默认压成 mp3，缺 ffmpeg 时回落 wav）。"
    "长稿会自动分段合成后拼接；代码块、链接和排版符号不会被念出来。",
    {
        "type": "object",
        "properties": {
            "text": {"type": "string", "description": "要念出来的文本（纯文案，不用带 Markdown 符号）"},
            "name": {"type": "string", "description": "音频文件名（不含扩展名），不给就按时间戳"},
            "speed": {"type": "number", "description": "语速，0.5~2.0，默认 1.0"},
        },
        "required": ["text"],
    },
    group="av",
    mode="write",
)
def tts_speak(text: str, name: str = "", speed: float = 1.0) -> str:
    err = tts_engine.available()
    if err:
        return err
    text = (text or "").strip()
    if not text:
        return "要合成的文本不能为空：先说念什么。"
    safe = _BAD_NAME.sub("", (name or "").strip()).strip(" .")
    stamp = time.strftime("%Y%m%d-%H%M%S")
    stem = safe or f"tts-{stamp}"
    wav = _audio_dir() / f"{stem}.wav"
    try:
        res = tts_engine.synthesize(text, wav, speed=speed)
    except RuntimeError as e:
        return f"配音没合成出来：{e}"

    final = wav
    compress_note = ""
    # wav 偏大，本机有 ffmpeg 就压成 128k mp3；转码失败/缺 ffmpeg 回落 wav，不留半截
    try:
        mp3 = convert.convert(wav, ".mp3", quality="medium")
        final = mp3["dst"]
        wav.unlink(missing_ok=True)
        compress_note = f"，压成 mp3（{size_text(mp3['before'])} → {size_text(mp3['after'])}）"
    except Exception:                      # noqa: BLE001
        final = wav
    head = (f"配音完成 → {final}（{res['seconds']}s，{size_text(final.stat().st_size)}，"
            f"耗时 {res['took']}s）{compress_note}")
    return f"{head}\n{artifacts.MARK}{final}"
