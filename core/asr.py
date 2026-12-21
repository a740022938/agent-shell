"""本地语音识别：SenseVoice-Small（sherpa-onnx 跑，CPU 就够）。

为什么不装 faster-whisper：那套要 ctranslate2 + 1.5G 模型，中文还未必比 SenseVoice 好。
SenseVoice int8 只有 228MB，实测 5.6 秒语音 0.17 秒认完（30 倍速），中英日韩粤一起认，
顺带能吐「笑声 / 掌声 / 音乐」这类事件标签。模型放本机就完全离线，不联网不花钱。

**能力边界要说实话**（跟 OCR 一个道理）：
  认得准 —— 清楚的人声，普通话、带点口音的普通话、中英混说。
  认不好 —— 多人抢话（只出一条流）、远场/强噪声、音乐盖过人声、专业术语和生僻人名。
  认不了 —— 纯音乐（会吐事件标签或空）、方言里的闽南语/客家话。

所以转出来的字**一律当「识别」**，别当原文直接引用去做承诺。

对外：
  available()                 能不能用；能用返回 ""，不能用返回原因
  text_of_wav(path)           wav（16k 单声道最好）→ {"text", "chunks", "took", "seconds"}
"""
from __future__ import annotations

import os
import re
import threading
import time
import wave
from pathlib import Path

CHUNK = 25.0              # 每段多少秒。SenseVoice 训练时按段吃，太长了会漏后半段
SILENT = 0.0016           # 这段平均振幅低于它就算静音（不去认，省时间也不瞎编）
CUT_SPAN = 3.0            # 分段时往前后找「换气点」的范围（秒）
CUT_STEP = 0.12           # 找换气点时的分析粒度（秒）

_TAG = re.compile(r"<\|[^|]*\|>")     # SenseVoice 会吐 <|zh|><|NEUTRAL|> 这类标签
_EV = re.compile(r"<\|([^|]*)\|>")     # 但事件名要从标签里取出来，不能连标签一起删
_rec = None
_unavailable = ""
_lock = threading.Lock()


def model_dir() -> Path | None:
    """找模型目录（里头要有 model.int8.onnx 和 tokens.txt）。"""
    cands = [os.environ.get("SHERPA_ASR_DIR", "")]
    root = Path(__file__).resolve().parent.parent
    cands += [str(root / "models" / "sensevoice"), r"D:\AI-Models\asr\sensevoice"]
    for c in cands:
        if not c:
            continue
        d = Path(c)
        if (d / "model.int8.onnx").is_file() and (d / "tokens.txt").is_file():
            return d
    return None


def available() -> str:
    """能用返回空串；不能用返回一句人话。"""
    global _unavailable
    if _unavailable:
        return _unavailable
    try:
        import sherpa_onnx  # noqa: F401
    except ImportError:
        _unavailable = ("本机没装 sherpa-onnx（一行就能装：pip install sherpa-onnx）。"
                        "缺它，语音转文字用不了。")
        return _unavailable
    if model_dir() is None:
        _unavailable = ("本机没找到 SenseVoice 模型（要 model.int8.onnx + tokens.txt，"
                        r"默认找 D:\AI-Models\asr\sensevoice）。")
        return _unavailable
    return ""


