"""格式转换：把视频 / 音频 / 图片换成另一种常见格式，一条路通吃。

为什么值得单独开一个模块，而不是「让模型 run_shell 拼 ffmpeg」：
  ffmpeg 的参数是给人背的（-crf / -b:v / -pix_fmt / 两遍调色板），小模型拼十次错八次；
  拼错了还得它自己看 stderr 猜。更重要的是**绕过了产物卡和收尾自检**——
  转出来的文件用户看不见，模型却会说「转好了」。所以把「换格式」这件事收成一条命令。

为什么不做「格式大全」：
  常见的那十来个够用；heic / avif / rmvb 这些要么本机缺解码器、要么转出来别人也打不开。
  接不住就明说接不住，比「支持 200 种格式」然后一半报错强。

动作只有五种（按源 / 目标后缀自动判，模型不用选）：
  视频→视频（重编码，可压小、可缩放）   视频→gif   视频→音频（抽音轨）
  音频→音频（换容器 / 降码率）          图片→图片（可缩放、可压小）
"""
from __future__ import annotations

import time
from pathlib import Path

from . import media as _m

VIDEO_OUT = {".mp4", ".mkv", ".mov", ".webm", ".avi", ".flv"}
AUDIO_OUT = {".mp3", ".m4a", ".aac", ".wav", ".flac", ".ogg", ".opus", ".wma"}
IMAGE_OUT = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff"}
GIF_EXT = ".gif"

# 三档质量：默认 medium——体积和观感的平衡点，再往上肉眼几乎看不出
VID_CRF = {"high": 20, "medium": 23, "small": 28}       # x264：数越小越清楚
VP9_CRF = {"high": 30, "medium": 36, "small": 44}       # VP9 的刻度不一样
AUD_K = {"high": "192k", "medium": "128k", "small": "96k"}
IMG_Q = {"high": 92, "medium": 85, "small": 72}
QUALITIES = tuple(VID_CRF)

GIF_W = 480             # gif 别做太大，微信里也就那么点地方
GIF_FPS = 12
TIMEOUT = 900           # 转一个大视频可能几分钟，给足


def norm_ext(to: str) -> str:
    """把 "MP3" / ".mp3" / "mp3 " 统一成 ".mp3"。"""
    s = (to or "").strip().lower().lstrip("*")
    if not s:
        return ""
    if not s.startswith("."):
        s = "." + s
    return s


def kind_of(ext: str) -> str:
    if ext in VIDEO_OUT:
        return "video"
    if ext == GIF_EXT:
        return "gif"
    if ext in AUDIO_OUT:
        return "audio"
    if ext in IMAGE_OUT:
        return "image"
    return ""


def supports() -> str:
    """一句话说清支持哪些（放进工具说明和报错里）。"""
    return ("视频 " + " / ".join(sorted(x[1:] for x in VIDEO_OUT))
            + " · gif · 音频 " + " / ".join(sorted(x[1:] for x in AUDIO_OUT))
            + " · 图片 " + " / ".join(sorted(x[1:] for x in IMAGE_OUT)))


def plan(src: Path, ext: str) -> str:
    """判这一趟是什么动作。判不了就抛 ValueError，话是给人看的。"""
    s_ext = src.suffix.lower()
    s = kind_of(s_ext)
    t = kind_of(ext)
    if not t:
        raise ValueError(f"目标格式 {ext.lstrip('.') or '（空）'} 不支持。能转的：{supports()}")
    if not s:
        # 后缀没见过，交给 ffprobe 判（.3gp / .m4v / .mts 这类）
        try:
            k = _m.probe(src).get("kind")
        except RuntimeError as e:
            raise ValueError(str(e)) from None
        s = {"video": "video", "audio": "audio", "image": "image"}.get(k or "", "")
        if not s:
            raise ValueError(f"{src.name} 认不出是什么（既不像视频也不像音频 / 图片）")
    if s == "video" or s == "gif":
        if t == "video":
            return "video"
        if t == "gif":
            return "gif"
        if t == "audio":
            return "audio"                  # 视频抽音轨
        raise ValueError("视频不能转成图片格式；要画面就抽帧（video_frames），要动图用 gif")
    if s == "audio":
        if t == "audio":
            return "audio"
        raise ValueError("音频不能转成视频 / 图片（那得有画面）；要文字用 audio_text")
    if s == "image":
        if t in ("image", "gif"):
            return "image"
        raise ValueError("图片不能转成视频 / 音频")
    raise ValueError(f"这类文件（{s_ext or '无后缀'}）不在转换范围内")


def out_path(src: Path, ext: str, out: str = "") -> Path:
    """定目标路径。同名同后缀（原地压小）时自动加「-压缩」，绝不覆盖源文件。"""
    if out:
        p = Path(out)
        if p.is_dir():
            p = p / (src.stem + ext)
        return p if p.suffix else p.with_suffix(ext)
    p = src.with_suffix(ext)
    if p == src:
        p = src.with_name(f"{src.stem}-压缩{ext}")
    return p


def _free(p: Path) -> Path:
    """目标已存在就换个名（xxx (2).mp4），不覆盖别人东西。"""
    if not p.exists():
        return p
    for i in range(2, 50):
        q = p.with_name(f"{p.stem} ({i}){p.suffix}")
        if not q.exists():
            return q
    return p.with_name(f"{p.stem}-{int(time.time())}{p.suffix}")


def _crf(quality: str) -> str:
    return str(VID_CRF.get(quality, VID_CRF["medium"]))


def _k(quality: str) -> str:
    return AUD_K.get(quality, AUD_K["medium"])


