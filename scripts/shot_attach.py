"""演示看图通道：附件条 + 带图的用户气泡 + 模型看图后的回答。"""
import io
import os
import sys
from pathlib import Path

if "--offscreen" in sys.argv:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PIL import Image, ImageDraw                              # noqa: E402
from PySide6.QtCore import QTimer                             # noqa: E402
from PySide6.QtWidgets import QApplication                    # noqa: E402

from core import attach                                       # noqa: E402
from ui import theme                                          # noqa: E402
from ui.main_window import MainWindow                         # noqa: E402


def make(kind: str, color: str, size=(420, 300)) -> str:
    """造几张"像截图"的图，别用纯色，不然缩略图看不出内容。"""
    img = Image.new("RGB", size, "white")
    d = ImageDraw.Draw(img)
    if kind == "chart":
        d.rectangle((30, 30, 390, 270), outline=color, width=3)
        for i, h in enumerate((60, 110, 80, 150, 120)):
            d.rectangle((60 + i * 62, 250 - h, 100 + i * 62, 250), fill=color)
    elif kind == "text":
        for i in range(8):
            d.rectangle((40, 40 + i * 28, 380 - (i % 3) * 60, 56 + i * 28), fill="#d8d8d8")
        d.rectangle((40, 40, 200, 58), fill=color)
    else:
        d.ellipse((60, 60, 220, 220), outline=color, width=6)
        d.polygon([(300, 80), (370, 200), (240, 200)], fill=color)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return attach.save_bytes(buf.getvalue(), ".png")


app = QApplication([])
app.setStyle("Fusion")
w = MainWindow()
w.resize(1240, 780)

forced = "dark" if "--dark" in sys.argv else ("light" if "--light" in sys.argv else None)
if forced:
    theme.force(forced)
    app.setStyleSheet(theme.qss())
    w.chat.restyle()
    w.flow.restyle()
    w._update_info()

# 支持看图的模型
caps = w.cfg["providers"]["deepseek"].setdefault("model_caps", {})
caps["deepseek-flash"] = {"tools": True, "json": True, "vision": True}

a_chart = make("chart", "#2f6fed")
a_shot = make("text", "#e0453e")
a_shape = make("shape", "#1f9d55")

w.chat.render_history([
    {"role": "user", "content": "这两张图分别是什么？", "images": [a_chart, a_shot]},
    {"role": "assistant", "content": (
        "第一张是柱状图，五根柱子从高到低大致是 150 / 120 / 110 / 80 / 60 像素，"
        "看着像周报里的走势。第二张是一段带标题的文本截图，标题行是彩色的，"
        "下面 7 行灰色正文。\n\n"
        "要我读一下第二张里的字吗？"
    )},
])

# 输入区正在准备发的三张
w._atts = [a_chart, a_shot, a_shape]
w._render_atts()
w.input.setPlainText("这三张我一起发你，第三张里画的是什么形状？")

w.show()
out = ROOT / (f"shot-attach-{forced}.png" if forced else "shot-attach.png")
QTimer.singleShot(600, lambda: (w.grab().save(str(out)), app.quit()))
app.exec()
print("saved", out, "配色:", theme.scheme())
