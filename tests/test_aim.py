"""「点之前先核对」的回归测试：带 label 的点击，必须先确认目标字在，再动手。

要钉死的是这一种最坏的错：**点在空白处，却报成功**。
鼠标事件确实发出去了，系统也确实回了「接受」，但什么都没点到。
如果流程不知道自己空点了，它就会一直"成功"下去。

四条要验的：
  1. 字在原位 → 点中
  2. 字被挪走、记录坐标已经过期 → 按字校准，仍然点中
  3. 窗口里根本没有这个字 → 判失败，绝不硬点
  4. 没有 label（点的是图标/空白） → 行为不变，照旧按坐标硬点
  5. label 正确但显式写了 loose → 找不到也硬点（自己要求放宽）

跑法：venv\\Scripts\\python.exe tests\\test_aim.py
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

BENCH = "瞄准测试台"
BW, BH = 640, 430


class Bench:
    """白底黑大字的小窗：文字块自己记账，窗口空白处也记账，两者分开数。"""

    def __init__(self, app):
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QLabel, QWidget

        outer = self

        class Btn(QLabel):
            def mousePressEvent(self, e):
                outer.win.hits += 1
                e.accept()                 # 吃掉，不往父窗口冒泡（点中字不该算点空白）

        class Win(QWidget):
            def __init__(self):
                super().__init__()
                self.hits = 0            # 点在字上的次数
                self.blanks = 0          # 点在空白处的次数
                self.setWindowTitle(BENCH)
                self.resize(BW, BH)
                self.setStyleSheet("background:#ffffff;")
                self.btn = Btn("目标按钮", self)
                self.btn.setStyleSheet(
                    "background:#ffffff; color:#000000; font-size:30pt; font-weight:bold;")
                self.btn.setAlignment(Qt.AlignCenter)
                self.btn.setGeometry(170, 290, 300, 100)     # 中心 ≈ (320, 340)

            def mousePressEvent(self, e):
                self.blanks += 1
                super().mousePressEvent(e)

        self.level = Qt
        self.win = Win()
        self.win.show()
        app.processEvents()

    def move_btn(self, app, x, y):
        self.win.btn.setGeometry(x, y, 300, 100)
        app.processEvents()
        time.sleep(0.25)
        app.processEvents()

    def drive(self, app, n=8):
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

    app = QApplication.instance() or QApplication([])
    bench = Bench(app)
    bench.drive(app, 12)

    d = desktop.find_window(BENCH)
    if not d:
        print("  FAIL 测试台窗口没起来")
        return 1
    x, y, w, h = desktop._rect(d["hwnd"])
    border = h - BH                      # 标题栏高度
    dx, dy = 320, border + 340           # 指向文字块原来所在的位置

    made = []

    def mk(name, steps):
        flows.save(name, steps, "测试用，跑完就删")
        made.append(name)
        return name

    try:
        # ---- 1. 字在原位：应该点中
        print("== 1. 字在原位 ==")
        n = mk("_瞄准原位", [{"do": "click", "window": BENCH, "dx": dx, "dy": dy,
                            "label": "目标按钮"}])
        h0 = bench.win.hits
        out = flows.run(n)
        bench.drive(app)
        check("报告是成功", "✗" not in out, out)
        check("真点在字上了", bench.win.hits == h0 + 1,
              f"hits={bench.win.hits}, 期望 {h0 + 1}")

        # ---- 2. 字被挪走，记录坐标过期：应该按字校准后点中
        print("== 2. 字跑了，坐标过期 ==")
        bench.move_btn(app, 20, 20)      # 文字块挪到左上角
        n = mk("_瞄准校准", [{"do": "click", "window": BENCH, "dx": dx, "dy": dy,
                            "label": "目标按钮"}])
        h0, b0 = bench.win.hits, bench.win.blanks
        out = flows.run(n)
        bench.drive(app)
        check("报告是成功", "✗" not in out, out)
        check("是校准过的，不是原坐标", "校准" in out, out)
        check("真点在字上了（旧坐标处是空白）", bench.win.hits == h0 + 1,
              f"hits={bench.win.hits}, 期望 {h0 + 1}")
        check("没点在空白处", bench.win.blanks == b0,
              f"blanks={bench.win.blanks}, 期望 {b0}")

        # ---- 3. 窗口里根本没这个字：必须判失败，不许硬点
        print("== 3. 字压根不在 ==")
        n = mk("_瞄准没字", [{"do": "click", "window": BENCH, "dx": dx, "dy": dy,
                            "label": "压根没有这四个字"}])
        h0, b0 = bench.win.hits, bench.win.blanks
        out = flows.run(n)
        bench.drive(app)
        check("报告是失败", "✗" in out, out)
        check("说清了是找不到字", "找不到" in out, out)
        check("一个字都没点到", bench.win.hits == h0, f"hits={bench.win.hits}")
        check("也没有硬点在空白处", bench.win.blanks == b0, f"blanks={bench.win.blanks}")

        # ---- 4. 没有 label：行为不变，照旧按坐标硬点
        print("== 4. 没有 label，按坐标硬点 ==")
        n = mk("_瞄准无label", [{"do": "click", "window": BENCH, "dx": dx, "dy": dy}])
        b0 = bench.win.blanks
        out = flows.run(n)
        bench.drive(app)
        check("报告是成功", "✗" not in out, out)
        check("确实点在空白处（旧行为保留）", bench.win.blanks == b0 + 1,
              f"blanks={bench.win.blanks}, 期望 {b0 + 1}")

        # ---- 5. loose：自己要求放宽，找不到也硬点
        print("== 5. loose 放宽 ==")
        n = mk("_瞄准放宽", [{"do": "click", "window": BENCH, "dx": dx, "dy": dy,
                            "label": "压根没有这四个字", "loose": True}])
        b0 = bench.win.blanks
        out = flows.run(n)
        bench.drive(app)
        check("报告是成功", "✗" not in out, out)
        check("按坐标硬点了", bench.win.blanks == b0 + 1, f"blanks={bench.win.blanks}")

        # ---- 6. 坐标越界，但字还在 → 按字救回来，而不是硬点
        print("== 6. 越界也能按字救回 ==")
        n = mk("_瞄准越界", [{"do": "click", "window": BENCH, "dx": w + 500, "dy": dy,
                            "label": "目标按钮"}])
        h0 = bench.win.hits
        out = flows.run(n)
        bench.drive(app)
        check("说的是窗口外面", "外面" in out, out)
        check("走了自愈（↻）", "↻" in out, out)
        check("救回来真点在字上", bench.win.hits == h0 + 1, f"hits={bench.win.hits}")

    finally:
        for name in made:
            try:
                flows.delete(name)
            except Exception:                          # noqa: BLE001
                pass
        try:
            bench.win.close()
        except Exception:                              # noqa: BLE001
            pass

    print(f"\n{passed} 通过 / {failed} 失败")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