def _scale_arg(resize: int) -> str:
    """长边不超过 N，另一边按比例（-2 保证是偶数，x264 要偶数）。"""
    n = max(64, int(resize))
    return (f"scale='if(gt(iw,ih),min({n},iw),-2)':"
            f"'if(gt(iw,ih),-2,min({n},ih))'")


def _audio_codec(ext: str, quality: str) -> list:
    k = _k(quality)
    return {
        ".mp3": ["-c:a", "libmp3lame", "-b:a", k],
        ".m4a": ["-c:a", "aac", "-b:a", k],
        ".aac": ["-c:a", "aac", "-b:a", k],
        ".wav": ["-c:a", "pcm_s16le"],
        ".flac": ["-c:a", "flac"],
        ".ogg": ["-c:a", "libvorbis", "-b:a", k],
        ".opus": ["-c:a", "libopus", "-b:a", k],
        ".wma": ["-c:a", "wmav2", "-b:a", k],
    }.get(ext, ["-c:a", "aac", "-b:a", k])


def _ffmpeg(args: list, dst: Path) -> None:
    exe = _m._exe("ffmpeg")
    if not exe:
        raise RuntimeError(_m.missing())
    dst.parent.mkdir(parents=True, exist_ok=True)
    code, _, err = _m._run([exe, "-v", "error", "-y", *args, str(dst)], timeout=TIMEOUT)
    if code != 0 or not dst.is_file() or dst.stat().st_size == 0:
        tail = _m._stderr_tail(err, 4) or "没有输出"
        dst.unlink(missing_ok=True)          # 半截文件不留，省得用户以为转成了
        raise RuntimeError(f"ffmpeg 转失败：{tail}")


def _do_video(src: Path, dst: Path, quality: str, resize: int) -> None:
    vf = ["-vf", _scale_arg(resize)] if resize else []
    if dst.suffix.lower() == ".webm":
        v = ["-c:v", "libvpx-vp9", "-crf", str(VP9_CRF.get(quality, VP9_CRF["medium"])),
             "-b:v", "0", "-row-mt", "1", "-cpu-used", "4", "-deadline", "good",
             "-c:a", "libopus", "-b:a", _k(quality)]
    else:
        v = ["-c:v", "libx264", "-preset", "veryfast", "-crf", _crf(quality),
             "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", _k(quality)]
        if dst.suffix.lower() in (".mp4", ".mov"):
            v += ["-movflags", "+faststart"]
    _ffmpeg(["-i", str(src), *vf, *v], dst)


def _do_gif(src: Path, dst: Path, resize: int) -> None:
    w = max(64, int(resize or GIF_W))
    vf = (f"fps={GIF_FPS},scale={w}:-1:flags=lanczos,split[a][b];"
          f"[a]palettegen=stats_mode=diff[p];[b][p]paletteuse=dither=bayer")
    _ffmpeg(["-i", str(src), "-vf", vf, "-loop", "0"], dst)


def _do_audio(src: Path, dst: Path, quality: str) -> None:
    _ffmpeg(["-i", str(src), "-vn", *_audio_codec(dst.suffix.lower(), quality)], dst)


def _do_image(src: Path, dst: Path, quality: str, resize: int) -> None:
    try:
        from PIL import Image, ImageOps
    except ImportError:
        raise RuntimeError("本机没有 Pillow，图片转换做不了（视频 / 音频不受影响）") from None
    ext = dst.suffix.lower()
    with Image.open(src) as im:
        im = ImageOps.exif_transpose(im)     # 手机拍的图带旋转标记，先摆正
        if resize and max(im.size) > resize:
            im.thumbnail((int(resize), int(resize)), Image.LANCZOS)
        if ext in (".jpg", ".jpeg"):
            if im.mode in ("RGBA", "LA", "P"):
                im = im.convert("RGBA")
                bg = Image.new("RGB", im.size, (255, 255, 255))
                bg.paste(im, mask=im.split()[-1])
                im = bg
            else:
                im = im.convert("RGB")
            im.save(dst, "JPEG", quality=int(IMG_Q.get(quality, 85)), optimize=True)
        elif ext == ".webp":
            im.save(dst, "WEBP", quality=int(IMG_Q.get(quality, 85)), method=6)
        elif ext == ".png":
            im.save(dst, "PNG", optimize=True)
        elif ext in (".tif", ".tiff"):
            im.save(dst, "TIFF")
        elif ext == ".bmp":
            im.convert("RGB").save(dst, "BMP")
        elif ext == GIF_EXT:
            im.convert("P", palette=Image.ADAPTIVE, colors=256).save(dst, "GIF")
        else:
            im.save(dst)


def convert(src: Path, to: str, out: str = "", quality: str = "medium",
            resize: int = 0) -> dict:
    """转一次。返回 {"dst","action","before","after","took"}；失败抛 RuntimeError。"""
    ext = norm_ext(to)
    action = plan(src, ext)
    dst = _free(out_path(src, ext, out))
    if dst.resolve() == src.resolve():
        raise RuntimeError("目标路径和源文件是同一个，不能原地覆盖")
    q = quality if quality in QUALITIES else "medium"
    r = max(0, int(resize or 0))
    t0 = time.time()
    if action == "video":
        _do_video(src, dst, q, r)
    elif action == "gif":
        _do_gif(src, dst, r)
    elif action == "audio":
        _do_audio(src, dst, q)
    else:
        _do_image(src, dst, q, r)
    return {
        "dst": dst,
        "action": action,
        "before": src.stat().st_size,
        "after": dst.stat().st_size,
        "took": time.time() - t0,
    }
