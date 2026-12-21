"""看图通道：附件仓库 / token 估算 / 存档往返 / 界面收发。

这里最容易坏的是两件事：
  1. base64 被算进 token（一张图就能吃掉整个预算）
  2. 图片内容被写进会话文件（几次对话就几十 MB）
所以这两条各有一个专门的断言盯着。
"""
import copy
import io
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PIL import Image                                        # noqa: E402

from core import agent, attach, config, context, session      # noqa: E402

# 附件库改到临时目录：这里要存好几张图验证去重，落进用户真正的 data\attachments
# 就是几张按哈希命名的孤儿（每跑一次多一点，没人会去手工清）。
attach.DIR = tempfile.mkdtemp(prefix="attach-test-")

PASS = FAIL = 0


def chk(name, ok, extra=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  ok  {name}")
    else:
        FAIL += 1
        print(f" FAIL {name}  {extra}")


def png_bytes(color="white", size=(48, 32)):
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, format="PNG")
    return buf.getvalue()


print("— 附件仓库 —")
a1 = attach.save_bytes(png_bytes("red"), ".png")
a2 = attach.save_bytes(png_bytes("red"), ".png")
a3 = attach.save_bytes(png_bytes("blue"), ".png")
chk("同内容同 id（自动去重）", a1 == a2, (a1, a2))
chk("不同内容不同 id", a1 != a3, (a1, a3))
chk("id 是 16 位十六进制", len(a1) == 16 and all(c in "0123456789abcdef" for c in a1), a1)
chk("能找回文件", attach.path_of(a1) and attach.path_of(a1).exists())
chk("不认的 id 返回 None", attach.path_of("../../etc/passwd") is None)
uri = attach.data_uri(a1)
chk("data URI 形状对", uri.startswith("data:image/png;base64,"), (uri or "")[:40])
chk("data URI 能解回原图", attach.data_uri(a1) == uri)

print("— 发请求前才展开 —")
msg = {"role": "user", "content": "这是什么",
       "images": [a1, a3]}
msgs = [{"role": "system", "content": "sys"}, agent.wire_message(msg, True), {"role": "user", "content": "纯文字"}]
out = attach.expand(msgs)
parts = out[1]["content"]
chk("拼成多模态数组", isinstance(parts, list) and len(parts) == 3, parts)
chk("文字在第一位", parts[0] == {"type": "text", "text": "这是什么"}, parts[0])
chk("两张图都展开成 data URI",
    all(p["image_url"]["url"].startswith("data:image/png;base64,") for p in parts[1:]),
    [p.get("image_url", {}).get("url", "")[:20] for p in parts[1:]])
chk("纯文字消息原样不动", out[2] is msgs[2], out[2])
chk("没污染存档里的原消息",
    msg["content"] == "这是什么" and msg["images"] == [a1, a3], msg)
chk("存档里没有 base64", "data:" not in str(msg))

# 再来一张"真实照片那么大"的：随机像素，压不动
import random                                            # noqa: E402
noise = Image.new("RGB", (240, 180))
noise.putdata([(random.randrange(256), random.randrange(256),
                random.randrange(256)) for _ in range(240 * 180)])
buf2 = io.BytesIO()
noise.save(buf2, format="PNG")
a_big = attach.save_bytes(buf2.getvalue(), ".png")
uri_big = attach.data_uri(a_big)
chk("真照片 base64 确实很长（说明这条断言有意义）", len(uri_big) > 100000, len(uri_big))
t_big = context.estimate([{"role": "user", "content": [
    {"type": "image_url", "image_url": {"url": uri_big}}]}])
chk("再大的图也只算一个固定值",
    t_big < context.IMAGE_TOKENS + 100, (len(uri_big), t_big))

gone = attach.expand([{"role": "user", "content": [
    {"type": "image_url", "image_url": {"url": "att://ffffffffffffffff"}}]}])
chk("图丢了变一句说明，不炸",
    gone[0]["content"][0].get("type") == "text", gone[0]["content"])
chk("数得清几张图", attach.count(msgs) == 2, attach.count(msgs))

print("— token 估算不按 base64 算 —")
one_img = [{"role": "user", "content": [
    {"type": "text", "text": "看图"},
    {"type": "image_url", "image_url": {"url": uri}}]}]
t = context.estimate(one_img)
chk(f"一张图≈{context.IMAGE_TOKENS}，不是几万",
    context.IMAGE_TOKENS < t < context.IMAGE_TOKENS + 200, t)

many = [{"role": "user", "content": [
    {"type": "image_url", "image_url": {"url": uri}} for _ in range(5)]}]
chk("五张图约五倍", abs(context.estimate(many) - 5 * context.IMAGE_TOKENS) < 300,
    context.estimate(many))

print("— 会话存档：只存 id —")
s = session.Session()
s.add_user("看这两张", [a1, a3])
d = s.to_dict()
back = session.Session.from_dict(copy.deepcopy(d))
chk("images 存下来了", back.messages[0]["images"] == [a1, a3], back.messages[0])
chk("content 还是纯文字", back.messages[0]["content"] == "看这两张")
chk("会话 json 很小", len(str(d)) < 500, len(str(d)))
chk("标题仍是那句话", back.make_title() == "看这两张", back.make_title())
s.add_user("没图的一句")
chk("没图就不写 images 键", "images" not in s.messages[1], s.messages[1])

