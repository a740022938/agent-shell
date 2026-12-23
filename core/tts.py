"""本地离线语音合成：sherpa-onnx VITS（中英混，CPU 跑，不联网不花钱）。

和 asr.py 对称：那边把声音转成文字，这边把文字合成成 wav 音频。
模型自带分词词典和读音规则（日期 / 数字 / 多音字）。缺模型或缺 sherpa-onnx
时 `available()` 返回一句人话原因，工具层据此退化，不让界面起不来。

对外：
  available()            能用返回 ""；不能用返回一句人话
  synthesize(text, out_path, speed=1.0, sid=0) -> dict
                         合成并写 16bit / 单声道 wav，返回时长、采样率、耗时
"""
from __future__ import annotations

import array
import os
import re
import threading
import time
import wave
from pathlib import Path

# 必需件：int8 主模型优先，缺了再退 fp32 model.onnx
_MODEL_CANDS = ("model.int8.onnx", "model.onnx")
_REQUIRED = ("tokens.txt", "lexicon.txt")
_FSTS = ("date.fst", "number.fst", "phone.fst", "new_heteronym.fst")

_tts = None
_unavailable = ""
_lock = threading.Lock()


def model_dir() -> Path | None:
    """找模型目录（主模型 + tokens + lexicon + dict/ 分词词典都在）。"""
    cands = [os.environ.get("SHERPA_TTS_DIR", "")]
    root = Path(__file__).resolve().parent.parent
    cands += [str(root / "models" / "tts" / "melo-zh_en"),
              r"D:\AI-Models\tts\melo-zh_en"]
    for c in cands:
        if not c:
            continue
        d = Path(c)
        if not (d / "dict").is_dir():
            continue
        if not any((d / m).is_file() for m in _MODEL_CANDS):
            continue
        if all((d / f).is_file() for f in _REQUIRED):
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
                         "缺它，语音合成用不了。")
        return _unavailable
    if model_dir() is None:
        _unavailable = ("本机没找到 TTS 模型（要主模型 onnx + tokens.txt + lexicon.txt + dict/，"
                        r"默认找 D:\AI-Models\tts\melo-zh_en）。")
        return _unavailable
    return ""


def _model_file(d: Path) -> str:
    for m in _MODEL_CANDS:
        if (d / m).is_file():
            return m
    return _MODEL_CANDS[0]


def _engine():
    global _tts
    with _lock:
        if _tts is None:
            import sherpa_onnx
            d = model_dir()
            vits = sherpa_onnx.OfflineTtsVitsModelConfig(
                model=str(d / _model_file(d)),
                lexicon=str(d / "lexicon.txt"),
                tokens=str(d / "tokens.txt"),
                dict_dir=str(d / "dict"))
            threads = max(2, min(8, (os.cpu_count() or 4) // 2))
            mc = sherpa_onnx.OfflineTtsModelConfig(vits=vits, num_threads=threads)
            fsts = ",".join(str(d / x) for x in _FSTS if (d / x).is_file())
            cfg = sherpa_onnx.OfflineTtsConfig(
                model=mc, rule_fsts=fsts, max_num_sentences=1)
            _tts = sherpa_onnx.OfflineTts(cfg)
        return _tts


def _clean(text: str) -> str:
    """把 markdown / 排版符号洗成适合朗读的纯文本；代码块不念源码。"""
    t = str(text or "")
    t = re.sub(r"```[\s\S]*?```", "（代码略）", t)
    t = re.sub(r"!\[([^\]]*)\]\([^)]*\)", r"\1", t)
    t = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", t)
    t = re.sub(r"\*\*([^*]+)\*\*", r"\1", t)
    t = re.sub(r"\*([^*]+)\*", r"\1", t)
    t = re.sub(r"`([^`]+)`", r"\1", t)
    t = re.sub(r"^#{1,6}\s*", "", t, flags=re.MULTILINE)
    t = re.sub(r"[#>*_~]", "", t)
    t = re.sub(r"\s+", " ", t)
    return t.strip()


_SENT_END = "。！？!?；;…\n"
_SOFT_END = "，、,：:"


def _split(text: str, max_chars: int = 120) -> list:
    """按句末标点把长稿切成短段（标点留在句尾），过长再按软标点折；相邻短段合并。

    模型虽能吃下长文，但单次越久越慢、一句坏整段崩；分段后每段可控，段间留短静音。
    """
    plain = str(text or "").strip()
    if not plain:
        return []
    units, buf = [], ""
    for ch in plain:
        buf += ch
        if ch in _SENT_END:
            units.append(buf)
            buf = ""
    if buf:
        units.append(buf)

    out = []
    for u in units:
        if len(u) <= max_chars:
            out.append(u)
            continue
        cur = ""
        for part in re.split(r"(?<=[，、,：:])", u):
            if cur and len(cur) + len(part) > max_chars:
                out.append(cur)
                cur = part
            else:
                cur += part
        if cur:
            out.append(cur)

    merged = []
    for p in out:
        if merged and len(merged[-1]) + len(p) <= max_chars:
            merged[-1] += p
        else:
            merged.append(p)
    return [p.strip() for p in merged if p.strip()]


def synthesize(text: str, out_path, speed: float = 1.0, sid: int = 0) -> dict:
    """合成一段文本并写 wav；长稿自动分段合成后拼接。

    返回 {"seconds", "sample_rate", "took", "samples"}；失败抛 RuntimeError，
    原因是人话，模型只能看到文字。
    """
    err = available()
    if err:
        raise RuntimeError(err)
    plain = _clean(text)
    if not plain:
        raise RuntimeError("文本是空的，没什么可念")
    engine = _engine()
    speed = max(0.5, min(2.0, float(speed or 1.0)))
    t0 = time.time()

    all_samples = []
    sr = 0
    gap = None
    for seg in _split(plain):
        audio = engine.generate(seg, sid=int(sid or 0), speed=speed)
        samples = list(audio.samples)
        if not samples:
            continue
        sr = int(audio.sample_rate)
        if all_samples:
            if gap is None:
                gap = [0.0] * int(sr * 0.12)   # 段间约 120ms 静音，避免两句粘连
            all_samples.extend(gap)
        all_samples.extend(samples)

    if not all_samples:
        raise RuntimeError("合成出了空音频，可能这句读不出来（生僻字 / 标点过多）")

    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    pcm = array.array("h", [int(max(-1.0, min(1.0, x)) * 32767) for x in all_samples])
    with wave.open(str(out), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(pcm.tobytes())

    return {
        "seconds": round(len(all_samples) / sr, 2),
        "sample_rate": sr,
        "samples": len(all_samples),
        "took": round(time.time() - t0, 2),
    }
