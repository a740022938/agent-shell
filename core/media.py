"""本机音视频：ffprobe 读元信息，ffmpeg 抽帧 / 抽音轨。

为什么走 ffmpeg 命令行，而不是 opencv / moviepy：
  ffmpeg 这台机器上本来就有（FreeDL 那套），一个 exe 通吃 mp4/mkv/mov/avi/webm/flv…
  opencv 只能读关键帧、拿不到音轨；moviepy 要拖一堆依赖还慢。
  命令行出错就把 stderr 原样带回来，比「Python 库抛了个空异常」好查。
  **不下载任何东西**：ffmpeg、模型都走本机已有的。

能力边界（别往大了说）：
  能读  —— 上面那一串容器，外加图片。时长 / 帧率 / 分辨率 / 编码 / 码率 / 音轨都拿得到。
  抽帧  —— 转成 jpg、长边缩到 768，够模型看，也不撑上下文。
  抽音  —— 一律转 16k 单声道 wav（SenseVoice 只吃这个规格）。
"""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

VIDEO_EXT = {".mp4", ".mkv", ".mov", ".avi", ".webm", ".flv", ".ts", ".m4v", ".wmv", ".mpg", ".mpeg"}
AUDIO_EXT = {".mp3", ".wav", ".m4a", ".flac", ".aac", ".ogg", ".opus", ".wma", ".amr"}

# 本机已知的 ffmpeg 落点（PATH 里没有再找这些）
GUESS_DIRS = (
    r"C:\Users\卷王\FreeDL\tools\ffmpeg\bin",
    r"D:\AI\tools\ffmpeg\bin",
    r"C:\ffmpeg\bin",
)
_bin: dict = {}


def _exe(name: str) -> str:
    """找 ffmpeg / ffprobe。找不到返回空串（调用方负责说人话）。"""
    if name in _bin:
        return _bin[name]
    hit = shutil.which(name) or shutil.which(name + ".exe")
    if not hit:
        for d in GUESS_DIRS:
            p = Path(d) / (name + ".exe")
            if p.is_file():
                hit = str(p)
                break
    _bin[name] = hit or ""
    return _bin[name]


def missing() -> str:
    """缺什么，一句话说清。能用返回空串。"""
    if not _bin.get("ffmpeg") and not _exe("ffmpeg"):
        return "本机没找到 ffmpeg（音视频全靠它）。装一个或把它的 bin 目录加到 PATH 再来。"
    if not _bin.get("ffprobe") and not _exe("ffprobe"):
        return "本机没找到 ffprobe（跟 ffmpeg 一起发的，通常同目录）。"
    return ""


def human_time(sec) -> str:
    try:
        sec = float(sec)
    except (TypeError, ValueError):
        return "?"
    if sec < 0:
        return "?"
    m, s = divmod(sec, 60)
    return f"{int(m)}:{s:04.1f}" if m else f"{s:.1f}s"


def parse_time(text: str) -> float | None:
    """把 "1:20" / "80" / "0:03.5" 变成秒。给不出来返回 None。"""
    s = (text or "").strip()
    if not s:
        return None
    try:
        if ":" in s:
            parts = [float(x) for x in s.split(":")]
            total = 0.0
            for p in parts:
                total = total * 60 + p
            return total
        return float(s)
    except ValueError:
        return None


