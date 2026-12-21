"""看图的回归测试：画面上的字能不能变成能点的坐标。

分两段：
  1. **纯逻辑**（匹配规则、排序、清单格式）——不用屏幕、不用 OCR，几毫秒跑完
  2. **真机**（真窗口、真截图、真 OCR、真点击）——只碰自己造的「看图测试台」，
     不碰你的记事本和别的程序

要在真机上验的三件事：
  - 我说的字，它能在画面上找到，并且坐标点下去真落在那块字上
  - 找不到时，它把画面上现有的字列出来（而不是只说「没找到」）
  - 那个位置被别的窗口压住时，它先说「被挡住了」，而不是盲点下去点到别人身上

跑法：venv\\Scripts\\python.exe tests\\test_see.py
"""
from __future__ import annotations

import sys
import time
from pathlib import Path
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core import see                                      # noqa: E402
from core import attach                                 # noqa: E402

# 截图 / 存图的测试要改道：不改的话每跑一次就往 data\attachments 落几张哈希命名的孤儿。
attach.DIR = tempfile.mkdtemp(prefix="attach-test-")   # 别往用户附件库里存图

BENCH = "看图测试台"
COVER = "看图遮挡板"

passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
        print(f"  ok   {name}")
    else:
        failed += 1
        print(f"  FAIL {name}  {detail}")


def boxes(*rows):
    """(文字, x, y, w, h) → see 的 boxes 形态。"""
    return [{"text": t, "x": x, "y": y, "w": w, "h": h} for t, x, y, w, h in rows]


# ---------------------------------------------------------------- 纯逻辑

def test_match():
    print("\n== 1. 匹配规则 ==")
    bx = boxes(("保存(S)", 100, 200, 80, 24),
               ("取消", 200, 200, 60, 24),
               ("文件", 10, 50, 40, 20),
               ("文件夹", 10, 80, 60, 20),
               ("A", 300, 300, 12, 20))

    h = see.match(bx, "保存")
    check("整行「保存(S)」能被「保存」命中", len(h) == 1 and h[0]["cx"] == 140, h)

    h = see.match(bx, "保 存")                     # OCR 塞了空格
    check("要找的字带空格也能命中", len(h) == 1, h)

    h = see.match(bx, "保存(S) 取消")               # 反向：盒子里是片段
    check("反向包含也算（盒子字短、要找的长）", any(x["text"] == "取消" for x in h), h)

    h = see.match(bx, "文件")
    check("「文件」同时命中「文件」和「文件夹」", len(h) == 2, [x["text"] for x in h])

    h = see.match(bx, "文件", exact=True)
    check("exact 时只认一模一样的", len(h) == 1 and h[0]["text"] == "文件", h)

    h = see.match(bx, "ABC")
    check("单字盒子不参与反向包含（找 ABC 不该命中 A）", not h, h)

    h = see.match(bx, "")
    check("空 needle 不命中任何东西", h == [], h)

    h = see.match(boxes(("下面", 0, 300, 40, 20), ("上面", 0, 100, 40, 20),
                        ("同面右", 500, 100, 40, 20)), "面")
    check("命中按 y 再 x 排（先上后下、先左后右）",
          [x["text"] for x in h] == ["上面", "同面右", "下面"], [x["text"] for x in h])

    h = see.match(boxes(("零宽", 5, 5, 0, 0)), "零宽")
    check("零宽盒子算中心点，不崩", len(h) == 1 and h[0]["cx"] == 5, h)


def test_as_text():
    print("\n== 2. 给模型的清单 ==")
    bx = boxes(("保存(S)", 100, 200, 80, 24), ("取消", 200, 200, 60, 24))
    t = see.as_text(bx)
    check("清单一行一个，带 @(中心坐标)",
          t == "保存(S) @(140,212)\n取消 @(230,212)", repr(t))

    t = see.as_text(boxes(("字" * 60, 0, 0, 10, 10)))
    check("超长行被截断并加省略号", t.endswith("… @(5,5)") and len(t) < 60, t)

    t = see.as_text(boxes(*[(f"第{i}行", 0, i * 20, 40, 18) for i in range(50)]), limit=10)
    check("超过上限时说「还有多少行」", "还有 40 行" in t, t)
    check("上限外的行不列出来", "第49行" not in t, t)

    check("一行都没有时返回空串", see.as_text([]) == "", see.as_text([]))
    check("全是空白的盒子也返回空串", see.as_text(boxes(("   ", 0, 0, 10, 10))) == "", "")


