"""格式转换：convert_media（视频 / 音频 / 图片换格式）。

样本现造，核法只看实物：转出来的文件在不在、ffprobe 认不认、像素尺寸对不对、
目标已存在时有没有手贱覆盖别人东西。
"""
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import config, convert, media, tools  # noqa: E402
from core.tools import registry  # noqa: E402
from core.tools.builtin import fs  # noqa: E402

checks = []
FF = media._exe("ffmpeg")


def check(name, ok, detail=""):
    checks.append(bool(ok))
    print(("  OK  " if ok else "  FAIL") + f" {name}" + (f" — {detail}" if detail else ""))


def call(name, args):
    try:
        return registry.call(name, args)
    except Exception as e:                    # noqa: BLE001
        return f"{type(e).__name__}: {e}"


def make_video(dst: Path, seconds=6, rate=25, size="640x360", audio=None, crf="23"):
    args = [FF, "-v", "error", "-y", "-f", "lavfi",
            "-i", f"testsrc2=size={size}:rate={rate}:duration={seconds}"]
    if audio:
        args += ["-i", str(audio), "-shortest", "-c:a", "aac"]
    args += ["-c:v", "libx264", "-crf", crf, "-pix_fmt", "yuv420p", str(dst)]
    subprocess.run(args, check=True, timeout=180)


def info(p: Path) -> dict:
    return media.probe(p)


