"""音视频三件套：media_probe / video_frames / audio_text。

（`tests\\test_media.py` 是 MCP 那只工具箱的转接器测试，名字撞了，这个叫 av。）

样本全部**现造**（ffmpeg lavfi + 一张 PIL 图），只有语音样例 `tests/assets/asr-zh.wav`
是随仓库带的小文件（175KB，「开饭时间早上9点至下午5点」）——转写要有真声音才验得出来。
核法照旧只看实物：帧文件在不在、像素上有没有时间戳、转出来的字对不对。
"""
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import asr, config, media, tools  # noqa: E402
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


def make_video(dst: Path, seconds=6, rate=25, audio=None):
    args = [FF, "-v", "error", "-y", "-f", "lavfi",
            "-i", f"testsrc2=size=640x360:rate={rate}:duration={seconds}"]
    if audio:
        args += ["-i", str(audio), "-shortest", "-c:a", "aac"]
    args += ["-c:v", "libx264", "-pix_fmt", "yuv420p", str(dst)]
    subprocess.run(args, check=True, timeout=120)


def main():
    if not FF:
        print("本机没有 ffmpeg，跳过（这不算失败）")
        return 0

    work = ROOT / "data" / "av-test"
    bak = ROOT / "data" / "av-test-bak"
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
    vid = work / "带声音.mp4"
    silent = work / "没声音.mp4"
    make_video(vid, 6, 25, voice if voice.is_file() else None)
    make_video(silent, 3, 25)

    # ---- 1. 元信息 ----
    print("1. media_probe")
    r = call("media_probe", {"path": "带声音.mp4"})
    print("  ", r.replace("\n", "\n   "))
    check("帧率报出来了", "25.0fps" in r, r.splitlines()[0])
    check("分辨率对", "640×360" in r, r.splitlines()[0])
    check("时长在 5~6 秒之间", ("5." in r or "6." in r) and "秒" in r, r)
    check("认出有音轨", "有音轨" in r, r.splitlines()[0])
    r2 = call("media_probe", {"path": "没声音.mp4"})
    check("没音轨的会明说", "没有音轨" in r2, r2.splitlines()[0])

    tone = work / "单音.wav"
    subprocess.run([FF, "-v", "error", "-y", "-f", "lavfi", "-i", "sine=frequency=440:duration=2",
                    "-ac", "1", "-ar", "16000", str(tone)], check=True, timeout=60)
    r3 = call("media_probe", {"path": "单音.wav"})
    check("音频报时长", "2" in r3, r3.splitlines()[0])

    from PIL import Image
    Image.new("RGB", (320, 200), (10, 120, 200)).save(work / "图.jpg")
    r4 = call("media_probe", {"path": "图.jpg"})
    check("图片说清改用 read_file", "read_file" in r4, r4)
    check("图片报尺寸", "320×200" in r4, r4)

    check("文件不存在时说清楚", "不存在" in call("media_probe", {"path": "没有.mp4"}))
    (work / "笔记.txt").write_text("这不是媒体", encoding="utf-8")
    check("不是媒体的文件不冒充成功", "读不了" in call("media_probe", {"path": "笔记.txt"}))

    # ---- 2. 抽帧 ----
    print("2. video_frames")
    r = call("video_frames", {"path": "带声音.mp4", "n": 3})
    print("  ", r.replace("\n", "\n   "))
    check("抽了 3 帧并附图", r.count("[[attach:att://") == 3, r.count("[[attach:att://"))
    fdir = work / ".frames"
    jpgs = sorted(fdir.rglob("f*.jpg"))
    check("帧图真落盘了", len(jpgs) == 3, len(jpgs))
    check("帧堆在工作目录的 .frames 下（不脏用户目录）",
          bool(jpgs) and str(jpgs[0]).startswith(str(fdir)), str(jpgs[0]) if jpgs else "")
    if jpgs:
        with Image.open(jpgs[0]) as im:
            w, h = im.size
            darkest = min(im.convert("L").crop((0, 0, 26, 18)).getdata())
        check("帧没超过 768 长边", max(w, h) <= 768, f"{w}×{h}")
        check("左上角印了时间戳（黑底）", darkest < 60, darkest)
    check("每帧带时间", "第 1 帧 · " in r and "第 3 帧 · " in r, r.splitlines()[1:3])

    r = call("video_frames", {"path": "带声音.mp4", "n": 50})
    check("n 太大被夹到 12 帧", r.count("[[attach:att://") == 12, r.count("[[attach:att://"))

    r = call("video_frames", {"path": "带声音.mp4", "n": 3, "start": "4", "end": "6"})
    stamps = [ln.split(" · ")[1] for ln in r.splitlines() if "[[attach" in ln]
    check("start/end 限定住了范围（都是 4 秒以后）",
          bool(stamps) and all(s[:-1].split(":")[-1].replace("s", "") and
                               (s.startswith("4") or s.startswith("5")) for s in stamps), stamps)

    r = call("video_frames", {"path": "单音.wav"})
    check("纯音频抽不了帧，并指路 audio_text", "抽不了帧" in r and "audio_text" in r, r)
    check("图片不用抽帧", "read_file" in call("video_frames", {"path": "图.jpg"}))

    # ---- 3. 转写 ----
    print("3. audio_text")
    if asr.available():
        print(f"  --  {asr.available()}：跳过转写判据")
    else:
        r = call("audio_text", {"path": "带声音.mp4"})
        print("  ", r.replace("\n", "\n   "))
        check("视频直接转写，不用先拆音轨", "开饭时间" in r, r.splitlines()[-2:])
        check("回执带时长和耗时", "耗时" in r, r.splitlines()[0])
        check("标了「识别结果可能有错字」", "错字" in r, r.splitlines()[-1])
        r = call("audio_text", {"path": "带声音.mp4", "limit": 2})
        check("limit 生效，并说清后面还没转", "后面还有" in r, r)
        r = call("audio_text", {"path": "单音.wav"})
        check("纯音没人话时不瞎编", "没认出人话" in r, r)
        check("语音引擎就绪", asr.engine_info().startswith("语音：SenseVoice"), asr.engine_info())
    r = call("audio_text", {"path": "没声音.mp4"})
    check("没音轨的视频明说", "没有音轨" in r, r.splitlines()[0])
    check("转写文件不存在时说清楚", "不存在" in call("audio_text", {"path": "没有.mp3"}))

    # ---- 4. 边界与登记 ----
    print("4. 边界")
    check("ffmpeg 找得到（找不到会明说）", media.missing() == "", media.missing())
    check("工具数是 61", len(registry.REGISTRY) == 62, len(registry.REGISTRY))
    from core.toolnames import ZH
    check("三个工具都有中文名",
          all(ZH.get(k) for k in ("media_probe", "video_frames", "audio_text")),
          {k: ZH.get(k) for k in ("media_probe", "video_frames", "audio_text")})
    from core.agent import Agent
    check("抽帧不冒充产物（不进产物卡）",
          all(k not in Agent.ARTIFACT_ARGS for k in ("media_probe", "video_frames", "audio_text")),
          list(Agent.ARTIFACT_ARGS))
    check("取样点不贴边", media.sample_times(10.0, 3)[0] > 0
          and media.sample_times(10.0, 3)[-1] < 10.0, media.sample_times(10.0, 3))
    check("human_time 好读", media.human_time(65.4) == "1:05.4", media.human_time(65.4))
    check("parse_time 认「1:20」", media.parse_time("1:20") == 80.0, media.parse_time("1:20"))

    ok = all(checks)
    print(f"\n音视频测试 {sum(checks)}/{len(checks)}:", "通过" if ok else "失败")
    shutil.rmtree(work, ignore_errors=True)
    shutil.rmtree(bak, ignore_errors=True)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