def test_coords():
    print("\n== 3. 坐标换算是同一套 ==")
    note = see.locate("一个不可能存在的字ZQZQ")
    check("locate 不抛异常，把「没找到」当结果给", note["hits"] == [], note["error"])
    check("locate 带回图有多大", note["size"][0] > 0 and note["size"][1] > 0, note["size"])

    bx, origin, size = see.screen_boxes(absolute=False)
    bx2, origin2, size2 = see.screen_boxes(absolute=True)
    check("同一块区域，相对和绝对两种取法原点一致", origin == origin2, (origin, origin2))
    if bx and bx2:
        # 两次截图之间 OCR 的行顺序未必一致，所以按「同一段文字」配对，不能直接拿 [0] 比
        want = see.match(bx2, bx[0]["text"], exact=True)
        check("绝对坐标 = 相对坐标 + 原点",
              len(want) >= 1
              and abs(want[0]["x"] - (bx[0]["x"] + origin[0])) <= 1
              and abs(want[0]["y"] - (bx[0]["y"] + origin[1])) <= 1,
              (bx[0], want[0] if want else None, origin))

    b, o, title, sz = see.window_boxes("绝对没有这个窗口的名字ZZZ")
    check("找不到窗口时四个值都空，不崩",
          b == [] and o == (0, 0) and title == "" and sz == (0, 0), (b, o, title, sz))


# ---------------------------------------------------------------- 真机

