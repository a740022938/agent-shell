"""真机验证：纯文本模型（DeepSeek）读用户贴的截图。

它天生看不见图。以前只能得到一句「内容未知」，现在本机 OCR 先把字认出来喂给它。
图里写的是时间、地点、编号——它不可能凭上下文猜中，答对就说明 OCR 真通了。
"""
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import attach, config, events, tools  # noqa: E402
from core.agent import Agent  # noqa: E402
from core.session import Session  # noqa: E402

checks = []
FONT = r"C:\Windows\Fonts\msyh.ttc"
LINES = ["会议通知", "时间改到 14:30", "地点 B座 302"]


def chk(name, ok, detail=""):
    checks.append(bool(ok))
    print(("  ok  " if ok else "  NG  ") + name + (f"   [{detail}]" if detail else ""))


def main():
    cfg = config.load()
    cfg["provider"] = "deepseek"
    cfg["providers"]["deepseek"]["model"] = "deepseek-chat"

    from PIL import Image, ImageDraw, ImageFont

    tmp = Path(config.ROOT) / "data" / "tmp"
    tmp.mkdir(parents=True, exist_ok=True)
    png = tmp / "会议通知.png"
    im = Image.new("RGB", (820, 320), (255, 255, 255))
    d = ImageDraw.Draw(im)
    f = ImageFont.truetype(FONT, 40)
    y = 30
    for ln in LINES:
        d.text((40, y), ln, font=f, fill=(15, 15, 15))
        y += 78
    im.save(png)
    aid = attach.save_file(str(png))
    print(f"样本图：{png} → 附件 {aid}")

    tools.configure(cfg)
    tools.load_builtin()

    calls, answer = [], []

    def emit(ev):
        t = ev.get("type")
        if t == events.STATUS and "不看图" in (ev.get("text") or ""):
            print("  状态栏:", ev.get("text"))
        elif t == events.TOOL_CALL:
            calls.append(ev.get("name"))
        elif t == events.DELTA:
            answer.append(ev.get("text") or "")
        elif t == events.ERROR:
            print("  模型报错:", ev.get("message"))

    sess = Session()
    sess.messages.append({"role": "user",
                          "content": "我贴了张截图，别调工具，直接告诉我里面写了什么。",
                          "images": [aid]})

    print("\n— 交给 DeepSeek（纯文本模型）—")
    t0 = time.time()
    Agent(cfg, emit, sess).run()
    text = "".join(answer)
    print(f"  用时 {time.time()-t0:.1f}s，工具调用 {calls or '无'}")
    print("— 它说 —")
    for ln in text.strip().splitlines()[:10]:
        print("  " + ln)

    flat = text.replace(" ", "")
    chk("认出时间 14:30", "14:30" in flat or "14：30" in flat)
    chk("认出地点 B座302", "B座" in flat and "302" in flat)
    chk("认出标题「会议通知」", "会议通知" in flat)

    print(f"\n纯文本模型读截图 {sum(checks)}/{len(checks)}:",
          "通过" if all(checks) else "失败")

    try:
        png.unlink()
    except OSError:
        pass
    return 0 if all(checks) else 1


if __name__ == "__main__":
    sys.exit(main())
