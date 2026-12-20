"""输入区测试：Enter 发送、Shift+Enter 换行、控制条开关真的落进了配置。

offscreen 跑，不弹窗、不连网（发送动作被替换成计数）。
"""
import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from core import config, tools  # noqa: E402
from core.tools import registry as treg  # noqa: E402

# 别动用户真正的 config.json
_tmp = Path(tempfile.mkdtemp(prefix="agent-cfg-"))
config.CONFIG_FILE = _tmp / "config.json"
config.DATA_DIR = _tmp / "data"

from ui.main_window import MainWindow  # noqa: E402


def main():
    app = QApplication([])
    app.setStyle("Fusion")
    w = MainWindow()
    w.show()

    checks = []
    sent = []
    w._send = lambda: sent.append(w.input.toPlainText())

    # ① Enter 发送
    w.input.setPlainText("第一条")
    QTest.keyClick(w.input, Qt.Key_Return)
    checks.append(("Enter 触发发送", sent == ["第一条"]))

    # ② Shift+Enter 换行，不发送
    w.input.setPlainText("第一行")
    QTest.keyClick(w.input, Qt.Key_Return, Qt.ShiftModifier)
    checks.append(("Shift+Enter 不发送", len(sent) == 1))
    checks.append(("Shift+Enter 真的换行", w.input.toPlainText().count("\n") == 1))

    # ③ 小键盘 Enter 也算
    sent.clear()
    w.input.setPlainText("第二条")
    QTest.keyClick(w.input, Qt.Key_Enter)
    checks.append(("小键盘 Enter 也发送", sent == ["第二条"]))

    # ④ 空文本不该被当成一次任务（_send 里判空，这里测真实 _send 的拦截）
    real_send = MainWindow._send.__get__(w, MainWindow)
    w._send = real_send
    w.input.setPlainText("   ")
    real_send()
    checks.append(("空白不发", w.worker is None))

    # ⑤ 思考三态落盘（开 / 关 / 自动）
    box = w.think_box
    box.setCurrentIndex(box.findData("on"))
    checks.append(("思考·开写进配置", config.load().get("ui", {}).get("thinking") is True))
    box.setCurrentIndex(box.findData("auto"))
    checks.append(("思考·自动落成字符串，不是 True",
                   config.load().get("ui", {}).get("thinking") == "auto"))
    box.setCurrentIndex(box.findData("off"))
    checks.append(("思考·关也落盘", config.load().get("ui", {}).get("thinking") is False))

    # ⑥ 权限切换即时生效
    idx = w.access_box.findData("read")
    w.access_box.setCurrentIndex(idx)
    checks.append(("权限写进配置", config.load().get("access") == "read"))
    checks.append(("权限对内核生效", treg.ACCESS == "read"))
    checks.append(("只读后写工具消失", "write_file" not in {
        s["function"]["name"] for s in tools.schemas()}))
    checks.append(("状态栏跟着变", "只读权限" in w.status.text()))

    w.access_box.setCurrentIndex(w.access_box.findData("standard"))
    checks.append(("切回标准恢复写工具", "write_file" in {
        s["function"]["name"] for s in tools.schemas()}))

    # ⑦ 输入框自增高仍在
    w.input.setPlainText("\n".join(str(i) for i in range(12)))
    w._fit_input()
    checks.append(("多行时输入框长高", w.input.height() >= 150))

    # ⑧ 配置写不进去得吭声，而且不许被后面那句「已切好」顶掉
    #    以前 9 处 config.save 全是裸调用：磁盘满 / 只读时抛 OSError，界面上一个字不说，
    #    重启才发设置全回去了。现在统一走 _save_cfg()，失败挂常驻提示。
    real_save = config.save

    def _boom(_cfg):
        raise OSError(28, "磁盘已满")

    config.save = _boom
    try:
        ok_flag = w._save_cfg()
        checks.append(("写盘失败返回 False", ok_flag is False))
        checks.append(("界面上说了「没写进去」", "没写进去" in w.composer_hint.text()))
        w._note("外观切到深色")                      # 随后一句好消息
        checks.append(("常驻提示不被好消息顶掉", "没写进去" in w.composer_hint.text()))
        checks.append(("常驻标记在", getattr(w, "_note_sticky", False) is True))
        checks.append(("宽度那次是静默的", w._save_cfg(quiet=True) is False
                       and "没写进去" in w.composer_hint.text()))
    finally:
        config.save = real_save

    checks.append(("改回去以后能正常存", w._save_cfg() is True))
    w._note("")
    checks.append(("清掉提示后常驻标记也清", getattr(w, "_note_sticky", False) is False))
    checks.append(("清掉后提示位真的空了", w.composer_hint.text() == ""))

    w.close()
    bad = [n for n, ok in checks if not ok]
    print(f"输入区测试 {len(checks) - len(bad)}/{len(checks)}: "
          + ("通过" if not bad else f"失败 → {bad}"))
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())