def _run(args: list, timeout: int = 120) -> tuple:
    try:
        p = subprocess.run(args, capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return 1, "", f"超时（{timeout}s 还没跑完）"
    except OSError as e:
        return 1, "", str(e)
    return p.returncode, p.stdout.decode("utf-8", "replace"), p.stderr.decode("utf-8", "replace")


def _stderr_tail(err: str, n: int = 3) -> str:
    lines = [x.strip() for x in (err or "").splitlines() if x.strip()]
    keep = [x for x in lines if not x.startswith(("ffmpeg version", "built with", "configuration:"))]
    return " / ".join(keep[-n:])[:200]


def probe(path: Path) -> dict:
    """ffprobe 一遍，返回归一化后的信息。出错抛 RuntimeError（message 给人看）。"""
    exe = _exe("ffprobe")
    if not exe:
        raise RuntimeError(missing())
    code, out, err = _run([exe, "-v", "error", "-print_format", "json",
                           "-show_format", "-show_streams", str(path)], timeout=60)
    if code != 0 or not out.strip():
        raise RuntimeError(f"ffprobe 读不了：{_stderr_tail(err) or '没有输出'}")
    try:
        raw = json.loads(out)
    except json.JSONDecodeError:
        raise RuntimeError("ffprobe 的输出不是 JSON（可能是 0 字节文件）") from None

    fmt = raw.get("format") or {}
    streams = raw.get("streams") or []
    vs = next((s for s in streams if s.get("codec_type") == "video"), None)
    as_ = next((s for s in streams if s.get("codec_type") == "audio"), None)
    ext = path.suffix.lower()

    def num(d, k):
        try:
            return float(d.get(k))
        except (TypeError, ValueError):
            return None

    dur = num(fmt, "duration") or (num(vs or {}, "duration"))
    fps = None
    if vs:
        rate = (vs.get("avg_frame_rate") or vs.get("r_frame_rate") or "")
        if "/" in rate:
            try:
                a, b = rate.split("/")
                fps = round(float(a) / float(b), 3) if float(b) else None
            except (ValueError, ZeroDivisionError):
                fps = None
    frames = None
    if vs and num(vs, "nb_frames"):
        frames = int(num(vs, "nb_frames"))

    kind = "video" if vs and ext in VIDEO_EXT else "audio" if as_ and ext in AUDIO_EXT else (
        "image" if vs and not as_ and dur is None else "video" if vs else "audio" if as_ else "other")
    return {
        "kind": kind,
        "duration": dur,
        "fps": fps,
        "width": vs.get("width") if vs else None,
        "height": vs.get("height") if vs else None,
        "vcodec": vs.get("codec_name") if vs else "",
        "vbitrate": num(vs or {}, "bit_rate"),
        "frames": frames,
        "has_audio": bool(as_),
        "acodec": (as_ or {}).get("codec_name") or "",
        "sample_rate": (as_ or {}).get("sample_rate") or "",
        "channels": (as_ or {}).get("channels"),
        "abitrate": num(as_ or {}, "bit_rate"),
        "size": int(num(fmt, "size") or path.stat().st_size),
        "format": fmt.get("format_long_name") or fmt.get("format_name") or "",
    }


def summary(info: dict) -> str:
    """把 probe 的结果写成一行人话。"""
    bits = []
    if info.get("kind") == "image":
        return f"[图片 {info.get('width')}×{info.get('height')} · {info.get('vcodec') or '?'}]"
    if info.get("width"):
        bits.append(f"{info['width']}×{info['height']}")
    if info.get("fps"):
        bits.append(f"{info['fps']}fps")
    if info.get("duration"):
        bits.append(human_time(info["duration"]))
    if info.get("frames"):
        bits.append(f"{info['frames']} 帧")
    if info.get("vcodec"):
        bits.append(str(info["vcodec"]).upper())
    vbr = info.get("vbitrate") or 0
    if vbr:
        bits.append(f"{(vbr / 1e6):.1f}Mbps")
    head = f"[{('视频' if info.get('kind') == 'video' else '音频')} {' · '.join(bits)}]"
    if info.get("kind") == "video":
        head += ("　有音轨：" + f"{str(info.get('acodec') or '?').upper()} "
                 f"{info.get('channels') or '?'} 声道 {int(info.get('sample_rate') or 0) / 1000:.1f}kHz"
                 ) if info.get("has_audio") else "　**没有音轨**（要听说话得看画面字幕）"
    return head


def sample_times(duration: float, n: int, start: float = 0.0, end: float | None = None) -> list:
    """在 [start, end] 里均匀取 n 个时间点。取的是「每段的中点」，避开首尾的黑场。"""
    end = duration if end is None else min(end, duration)
    start = max(0.0, min(start, end))
    span = end - start
    if span <= 0:
        return [start]
    step = span / n
    return [round(start + step * (i + 0.5), 3) for i in range(n)]


def grab_frames(path: Path, times: list, out_dir: Path, width: int = 768) -> list:
    """按时间点抽帧，存成 jpg。返回 [(秒, 文件)]；抽不到的跳过。"""
    exe = _exe("ffmpeg")
    if not exe:
        raise RuntimeError(missing())
    out_dir.mkdir(parents=True, exist_ok=True)
    got = []
    for i, t in enumerate(times, 1):
        dst = out_dir / f"f{i:02d}.jpg"
        code, _, err = _run([
            exe, "-v", "error", "-ss", f"{t:.3f}", "-i", str(path),
            "-frames:v", "1", "-vf", f"scale='min({width},iw)':-2",
            "-q:v", "3", "-y", str(dst)], timeout=90)
        if code == 0 and dst.is_file() and dst.stat().st_size > 0:
            got.append((t, dst))
    return got


def stamp_frames(frames: list) -> list:
    """在每张帧图左上角画一个时间戳。返回 [(秒, 文件)]。

    为什么要画在图上：模型看一串帧，最容易搞混「这一张是第几秒」；
    把 0:03.4 印在画面上，它说「第 3 秒灯灭了」才靠谱。用 PIL 画不用 ffmpeg 的
    drawtext——drawtext 要指定字体文件，中文/路径一有空格就容易空跑。
    """
    try:
        from PIL import Image, ImageDraw
    except ImportError:
        return frames
    for t, p in frames:
        try:
            with Image.open(p) as im:
                im = im.convert("RGB")
                d = ImageDraw.Draw(im)
                text = f" {human_time(t)} "
                w = 7 * len(text) + 8
                d.rectangle([0, 0, w, 20], fill=(0, 0, 0))
                d.text((4, 5), text, fill=(255, 255, 255))
                im.save(p, quality=88)
        except Exception:                       # noqa: BLE001  画不上就算了，帧还在
            continue
    return frames


def diff_hint(frames: list) -> list:
    """相邻两帧差多少（0~255 的平均灰度差）。给模型一句「这帧和上帧几乎一样」。"""
    try:
        from PIL import Image, ImageChops, ImageStat
    except ImportError:
        return [None] * len(frames)
    out, prev = [], None
    for _, p in frames:
        try:
            with Image.open(p) as im:
                cur = im.convert("L").resize((32, 18))
                if prev is None:
                    out.append(None)
                else:
                    out.append(sum(ImageStat.Stat(ImageChops.difference(prev, cur)).mean))
                prev = cur.copy()
        except Exception:                       # noqa: BLE001
            out.append(None)
    return out


def extract_wav(path: Path, dst: Path, start: float = 0.0, length: float | None = None) -> Path:
    """抽出 16k 单声道 wav（SenseVoice 只吃这个规格）。"""
    exe = _exe("ffmpeg")
    if not exe:
        raise RuntimeError(missing())
    dst.parent.mkdir(parents=True, exist_ok=True)
    args = [exe, "-v", "error", "-ss", f"{start:.3f}", "-i", str(path)]
    if length:
        args += ["-t", f"{length:.3f}"]
    args += ["-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", "-y", str(dst)]
    code, _, err = _run(args, timeout=600)
    if code != 0 or not dst.is_file() or dst.stat().st_size <= 44:
        raise RuntimeError(f"抽音轨失败：{_stderr_tail(err) or '出来的是空文件'}")
    return dst