def _recognizer():
    global _rec
    with _lock:
        if _rec is None:
            import sherpa_onnx
            d = model_dir()
            _rec = sherpa_onnx.OfflineRecognizer.from_sense_voice(
                model=str(d / "model.int8.onnx"), tokens=str(d / "tokens.txt"),
                num_threads=max(2, min(8, (os.cpu_count() or 4) // 2)),
                use_itn=True, language="auto", debug=False)
        return _rec


def _pcm(path: Path) -> tuple:
    """读 wav → (采样率, 浮点样本列表)。只吃 16bit PCM（ffmpeg 那头已经统一过）。"""
    with wave.open(str(path)) as w:
        sr, n, ch, width = w.getframerate(), w.getnframes(), w.getnchannels(), w.getsampwidth()
        raw = w.readframes(n)
    if width != 2:
        raise RuntimeError(f"这个 wav 是 {width * 8}bit，转写只吃 16bit —— 走 ffmpeg 再抽一次")
    import array
    a = array.array("h")
    a.frombytes(raw)
    if ch > 1:                              # 万一忘了转单声道，就地混
        a = array.array("h", [sum(a[i:i + ch]) // ch for i in range(0, len(a) - ch + 1, ch)])
    return sr, [x / 32768.0 for x in a]


def _quietest(samples, lo: int, hi: int, frame: int):
    """在 [lo, hi) 里找最安静的一小段，返回 (切点样本下标, 那里的平均振幅)。"""
    best, at = None, (lo + hi) // 2
    i = lo - (lo % frame)
    while i + frame <= hi:
        seg = samples[i:i + frame:3]          # 每三个取一个就够判断，快三倍
        e = sum(abs(x) for x in seg) / max(1, len(seg))
        if best is None or e < best:
            best, at = e, i + frame // 2
        i += frame
    return at, best


def _segments(samples, sr: int) -> tuple:
    """按 CHUNK 秒分段，但切点往最近的「换气点」上挪，别切在字中间。

    为什么不一刀 25 秒：实测切点落在字中间时，那个字两头都没认出来，出来是
    「……说了」接「们明天……」，读的人还得自己拼。往停顿上挪一下，绝大多数切点
    能落在换气上。真要连着说不带停，还是按 CHUNK 硬切，但**记账**（hard 计数），
    回执里明说「这几处可能缺字」——比假装切得漂亮有用。
    """
    n = len(samples)
    step = int(CHUNK * sr)
    frame = max(1, int(CUT_STEP * sr))
    segs, hard, cur = [], 0, 0
    while cur < n:
        if cur + step >= n:
            segs.append((cur, n))
            break
        lo = max(cur + int(1.0 * sr), cur + step - int(CUT_SPAN * sr))
        cut, e = _quietest(samples, lo, cur + step, frame)
        if e is None or e > SILENT * 2:        # 没找到静音量级的地方：这里切不干净
            cut, hard = cur + step, hard + 1
        segs.append((cur, cut))
        cur = cut
    return segs, hard


def text_of_wav(path: Path) -> dict:
    """整段识别。长音频分段逐段认（切点尽量落在换气处），每段带起始时间。"""
    err = available()
    if err:
        raise RuntimeError(err)
    sr, samples = _pcm(path)
    total = len(samples) / sr if sr else 0.0
    rec = _recognizer()
    segs, hard = _segments(samples, sr)
    chunks, noise, t0 = [], 0, time.time()
    for i, j in segs:
        part = samples[i:j]
        if not part:
            continue
        peak = sum(abs(x) for x in part) / len(part)
        if peak < SILENT:                   # 静音段不去认，省时间也不让它瞎编字
            continue
        s = rec.create_stream()
        s.accept_waveform(sr, part)
        rec.decode_stream(s)
        txt = _TAG.sub("", (s.result.text or "")).strip()
        m = _EV.search(getattr(s.result, "event", "") or "")
        ev = (m.group(1) if m else "").strip().upper()
        # 纯音乐 / 掌声 / 笑声这类段，SenseVoice 会硬凑一两个字母出来（实测 440Hz 正弦 → "I."）。
        # 所以「事件不是说话」且「只憋出两三个字」的，一律当没内容——宁可少说，不要瞎编。
        if ev and ev != "SPEECH" and len(txt) <= 3:
            noise += 1
            continue
        if txt:
            chunks.append((i / sr, txt))
    took = time.time() - t0
    return {
        "text": "\n".join((f"[{int(t // 60)}:{t % 60:04.1f}] {x}" if len(chunks) > 1 else x)
                          for t, x in chunks),
        "chunks": chunks,
        "cuts": [round(i / sr, 2) for i, _ in segs],   # 每段起点，方便回执里说清「从哪切」
        "hard": hard,                                 # 有几处是连着说话硬切的
        "noise": noise,
        "took": took,
        "seconds": total,
    }


def engine_info() -> str:
    d = model_dir()
    if not d:
        return "语音：没装模型"
    mb = (d / "model.int8.onnx").stat().st_size / 1e6
    return f"语音：SenseVoice int8（{mb:.0f}MB）就绪"
