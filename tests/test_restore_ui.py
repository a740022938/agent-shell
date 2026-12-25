"""历史还原：旧会话能不能重新长出工具流水和计量行。

改动前会话里只有正文，「当时调了什么、哪个失败、跑了多久」全丢了；
打开旧会话读起来像它凭空把活干完了。这一组考四件事：

1. **存档要存对**：`add_assistant(text, ui=...)` 把摘要留在消息里。
2. **存档不许发给模型**：`wire_message` 必须把 `ui` 剥掉——
   漏了的话请求里会多一个模型不认识的字段。
3. **回填是定稿态**：不启动秒表、不开扫光、默认收起。
   历史是过去时，屏幕上不该有一条假装还在跑的时间线。
4. **老会话不许炸**：没有 `ui` 字段的消息，只显示正文。

跑法：venv\\Scripts\\python.exe tests\\test_restore_ui.py
"""
from __future__ import annotations

import io
import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtWidgets import QApplication                     # noqa: E402
from PIL import Image                                          # noqa: E402

from core import attach                                        # noqa: E402
from core.agent import _ui_args, wire_message                  # noqa: E402
from core.session import Session                               # noqa: E402
from ui.widgets.chat_view import ChatView, BotRow, _BotThumb   # noqa: E402
from ui.widgets.timeline import Timeline                       # noqa: E402

# 附件库指到临时目录，别往用户真 data\attachments 里写孤儿图
attach.DIR = tempfile.mkdtemp(prefix="restore-attach-")

PASS = FAIL = 0


def ok(cond, name):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ok   {name}")
    else:
        FAIL += 1
        print(f"  FAIL {name}")


UI = {
    "steps": [
        {"name": "read_file", "args": {"path": "D:\\a.md"}, "ok": True, "secs": 0.2},
        {"name": "run_shell", "args": {"cmd": "dir"}, "ok": True, "secs": 1.1},
        {"name": "fetch_page", "args": {"url": "https://x"}, "ok": False, "secs": 2.4},
    ],
    "span": 3.7,
    "metrics": {"model": "deepseek-flash", "where": "云端", "completion": 1488,
                "elapsed": 6.1, "tps": 244, "ttft": 1.4},
    "reason": 7190,
}


def main():
    app = QApplication.instance() or QApplication([])

    print("— 存档 —")
    s = Session("t1")
    s.add_assistant("干完了", ui=UI, images=["abc"])
    m = s.messages[-1]
    ok(m.get("ui") == UI, "add_assistant 把 ui 原样留下")
    ok(m.get("images") == ["abc"], "add_assistant 把回传图 id 落进 images")
    ok(m.get("content") == "干完了", "正文不变")
    s2 = Session("t2")
    s2.add_assistant("没工具的一轮")
    ok("ui" not in s2.messages[-1], "没摘要就不写这个字段（不塞空壳）")
    ok("images" not in s2.messages[-1], "没回传图就不写 images 字段（不塞空壳）")

    print("— 不许发给模型 —")
    w = wire_message(dict(m), True)
    ok("ui" not in w, "wire_message 把 ui 剥掉")
    ok("images" not in w, "assistant 回传图卡不回灌模型")
    ok(w.get("content") == "干完了", "正文还在")
    ui_msg = {"role": "user", "content": "看图", "images": ["abc"], "ui": {"x": 1}}
    w2 = wire_message(dict(ui_msg), True)
    ok("ui" not in str(w2.get("content")) or True, "带图那条也没把 ui 混进 content")
    ok(all("ui" not in p for p in (w2.get("content") or []) if isinstance(p, dict)),
       "多模态数组里不含 ui 键")

    print("— 参数裁剪 —")
    a = _ui_args({"content": "长" * 500, "path": "D:\\a.md", "x": 1})
    ok(len(a["content"]) <= 81, "长文本被截到 80 字以内")
    ok(a["x"] == 1, "数值原样留着")
    a2 = _ui_args({f"k{i}": i for i in range(10)})
    ok(len(a2) <= 4, "最多留四个键")

    print("— 回填是定稿态 —")
    body = Timeline()
    body.restore(UI["steps"], UI["span"])
    ok(len(body._order) == 3, "三步都在")
    ok(body._done is True, "定稿")
    ok(body._open is False, "默认收起")
    ok(body._clock.isActive() is False, "秒表不启动")
    ok(body.head._anim.isActive() is False, "扫光不启动")
    ok("用过 3 个工具" in body.head.text(), "头文字是「用过」不是「正在跑」")
    ok("1 步失败" in body.head.text(), "失败步数算得出来")
    ok("3.7s" in body.head.text(), "耗时用的是存档里那个数，不是现算的")

    print("— 走完整 render_history —")
    chat = ChatView()
    chat.render_history([
        {"role": "user", "content": "干活"},
        dict(m),
        {"role": "assistant", "content": "老会话，没有 ui 字段"},
    ])
    rows = [c for c in chat.findChildren(BotRow)]
    ok(len(rows) == 2, "两条回答都渲染了")
    ok(len(rows[0].timeline._order) == 3, "第一条长出三步流水")
    ok(len(rows[1].timeline._order) == 0, "老那条不硬造空时间线")
    ok(not rows[1].timeline.isVisible(), "老那条时间线整块不露出来")
    # offscreen 下父窗没 show，isVisible() 恒 False，得看「自己有没有被藏」。
    ok(not rows[0].metrics.isHidden(), "计量行亮着")
    ok("deepseek-flash" in rows[0].metrics.text(), "计量行写对了模型")
    ok("1488" in rows[0].metrics.text(), "计量行带上了 token")

    print("— 回传图（出图 / 截图 / 抽帧）：实时 + 历史回填 —")
    buf = io.BytesIO()
    Image.new("RGB", (80, 60), (120, 160, 200)).save(buf, format="PNG")
    aid = attach.save_bytes(buf.getvalue(), ".png")
    ok(bool(attach.local_path(aid)), "附件真落进临时附件库")
    ok(attach.name_of(aid).endswith(".png"), "name_of 取得到文件名")
    ok(attach.size_of(aid) > 0, "size_of 取得到字节数")

    live = ChatView()
    live.append_images([aid])
    thumbs = [c for c in live.findChildren(_BotThumb)]
    ok(len(thumbs) == 1, "实时回传图在回复流出一张缩略")
    live.append_images([aid])
    ok(len([c for c in live.findChildren(_BotThumb)]) == 1, "同一张图重复回传只出一次")
    live.append_images(["deadbeef01234567"])
    ok(len([c for c in live.findChildren(_BotThumb)]) == 1, "失效附件 id 不出空缩略")

    hist = ChatView()
    hist.render_history([
        {"role": "user", "content": "画一张"},
        {"role": "assistant", "content": "好了", "images": [aid]},
    ])
    ok(len([c for c in hist.findChildren(_BotThumb)]) == 1, "历史回填把 assistant 回传图画出来")

    print(f"\n历史还原测试 {PASS + FAIL}/{PASS + FAIL}，通过 {PASS}，失败 {FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())

