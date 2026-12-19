"""真机验证：让真实模型读一份「扫描件」和一张截图，答出只有认字才知道的东西。

考的是 OCR 这条链路真的通了：图像 → 文字 → 模型 → 答案。
样本是现造的：把文字画成图，再塞进空白 PDF（整页图、没有文字层），
结构和真扫描件一样。答案里的批次号 / 那句原话，模型猜不出来。
"""
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import config, events, tools  # noqa: E402
from core.agent import Agent  # noqa: E402
from core.session import Session  # noqa: E402

checks = []
FONT = r"C:\Windows\Fonts\msyh.ttc"

SCAN_LINES = [
    "啤酒花采收与投放记录",
    "批次编号 0721",
    "本批次使用深色麦芽百分之十二",
    "发酵温度十九摄氏度",
]

SHOT_LINE = "冷藏柜钥匙在左边第三个抽屉"


def chk(name, ok, detail=""):
    checks.append(bool(ok))
    print(("  ok  " if ok else "  NG  ") + name + (f"   [{detail}]" if detail else ""))


def draw(lines, size, font_size, path):
    from PIL import Image, ImageDraw, ImageFont

    im = Image.new("RGB", size, (255, 255, 255))
    d = ImageDraw.Draw(im)
    font = ImageFont.truetype(FONT, font_size)
    y = font_size * 2
    for ln in lines:
        d.text((font_size, y), ln, font=font, fill=(15, 15, 15))
        y += int(font_size * 1.9)
    im.save(path)
    return path


def main():
    cfg = config.load()
    tools.configure(cfg)
    tools.load_builtin()
    wd = Path(cfg.get("work_dir") or ".")

    import pymupdf

    sample = wd / "_真机OCR"
    sample.mkdir(parents=True, exist_ok=True)

    page_png = draw(SCAN_LINES, (1240, 1754), 46, sample / "扫描页.png")
    pdf = sample / "批次记录.pdf"
    doc = pymupdf.open()
    p = doc.new_page(width=595, height=842)
    p.insert_image(pymupdf.Rect(0, 0, 595, 842), filename=str(page_png))
    doc.save(str(pdf))
    doc.close()

    shot = draw([SHOT_LINE], (900, 240), 40, sample / "便签截图.png")
    print(f"样本：{pdf}（无文字层的扫描件）、{shot}")

    calls, answer = [], []

    def emit(ev):
        t = ev.get("type")
        if t == events.TOOL_CALL:
            calls.append((ev.get("name"), ev.get("args")))
        elif t == events.DELTA:
            answer.append(ev.get("text") or "")
        elif t == events.ERROR:
            print("  模型报错:", ev.get("message"))

    task = (f"用 read_file 读这份扫描版 PDF：{pdf}，告诉我里面的批次编号（四位数）"
            f"和用到的麦芽是什么。然后再读这张截图：{shot}，把图里那句话原样说出来。")
    sess = Session()
    sess.messages.append({"role": "user", "content": task})

    print("\n— 交给真实模型 —")
    t0 = time.time()
    Agent(cfg, emit, sess).run()
    cost = time.time() - t0
    text = "".join(answer)
    print(f"  用时 {cost:.1f}s，{len(calls)} 次工具调用")
    for name, args in calls[:6]:
        print(f"    · {name} {str(args)[:80]}")
    print("— 它说 —")
    for ln in text.strip().splitlines()[:14]:
        print("  " + ln)

    names = [c[0] for c in calls]
    chk("调了 read_file", "read_file" in names, names[:3])
    chk("读出批次号 0721", "0721" in text)
    chk("读出「深色麦芽」", "深色麦芽" in text.replace(" ", ""))
    chk("读出截图里的那句话", "第三个抽屉" in text.replace(" ", ""))

    print(f"\n真机 OCR {sum(checks)}/{len(checks)}:",
          "通过" if all(checks) else "失败")

    try:
        for f in sample.iterdir():
            f.unlink()
        sample.rmdir()
    except OSError:
        pass
    return 0 if all(checks) else 1


if __name__ == "__main__":
    sys.exit(main())