def test_live():
    print("\n== 4. 真窗口：找到、点中、被挡 ==")
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication, QLabel, QWidget

    app = QApplication.instance() or QApplication(sys.argv)

    class Bench(QWidget):
        def __init__(self):
            super().__init__()
            self.hits = 0
            self.setWindowTitle(BENCH)
            self.resize(660, 420)
            self.setStyleSheet("background:#ffffff;")
            self.lab = QLabel("目标按钮", self)
            self.lab.setStyleSheet("background:#ffffff;color:#000000;"
                                   "font-size:30pt;font-weight:bold;")
            self.lab.setAlignment(Qt.AlignCenter)
            self.lab.setGeometry(180, 280, 300, 100)

        def mousePressEvent(self, e):
            self.hits += 1

    class Cover(QWidget):
        def __init__(self):
            super().__init__()
            self.setWindowTitle(COVER)
            self.setStyleSheet("background:#ffffff;")
            lab = QLabel("挡住了一块", self)
            lab.setStyleSheet("background:#ffffff;color:#000000;font-size:24pt;")
            lab.setGeometry(10, 10, 320, 60)

    win, cover = Bench(), Cover()
    win.move(300, 200)
    win.show()
    win.raise_()
    win.activateWindow()
    for _ in range(8):
        app.processEvents()
        time.sleep(0.05)

    from core.tools import registry, loader
    loader.load_all()
    registry.set_access("full")

    # --- 认得出来吗 ---
    got = see.locate("目标按钮", window=BENCH)
    check("真窗口里认出了「目标按钮」", len(got["hits"]) >= 1, got["text"][:120])

    # --- dry_run 不点 ---
    out = registry.call("click_text", {"text": "目标按钮", "window": BENCH, "dry_run": True})
    check("dry_run 说找到了", "找到了" in out and "dry_run 没点" in out, out[:100])
    check("dry_run 真没点", win.hits == 0, win.hits)

    # --- 真点 ---
    out = registry.call("click_text", {"text": "目标按钮", "window": BENCH})
    for _ in range(10):
        app.processEvents()
        time.sleep(0.05)
    check("点到了（标签收到一次按下）", win.hits == 1, f"hits={win.hits} / {out[:90]}")
    # 第一百一十一刀起：点完直接回一张红圈图，回执是「[动手 …] 刚才：点了「xx」 (x,y) · 前台：…」
    import re as _re
    _m = _re.search(r"\((\d+),(\d+)\)", out)
    check("返回里给了坐标", bool(_m), out[:100])
    check("点完还回了一张图", "[[attach:" in out and "新图" in out, out.splitlines()[0])

    # --- 点得准不准：拿返回的坐标核对标签的屏幕矩形 ---
    from PySide6.QtCore import QPoint
    m = _m
    g = win.lab.geometry()
    # mapToGlobal 要的是**相对这个控件自己**的坐标，(0,0) 才是左上角；
    # 传 g.topLeft() 是相对父窗口的，会多叠一次偏移（这里踩过）
    p = win.lab.mapToGlobal(QPoint(0, 0))
    if m:
        cx, cy = int(m.group(1)), int(m.group(2))
        inside = (p.x() <= cx <= p.x() + g.width() and p.y() <= cy <= p.y() + g.height())
        check("点的位置落在那个标签的矩形里", inside,
              f"({cx},{cy}) vs 标签 ({p.x()},{p.y()},{g.width()}x{g.height()})")
    else:
        check("点的位置落在那个标签的矩形里", False, "返回里没解析到坐标")

    # --- 找不到：要列出现有的字 ---
    out = registry.call("click_text", {"text": "根本没有这个按钮", "window": BENCH})
    check("找不到时明说没找到", "没找到" in out, out[:100])
    check("找不到时列出画面上现有的字", "目标按钮" in out, out[:220])

    # --- 遮挡：盖住再点，必须报挡 ---
    g = win.lab.geometry()
    p = win.lab.mapToGlobal(QPoint(0, 0))
    cover.move(p.x() - 20, p.y() - 20)
    cover.resize(g.width() + 40, g.height() + 40)
    cover.show()
    cover.raise_()
    cover.activateWindow()
    for _ in range(10):
        app.processEvents()
        time.sleep(0.05)

    out = registry.call("click_text", {"text": "目标按钮", "window": BENCH})
    for _ in range(6):
        app.processEvents()
        time.sleep(0.05)
    check("被挡住时点之前就报「挡住」", "挡住" in out or "没找到" in out, out[:160])
    check("被挡住时没有点下去点到别人身上", win.hits == 1, f"hits={win.hits}")

    cover.close()
    for _ in range(4):
        app.processEvents()
        time.sleep(0.05)

    # --- screen_shot 的 region / ocr / 缩放 ---
    out = registry.call("screen_shot", {"region": f"{p.x() - 30},{p.y() - 30},"
                                                  f"{g.width() + 60},{g.height() + 60}",
                                        "ocr": True})
    check("region 截图会放大两倍", "已放大 2 倍" in out, out[:120])
    check("region + ocr 给出「图上的字」", "图上的字" in out, out[:160])

    from core.tools.builtin import desktop as dtools
    check("缩放记在 _origin 里（k=2）", dtools._origin.get("k") == 2, dtools._origin)
    ax, ay = dtools._abs(200, 100)
    check("图坐标除以 2 再叠原点", (ax, ay) == (dtools._origin["x"] + 100,
                                                dtools._origin["y"] + 50), (ax, ay))

    for bad in ("abc", "1,2,3", "999999,999999,50,50"):
        out = registry.call("screen_shot", {"region": bad})
        check(f"region 写错会被拦（{bad}）", "区域" in out, out[:80])

    out = registry.call("screen_shot", {})
    check("不给参数时老行为不变（全屏）", "[全屏截图" in out, out[:80])

    win.close()
    return app


def main() -> int:
    # available() 返回 "" 表示能用，返回非空才是原因——这里是「不能用」才跳过
    why = see.ocr.available()
    if why:
        print(f"\n没 OCR，真机段跳过：{why}")
    test_match()
    test_as_text()
    test_coords()
    if not why:
        test_live()
    total = passed + failed
    print(f"\n看图测试 {passed}/{total}" + ("" if not failed else f"，{failed} 项没过"))
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
