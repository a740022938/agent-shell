"""真机验证：模型会不会用「媒体信息 / 抽帧 / 转写」这三件，而不是硬啃 read_file。

样本现造：6 秒 25fps 的测试画面 + 一段真中文语音（「开饭时间早上9点至下午5点」）。
一句话问它三件事（多长 / 多少帧率 / 说了什么），看它走不走 `media_probe` + `audio_text`。

判据四条，全硬：
  1. 真调了 `media_probe`（不是拿 read_file 硬啃视频）；
  2. 真调了 `audio_text`；
  3. 回答里有 25（帧率）和「开饭时间」（转写出来的话）；
  4. 收尾自检没有崩（这轮是只读活，自检不该报假账）。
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

    d = wd / "_音视频样本"
    d.mkdir(parents=True, exist_ok=True)
    vid = d / "会议片段.mp4"
    voice = ROOT / "tests" / "assets" / "asr-zh.wav"
    subprocess.run([media._exe("ffmpeg"), "-v", "error", "-y", "-f", "lavfi",
                    "-i", "testsrc2=size=640x360:rate=25:duration=6",
                    "-i", str(voice), "-shortest", "-c:a", "aac",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", str(vid)],
                   check=True, timeout=120)
    print(f"样本：{vid}（{vid.stat().st_size / 1024:.0f}KB）")

    calls, answer, notes = [], [], []

    def emit(ev):
        t = ev.get("type")
        if t == events.TOOL_CALL:
            calls.append(ev.get("name"))
        elif t == events.DELTA:
            answer.append(ev.get("text") or "")
        elif t == events.NOTE:
            notes.append(ev.get("text") or "")
        elif t == events.ERROR:
            print("  模型报错:", ev.get("message"))

    task = (f"{vid} 这段视频，帮我看看：\n"
            "1) 多长？帧率多少？有没有声音？\n"
            "2) 里面说的话是什么？\n")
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

    chk("用了 media_probe 问数字", "media_probe" in calls, calls)
    chk("用了 audio_text 听声音", "audio_text" in calls, calls)
    chk("帧率 25 报出来了", "25" in text, text[:120])
    chk("转写的话在回答里", "开饭时间" in text, text[:200])
    chk("没有报错崩掉", not any("失败" in n and "✗" in n for n in notes), notes[:2])

    print(f"\n真机音视频 {sum(checks)}/{len(checks)}:",
          "通过" if all(checks) else "失败", f"· {cost:.1f}s")

    try:
        for p in d.iterdir():
            p.unlink()
        d.rmdir()
    except OSError:
        pass
    return 0 if all(checks) else 1


if __name__ == "__main__":
    sys.exit(main())
