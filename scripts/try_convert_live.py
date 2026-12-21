"""真机验证：模型会不会用 `convert_media` 换格式，而不是 run_shell 拼 ffmpeg。

样本现造：6 秒的 mp4，带一句真中文语音。要求「把声音抽成 mp3，放到 交付\\声音.mp3」——
既看它走不走这条专口，也看它记不记得给 out（不给 out 就不出产物卡，用户拿不到东西）。

判据四条，全硬：
  1. 真调了 `convert_media`；
  2. 目标文件真落在指的那个路径上（不是源文件旁边）；
  3. ffprobe 认它是 mp3 音轨；
  4. 回答里报了体积 / 时长这类实数，而不是一句「转好了」。
"""
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import config, events, media, tools  # noqa: E402
from core.agent import Agent  # noqa: E402
from core.session import Session  # noqa: E402

checks = []


def chk(name, ok, detail=""):
    checks.append(bool(ok))
    print(("  ok  " if ok else "  NG  ") + name + (f"   [{detail}]" if detail else ""))


def main():
    cfg = config.load()
    tools.configure(cfg)
    tools.load_builtin()
    wd = Path(cfg.get("work_dir"))

    d = wd / "_转格式样本"
    d.mkdir(parents=True, exist_ok=True)
    vid = d / "会议片段.mp4"
    voice = ROOT / "tests" / "assets" / "asr-zh.wav"
    subprocess.run([media._exe("ffmpeg"), "-v", "error", "-y", "-f", "lavfi",
                    "-i", "testsrc2=size=640x360:rate=25:duration=6",
                    "-i", str(voice), "-shortest", "-c:a", "aac",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", str(vid)],
                   check=True, timeout=120)
    dst = d / "交付" / "声音.mp3"
    print(f"样本：{vid}（{vid.stat().st_size / 1024:.0f}KB）→ 目标 {dst}")

    calls, answer, notes, raw = [], [], [], []

    def emit(ev):
        t = ev.get("type")
        if t == events.TOOL_CALL:
            calls.append(ev.get("name"))
            raw.append(str(ev.get("args") or ""))
        elif t == events.DELTA:
            answer.append(ev.get("text") or "")
        elif t == events.NOTE:
            notes.append(ev.get("text") or "")
        elif t == events.ERROR:
            print("  模型报错:", ev.get("message"))

    task = (f"{vid} 这个视频，把里面的声音抽出来存成 mp3，"
            f"放到 {dst}。转完告诉我文件多大、多长。")
    sess = Session()
    sess.messages.append({"role": "user", "content": task})

    print("\n— 交给真实模型 —")
    t0 = time.time()
    Agent(cfg, emit, sess).run()
    cost = time.time() - t0
    text = "".join(answer)
    print(f"  用时 {cost:.1f}s，调了 {len(calls)} 次：{calls}")
    print("— 它说 —")
    for ln in text.strip().splitlines()[:10]:
        print("  " + ln)

    chk("用了 convert_media", "convert_media" in calls, calls)
    # 它可以用 shell「看一眼文件在不在」（dir / Get-Item 都行），但不该拿 shell 去拼 ffmpeg
    chk("没拿 shell 硬拼 ffmpeg", not any("ffmpeg" in x.lower() for x in raw),
        [x for x in raw if "ffmpeg" in x.lower()] or calls)
    chk("文件落在指的那个路径上", dst.is_file() and dst.stat().st_size > 1000,
        f"{dst.stat().st_size} 字节" if dst.exists() else "没落盘")
    ok_mp3 = False
    if dst.is_file():
        info = media.probe(dst)
        ok_mp3 = info.get("acodec") == "mp3"
    chk("ffprobe 认它是 mp3 音轨", ok_mp3)
    chk("报了实数（体积 / 时长）", any(k in text for k in ("KB", "MB", "秒", "s")), text[:120])
    chk("没有报错崩掉", not any("失败" in n and "✗" in n for n in notes), notes[:2])

    print(f"\n真机格式转换 {sum(checks)}/{len(checks)}:",
          "通过" if all(checks) else "失败", f"· {cost:.1f}s")

    import shutil
    shutil.rmtree(d, ignore_errors=True)
    return 0 if all(checks) else 1


if __name__ == "__main__":
    sys.exit(main())
