"""流程自愈的回归测试：位置偏了，能不能按「当初点的是什么字」找回来。

真机跑（要真窗口、真截图、真 OCR），但只碰它自己造的那个「自愈测试台」窗口，
不碰你的记事本和别的程序。

三条要验的：
  1. 坐标落到窗口外面 → 明确说「窗口变小了」，而不是点在别的窗口上当成功
  2. 那一步带着 label → 按字重新找到按钮，补点一次，流程继续
  3. 救不回来 → 报告里带一张现场图，别让人只知道「失败了」

跑法：venv\\Scripts\\python.exe tests\\test_heal.py
"""
from __future__ import annotations

import sys
import time
from pathlib import Path
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core import desktop, flows                        # noqa: E402
from core import attach                                 # noqa: E402

# 截图 / 存图的测试要改道：不改的话每跑一次就往 data\attachments 落几张哈希命名的孤儿。
attach.DIR = tempfile.mkdtemp(prefix="attach-test-")   # 别往用户附件库里存图

BENCH = "自愈测试台"


class Bench:
    """一个白底黑大字的小窗，OCR 一定读得出来；点中了就加一。"""

    def __init__(self, app):
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QLabel, QWidget

        class Win(QWidget):
            def __init__(self):
                super().__init__()
                self.hits = 0
                self.setWindowTitle(BENCH)
                self.resize(640, 430)
                self.setStyleSheet("background:#ffffff;")
                self.lab = QLabel("目标按钮", self)
                self.lab.setStyleSheet(
                    "background:#ffffff; color:#000000; font-size:30pt; font-weight:bold;")
                self.lab.setAlignment(Qt.AlignCenter)
                self.lab.setGeometry(170, 290, 300, 100)     # 中心 ≈ (320, 340)

            def mousePressEvent(self, e):
                self.hits += 1

        self.level = Qt
        self.win = Win()
        self.win.show()
        app.processEvents()

    def hits(self) -> int:
        return self.win.hits

    def drive(self, app, n=6):
        """把排队的鼠标消息消化掉，不然点了也不算。"""
        for _ in range(n):
            app.processEvents()
            time.sleep(0.05)


def main() -> int:
    from PySide6.QtWidgets import QApplication

    passed = failed = 0

    def check(name, cond, detail=""):
        nonlocal passed, failed
        if cond:
            passed += 1
            print(f"  ok   {name}")
        else:
            failed += 1
            print(f"  FAIL {name}  {detail}")

    def raises(fn, exc) -> bool:
        try:
            fn()
        except exc:
            return True
        except Exception:                              # noqa: BLE001
            return False
        return False

    app = QApplication.instance() or QApplication([])

    # 先把流程目录挪到临时夹再动笔：下面「能存」那条会真的落一个 x.json，
    # 落进 data\flows 就成了用户目录里的垃圾（跑完 git status 脏着，得手动删）。
    tmp = Path(tempfile.mkdtemp(prefix="heal-test-"))
    saved_dir = flows.DIR
    flows.DIR = tmp
    flows.clear_notes()
    bench = None

    print("== 1. 校验层（不用窗口） ==")
    check("click_text 进了动作白名单", "click_text" in flows.ACTIONS)
    check("click_text 缺 text 被拦",
          raises(lambda: flows.save("x", [{"do": "click_text", "window": "记事本"}]),
                 ValueError))
    check("click_text 有 window+text 能存",
          not raises(lambda: flows.save("x", [{"do": "click_text", "window": "记事本",
                                              "text": "保存"}]), ValueError))

    try:
        print("== 2. 越界：窗口变小了得说出来，别乱点 ==")
        bench = Bench(app)
        d = desktop.find_window(BENCH)
        check("测试窗在", bool(d), d)
        if d:
            desktop.focus(d["hwnd"])
            time.sleep(0.3)

        flows.save("越界无救", [
            {"do": "expect_window", "window": BENCH},
            {"do": "click", "window": BENCH, "dx": 9999, "dy": 9999},
        ])
        rep = flows.run("越界无救")
        check("越界被判失败", "2. ✗" in rep, rep)
        check("理由说清了是「外面」", "外面" in rep, rep)
        check("救不回来时带现场图", "[[attach:att://" in rep, rep[-160:])

        print("== 3. 带 label：按字找回来，补点一次 ==")
        flows.save("越界能救", [
            {"do": "expect_window", "window": BENCH},
            {"do": "click", "window": BENCH, "dx": 9999, "dy": 9999, "label": "目标按钮"},
            {"do": "note", "text": "后面的步骤照跑"},
        ])
        before = bench.hits()
        rep = flows.run("越界能救")
        bench.drive(app)
        check("自愈标出来了", "↻" in rep, rep)
        check("说的是按字找回", "按「目标按钮」重新找到" in rep, rep)
        check("后面步骤接着跑完", "跑完了" in rep, rep[-120:])
        check("按钮真被点到了", bench.hits() > before, f"{before} → {bench.hits()}")

        # 自愈找回来的位置得写回文件：下次直接点对，不用再认字
        back = flows.load("越界能救")
        step2 = (back or {}).get("steps", [{}, {}])[1]
        check("新位置写回了流程文件",
              (step2.get("dx"), step2.get("dy")) != (9999, 9999), step2)
        check("新 dx 落在窗口内", 0 <= int(step2.get("dx") or -1) <= 700, step2)
        check("报告说了位置已记下", "记回流程文件" in rep, rep[-160:])
        check("label 没被写丢", step2.get("label") == "目标按钮", step2)

        print("== 4. click_text：直接按字点，不用坐标 ==")
        flows.save("按字点", [
            {"do": "click_text", "window": BENCH, "text": "目标按钮"},
        ])
        before = bench.hits()
        rep = flows.run("按字点")
        bench.drive(app)
        check("按字点报告命中", "目标按钮" in rep and "跑完了" in rep, rep)
        check("按字点真点到了", bench.hits() > before, f"{before} → {bench.hits()}")

        print("== 5. 存流程时自动补 label ==")
        # dy 要落在按钮真正的框里：窗口 rect 含标题栏，客户区 y=290 在图里约 353
        steps = [{"do": "click", "window": BENCH, "dx": 320, "dy": 372}]
        n = flows.enrich_labels(steps)
        label = steps[0].get("label") or ""
        check("补上了一处", n == 1, n)
        check("补的就是那个按钮的字", "目标" in label, label)
        check("汉字间的空格被收掉了", " " not in label, label)

        print("== 6. 窗口根本不在：不该瞎猜 ==")
        flows.save("窗口不在", [
            {"do": "click", "window": "这个窗口不存在xyzzy", "dx": 10, "dy": 10,
             "label": "目标按钮"},
        ])
        rep = flows.run("窗口不在")
        check("报找不到窗口", "1. ✗" in rep and "找不到窗口" in rep, rep)
        check("没有硬说救回来了", "↻" not in rep, rep)

    finally:
        flows.DIR = saved_dir
        flows.clear_notes()
        if bench is not None:
            try:
                bench.win.close()
            except Exception:                          # noqa: BLE001
                pass
        for f in tmp.glob("*"):
            try:
                f.unlink()
            except OSError:
                pass
        try:
            tmp.rmdir()
        except OSError:
            pass

    print(f"\n{passed} 通过 / {failed} 失败")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