print("— 模型不看图就降级 —")
m = {"role": "user", "content": "看看", "images": [a1]}
seen = agent.wire_message(m, True)
blind = agent.wire_message(m, False)
chk("能看：发图", [p["type"] for p in seen["content"]] == ["text", "image_url"],
    seen["content"])
chk("不能看：原话保留 + 加一句说明，不夹图",
    [p["type"] for p in blind["content"]] == ["text", "text"]
    and "1 张图" in blind["content"][1]["text"], blind["content"])
chk("没图的消息原样返回", agent.wire_message({"role": "user", "content": "x"}, False)
    == {"role": "user", "content": "x"})
chk("只发图也能组出数组",
    [p["type"] for p in agent.wire_message(
        {"role": "user", "content": "", "images": [a1]}, True)["content"]] == ["image_url"])

print("— 界面：粘贴 / 拖入 / 发送 / 恢复 —")
from PySide6.QtWidgets import QApplication               # noqa: E402
from PySide6.QtGui import QImage                          # noqa: E402
from PySide6.QtCore import QMimeData                     # noqa: E402

app = QApplication.instance() or QApplication([])

from ui.main_window import MainWindow                     # noqa: E402
from ui.widgets import chat_view as CV                    # noqa: E402

w = MainWindow()
w.input.clear()
chk("一开始没有附件", w._atts == [] and not w.att_bar.isVisible())

# 粘贴闸门：纯截图也要放行。QTextEdit 默认 canInsert 只认文字/HTML，纯图会被
# 判 False 直接拦下，收图逻辑根本收不到——这条回归盯的就是这道闸。
shot = QImage(40, 40, QImage.Format_RGB32)
shot.fill(0x3366CC)
md_img = QMimeData()
md_img.setImageData(shot)
chk("纯图能过粘贴闸门（canInsert）", w.input.canInsertFromMimeData(md_img) is True)

md_txt = QMimeData()
md_txt.setText("hello")
chk("纯文字闸门照常放行", w.input.canInsertFromMimeData(md_txt) is True)

# 真走收图入口（不再直接 emit 信号），图进附件条
w.input.insertFromMimeData(md_img)
chk("粘贴纯图后进了附件条", len(w._atts) == 1, w._atts)
chk("附件条露出来了", not w.att_bar.isHidden())
chk("纯图不往文本框写字", w.input.toPlainText() == "", w.input.toPlainText())

tmp = os.path.join(tempfile.gettempdir(), "attach-drop-test.png")
with open(tmp, "wb") as f:
    f.write(png_bytes("green"))
w._on_files_dropped([tmp])
chk("拖图片进附件，不写进文本框", len(w._atts) == 2 and w.input.toPlainText() == "",
    (w._atts, w.input.toPlainText()))

w._on_files_dropped(["C:/some/real.txt"])
chk("拖普通文件还是走老路（写路径）", "real.txt" in w.input.toPlainText(),
    w.input.toPlainText())
w.input.clear()

w._del_att(w._atts[0])
chk("能删掉一张", len(w._atts) == 1)

# 发送：拦掉真线程，只看组装（session 走真逻辑，才能验存档）
class _Sig:
    def emit(self, *a):
        pass

    def connect(self, *a):
        pass


class _NoThread:
    """假 worker：只记着被启动过，不真发请求。"""

    event = _Sig()
    finished = _Sig()

    def start(self):
        pass

    def isRunning(self):
        return False

    def wait(self, *a):
        return True


import ui.main_window as MW                               # noqa: E402
MW.AgentWorker = lambda *a, **k: _NoThread()
w.input.setPlainText("这张图里有几只猫")
n_msgs = len(w.agent.session.messages)
w._send()
last = w.agent.session.messages[-1]
chk("会话里记下了图和字",
    last.get("role") == "user" and last.get("content") == "这张图里有几只猫"
    and len(last.get("images") or []) == 1, last)
chk("确实新增了一条", len(w.agent.session.messages) == n_msgs + 1)
chk("发完附件条清空", w._atts == [] and w.att_bar.isHidden(), w._atts)
imgs_sent = last["images"]

bubble = w.chat.findChild(CV.UserBubble)
chk("气泡画出来了", bubble is not None)
thumbs = w.chat.findChildren(CV._Thumb) if bubble else []
chk("气泡里有缩略图", len(thumbs) >= 1, len(thumbs))

# 恢复会话
w.chat.render_history(w.agent.session.messages)
thumbs2 = w.chat.findChildren(CV._Thumb)
chk("重开会话缩略图还在", len(thumbs2) >= 1, len(thumbs2))

# 只发图不写字
w.input.clear()
w.input.image_pasted.emit(shot)
n_before = len(w.chat.findChildren(CV.UserBubble))
n_msgs = len(w.agent.session.messages)
w._send()
last = w.agent.session.messages[-1]
chk("只发图也能发出去", last.get("role") == "user" and last.get("content") == ""
    and len(last.get("images") or []) == 1, last)
chk("条数对得上", len(w.agent.session.messages) == n_msgs + 1)
bubbles = w.chat.findChildren(CV.UserBubble)
chk("空文字气泡被隐藏", len(bubbles) > n_before and bubbles[-1].label.isHidden())

w.close()
print(f"\n{PASS} 通过 / {FAIL} 失败")
sys.exit(1 if FAIL else 0)