def main():
    if not FF:
        print("本机没有 ffmpeg，跳过（这不算失败）")
        return 0

    work = ROOT / "data" / "conv-test"
    bak = ROOT / "data" / "conv-test-bak"
    shutil.rmtree(work, ignore_errors=True)
    shutil.rmtree(bak, ignore_errors=True)
    work.mkdir(parents=True)
    fs.BACKUP_ROOT = bak

    cfg = config.load()
    cfg["work_dir"] = str(work)
    cfg["access"] = "full"
    tools.configure(cfg)
    tools.load_all()

    voice = ROOT / "tests" / "assets" / "asr-zh.wav"
    vid = work / "素材.mp4"
    make_video(vid, 6, 25, audio=voice if voice.is_file() else None)
    small = work / "小片.mp4"
    make_video(small, 2, 25, size="320x180")

    from PIL import Image, ImageDraw
    pic = work / "图.png"                     # 透明底 + 一块不透明的黄，用来验「铺白」
    im = Image.new("RGBA", (600, 400), (0, 0, 0, 0))
    ImageDraw.Draw(im).rectangle([40, 40, 200, 160], fill=(255, 220, 0, 255))
    im.save(pic)
    noise = work / "噪点.png"                 # 随机噪声，用来验 quality 真起作用
    Image.effect_noise((300, 200), 64).convert("RGB").save(noise)

    # ---- 1. 判类（不动手，先看它认不认得路）----
    print("1. 判类")
    check("mp4 → mp3 判成抽音轨", convert.plan(vid, ".mp3") == "audio", convert.plan(vid, ".mp3"))
    check("mp4 → webm 判成重编码", convert.plan(vid, ".webm") == "video")
    check("mp4 → gif 判成转 gif", convert.plan(vid, ".gif") == "gif")
    check("mp3 → flac 判成换格式", convert.plan(work / "x.mp3", ".flac") == "audio")
    check("png → jpg 判成转图片", convert.plan(pic, ".jpg") == "image")
    try:
        convert.plan(vid, ".jpg")
        check("视频转图片被挡", False)
    except ValueError as e:
        check("视频转图片被挡，并指路抽帧", "video_frames" in str(e), str(e))
    try:
        convert.plan(work / "x.mp3", ".mp4")
        check("音频转视频被挡", False)
    except ValueError as e:
        check("音频转视频被挡", "画面" in str(e), str(e))
    try:
        convert.plan(pic, ".mp4")
        check("图片转视频被挡", False)
    except ValueError as e:
        check("图片转视频被挡", True, str(e))
    try:
        convert.plan(vid, ".heic")
        check("没见过的目标格式被挡", False)
    except ValueError as e:
        check("没见过的目标格式被挡、并把支持的列出来", "支持" in str(e) or "不支持" in str(e), str(e)[:80])
    check("后缀写法宽容", (convert.norm_ext("MP3"), convert.norm_ext(" .mp4 "),
                          convert.norm_ext(".webp")) == (".mp3", ".mp4", ".webp"))
    check("同后缀不在原地覆盖（加 -压缩）",
          convert.out_path(vid, ".mp4").name == "素材-压缩.mp4", convert.out_path(vid, ".mp4").name)
    check("out 给目录就放进去",
          convert.out_path(vid, ".mp3", str(work)).name == "素材.mp3")

    # ---- 2. 视频 → 音频 ----
    print("2. 视频抽音轨")
    r = call("convert_media", {"path": "素材.mp4", "to": "mp3"})
    print("  ", r.replace("\n", "\n   "))
    mp3 = work / "素材.mp3"
    check("mp3 真生成了", mp3.is_file() and mp3.stat().st_size > 1000, mp3)
    check("ffprobe 认它是 mp3 音轨", info(mp3)["kind"] == "audio" and info(mp3)["acodec"] == "mp3",
          info(mp3)["acodec"])
    check("时长跟原视频一致（±0.5s）", abs((info(mp3)["duration"] or 0) - 6) < 0.5,
          info(mp3)["duration"])
    check("回执说了「抽音轨」和体积对比", "抽音轨" in r and "→" in r, r.splitlines()[0])
    check("mp3 比原视频小", mp3.stat().st_size < vid.stat().st_size,
          f"{mp3.stat().st_size} vs {vid.stat().st_size}")

    r = call("convert_media", {"path": "素材.mp4", "to": "wav", "quality": "small"})
    wav = work / "素材.wav"
    check("wav 转得出来、采样率是 16k 还是原样都行", wav.is_file() and wav.stat().st_size > 10000,
          wav.stat().st_size if wav.exists() else "没出来")
    check("无损比有损大时不装糊涂", "正常" in r or wav.stat().st_size < vid.stat().st_size, r)

    # ---- 3. 视频 → 视频 / gif ----
    print("3. 压小 / gif")
    r = call("convert_media", {"path": "素材.mp4", "to": "mp4", "quality": "small"})
    tiny = work / "素材-压缩.mp4"
    check("原地压小不覆盖源文件", vid.is_file() and tiny.is_file() and tiny != vid, tiny.name)
    check("压完确实小了", tiny.stat().st_size < vid.stat().st_size,
          f"{tiny.stat().st_size} < {vid.stat().st_size}")
    check("压完还是 25fps、6 秒", abs((info(tiny)["fps"] or 0) - 25) < 0.2
          and abs((info(tiny)["duration"] or 0) - 6) < 0.5, (info(tiny)["fps"], info(tiny)["duration"]))

    r = call("convert_media", {"path": "素材.mp4", "to": "mp4", "quality": "small",
                               "resize": 320})
    half = work / "素材-压缩 (2).mp4"
    check("重名自动换名，不覆盖上一个", half.is_file(), half.name)
    check("resize 生效（长边 320）", (info(half)["width"], info(half)["height"]) == (320, 180),
          (info(half)["width"], info(half)["height"]))

    r = call("convert_media", {"path": "小片.mp4", "to": "gif", "resize": 240})
    gif = work / "小片.gif"
    check("gif 生成了", gif.is_file() and gif.stat().st_size > 2000, gif)
    check("gif 宽度按 resize 来", info(gif)["width"] == 240, info(gif)["width"])
    check("gif 回执提示了 fps 和大小", "fps" in r, r)

    r = call("convert_media", {"path": "小片.mp4", "to": "webm", "quality": "small"})
    webm = work / "小片.webm"
    check("webm（VP9）也转得动", webm.is_file() and webm.stat().st_size > 1000,
          webm.stat().st_size if webm.exists() else r)

    # ---- 4. 图片 ----
    print("4. 图片")
    r = call("convert_media", {"path": "图.png", "to": "jpg", "quality": "small"})
    jpg = work / "图.jpg"
    check("png → jpg 生成了", jpg.is_file() and jpg.stat().st_size > 500, jpg)
    with Image.open(jpg) as im2:
        check("透明底铺白了（不是黑块）", im2.mode == "RGB"
              and im2.getpixel((590, 390))[0] > 240, im2.mode)
    call("convert_media", {"path": "噪点.png", "to": "jpg", "quality": "high"})
    call("convert_media", {"path": "噪点.png", "to": "jpg", "quality": "small"})
    hi, lo = work / "噪点.jpg", work / "噪点 (2).jpg"
    check("quality 真起作用（small 比 high 小）",
          lo.is_file() and hi.is_file() and lo.stat().st_size < hi.stat().st_size,
          f"{lo.stat().st_size if lo.exists() else '?'} < {hi.stat().st_size if hi.exists() else '?'}")

    r = call("convert_media", {"path": "图.png", "to": "webp", "resize": 200})
    webp = work / "图.webp"
    check("png → webp + 缩放", webp.is_file() and max(Image.open(webp).size) == 200,
          Image.open(webp).size if webp.exists() else r)

    # EXIF 旋转：手机竖拍的图，宽高在元数据里反着写
    raw = work / "竖拍.jpg"
    with Image.new("RGB", (800, 400), (200, 60, 60)) as im3:
        ex = Image.Exif()
        ex[274] = 6                      # orientation = 顺时针转 90°
        im3.save(raw, "JPEG", exif=ex)
    call("convert_media", {"path": "竖拍.jpg", "to": "png"})
    up = work / "竖拍.png"
    check("按 EXIF 摆正（横的转成竖的）",
          up.is_file() and Image.open(up).size == (400, 800),
          Image.open(up).size if up.exists() else "没出来")

    # ---- 5. 落点与边界 ----
    print("5. 落点与边界")
    dst = work / "交付" / "成品.m4a"
    dst.parent.mkdir(exist_ok=True)
    r = call("convert_media", {"path": "素材.mp4", "to": "m4a", "out": "交付/成品.m4a"})
    check("out 指哪落哪", dst.is_file(), r)
    check("out 出去的回执带完整路径", str(dst) in r, r.splitlines()[-1])

    r = call("convert_media", {"path": "素材.mp4", "to": ""})
    check("目标格式空着时说清楚", "不支持" in r, r)
    r = call("convert_media", {"path": "没有这个.mp4", "to": "mp3"})
    check("源文件不存在时说清楚", "不存在" in r, r)
    r = call("convert_media", {"path": "素材.mp4", "to": "mp3", "out": r"D:\Windows\evil.mp3"})
    check("越过工作目录的 out 被挡", "越界" in r, r[:120])

    # ---- 6. 登记 ----
    print("6. 登记")
    check("工具数是 68", len(registry.REGISTRY) == 68, len(registry.REGISTRY))
    from core.toolnames import ZH
    check("中文名叫格式转换", ZH.get("convert_media") == "格式转换", ZH.get("convert_media"))
    from core.agent import Agent
    check("给用户的成品才出卡（映射到 out）",
          Agent.ARTIFACT_ARGS.get("convert_media") == "out", Agent.ARTIFACT_ARGS.get("convert_media"))
    from core import verify
    acc = []
    verify.note(acc, "convert_media", {"path": "素材.mp4", "to": "m4a", "out": "交付/成品.m4a"})
    check("自检记下了 out（不是拿源文件凑数）",
          acc and acc[0].get("path") == "交付/成品.m4a" and not acc[0].get("opaque"), acc)
    acc2 = []
    verify.note(acc2, "convert_media", {"path": "素材.mp4", "to": "mp3"})
    check("没给 out 时明说没核（不猜落点）",
          acc2 and acc2[0].get("opaque") is True, acc2)
    v = verify.check(acc, str(work), answer="转好了，文件在", ask="转成 m4a")
    check("自检核得出来（文件在、报字节）",
          v["ok"] and any("转出来的" in x for x in v["lines"]), v["lines"])
    t = registry.REGISTRY["convert_media"]
    check("是写类工具（排队执行，不并发）", t.mode == "write" and not t.par, (t.mode, t.par))

    ok = all(checks)
    print(f"\n格式转换测试 {sum(checks)}/{len(checks)}:", "通过" if ok else "失败")
    shutil.rmtree(work, ignore_errors=True)
    shutil.rmtree(bak, ignore_errors=True)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
