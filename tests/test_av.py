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

    # 竖拍：靠元数据转 90° 的那种。-display_rotation 是**输入**选项，必须在 -i 前面
    rot = work / "竖拍.mp4"
    subprocess.run([FF, "-v", "error", "-y", "-display_rotation", "90", "-i", str(vid),
                    "-c", "copy", str(rot)], check=True, timeout=60)
    ri = media.probe(rot)
    check("竖拍：分辨率按转正后报（640×360 → 360×640）",
          ri["rotation"] in (90, 270) and (ri["width"], ri["height"]) == (360, 640),
          (ri["width"], ri["height"], ri["rotation"]))
    check("竖拍：原始尺寸还留着", (ri["raw_width"], ri["raw_height"]) == (640, 360),
          (ri["raw_width"], ri["raw_height"]))
    check("竖拍：summary 明说竖拍", "竖拍" in media.summary(ri), media.summary(ri))
    rr = call("media_probe", {"path": "竖拍.mp4"})
    check("竖拍：probe 回执交代「抽帧会自动摆正」",
          "竖拍" in rr and "自动摆正" in rr, rr)
    check("旋转元数据：side_data_list 里的 -90 归一成 270（同一件事）",
          media._rotation({"side_data_list": [{"rotation": -90}]}) in (90, 270),
          media._rotation({"side_data_list": [{"rotation": -90}]}))
    check("旋转元数据：老写法 tags.rotate 也认",
          media._rotation({"tags": {"rotate": "270"}}) == 270)
    check("旋转元数据：没有就当 0", media._rotation({}) == 0 and media._rotation(None) == 0)

    check("文件不存在时说清楚", "不存在" in call("media_probe", {"path": "没有.mp4"}))
    (work / "笔记.txt").write_text("这不是媒体", encoding="utf-8")
    check("不是媒体的文件不冒充成功", "读不了" in call("media_probe", {"path": "笔记.txt"}))

    # ---- 2. 抽帧 ----
    print("2. video_frames")
    r = call("video_frames", {"path": "带声音.mp4", "n": 3})
    print("  ", r.replace("\n", "\n   "))
    nframes = sum(1 for ln in r.splitlines() if "第 " in ln and "[[attach" in ln)
    check("抽了 3 帧并附图", nframes == 3 and r.count("[[attach:att://") == 4,
          (nframes, r.count("[[attach:att://")))
    check("先给联系表、再给单帧", "联系表" in r and r.index("联系表") < r.index("第 1 帧"), r[:60])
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
    sheet_jpg = sorted(fdir.rglob("sheet.jpg"))
    check("联系表也落盘了", len(sheet_jpg) == 1, len(sheet_jpg))
    if sheet_jpg:
        with Image.open(sheet_jpg[0]) as im:
            sw, sh = im.size
        check("联系表是并排网格（不是某一张原图）", sw > 2.5 * 300 and sh < sw, f"{sw}×{sh}")
    r0 = call("video_frames", {"path": "带声音.mp4", "n": 3, "sheet": False})
    check("sheet=false 就不附联系表", "联系表" not in r0 and r0.count("[[attach:att://") == 3,
          r0.count("[[attach:att://"))

    r = call("video_frames", {"path": "带声音.mp4", "n": 50})
    n12 = sum(1 for ln in r.splitlines() if "第 " in ln and "[[attach" in ln)
    check("n 太大被夹到 12 帧", n12 == 12, (n12, r.count("[[attach:att://")))

    r = call("video_frames", {"path": "带声音.mp4", "n": 3, "start": "4", "end": "6"})
    stamps = [ln.split(" · ")[1] for ln in r.splitlines() if "第 " in ln and "[[attach" in ln]
    check("start/end 限定住了范围（都是 4 秒以后）",
          bool(stamps) and all(s[:-1].split(":")[-1].replace("s", "") and
                               (s.startswith("4") or s.startswith("5")) for s in stamps), stamps)

    fr = media.grab_frames(rot, [1.0], work / ".rotcheck", 320)
    okfr = bool(fr)
    if okfr:
        with Image.open(fr[0][1]) as im:
            fw, fh = im.size
        okfr = fh > fw and max(fw, fh) <= 320
    check("竖拍：抽出来的帧也是竖的（自动摆正、长边不超）", okfr,
          (fr[0][1].name if fr else "没抽出来"))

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
    # 分段切点：60 秒「一直在说话」，只在 22.5s 留 0.4 秒换气
    S = 16000
    fake = [0.05] * (S * 60)
    for a, d in ((22.5, 0.4), (46.8, 1.2)):     # 两处换气，第二处离 25 秒边界稍远
        for k in range(int(a * S), int((a + d) * S)):
            fake[k] = 0.0
    segs, hard = asr._segments(fake, S)
    cuts = [i / S for i, _ in segs]
    check("长音频：两处切点都落在换气处，不是一刀 25 秒",
          any(abs(c - 22.5) < 0.9 for c in cuts) and any(abs(c - 47.5) < 1.0 for c in cuts), cuts)
    check("长音频：找得到空隙就不记账", hard == 0, hard)
    check("长音频：切完仍是整段覆盖",
          segs[0][0] == 0 and segs[-1][1] == len(fake), segs[:2])
    segs2, hard2 = asr._segments([0.05] * (S * 30), S)
    check("连着说不带停：按 25 秒硬切但记账", hard2 >= 1 and len(segs2) >= 2, (hard2, len(segs2)))

    r = call("audio_text", {"path": "没声音.mp4"})
    check("没音轨的视频明说", "没有音轨" in r, r.splitlines()[0])
    check("转写文件不存在时说清楚", "不存在" in call("audio_text", {"path": "没有.mp3"}))

    # ---- 4. 边界与登记 ----
    print("4. 边界")
    check("ffmpeg 找得到（找不到会明说）", media.missing() == "", media.missing())
    check("工具数是 76", len(registry.REGISTRY) == 76, len(registry.REGISTRY))
    from core.toolnames import ZH
    check("四个工具都有中文名",
          all(ZH.get(k) for k in ("media_probe", "video_frames", "audio_text", "tts_speak")),
          {k: ZH.get(k) for k in ("media_probe", "video_frames", "audio_text", "tts_speak")})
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
