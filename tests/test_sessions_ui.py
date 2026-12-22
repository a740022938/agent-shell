"""界面层会话切换测试：列表项、切换后对话内容、删除当前会话。

不真启动窗口，只构造 MainWindow 点方法。
"""
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

from core import config, store  # noqa: E402
from core.session import Session  # noqa: E402

checks = []


def check(name, ok, detail=""):
    checks.append(ok)
    print(("  OK  " if ok else "  FAIL") + f" {name}" + (f" — {detail}" if detail else ""))


def main():
    tmp = ROOT / "data" / "test-sessions-ui"
    shutil.rmtree(tmp, ignore_errors=True)
    config.DATA_DIR = tmp

    a = Session()
    a.add_user("会话甲的问题")
    a.add_assistant("甲的回答")
    store.save(a)
    b = Session()
    b.add_user("会话乙的问题")
    b.add_assistant("乙的回答")
    store.save(b)

    app = QApplication.instance() or QApplication([])
    from ui.main_window import MainWindow

    w = MainWindow()

    check("侧栏列出两个会话", w.sidebar.list.count() == 2,
          [w.sidebar.list.item(i).text() for i in range(2)])
    check("启动载入最近那个", w.agent.session.id == b.id, w.agent.session.title)
    check("对话已铺回界面", "会话乙的问题" in w.chat._md)

    # 伪造一张没发出去的附件、半截草稿、一句常驻提示，看换场会不会带走
    w._atts = ["att-fake"]
    w._render_atts()
    w.input.setPlainText("半截草稿")
    w._note("上一场的常驻提醒", hold=0)

    w._switch_session(a.id)
    check("切换后换成甲的内容",
          "会话甲的问题" in w.chat._md and "会话乙的问题" not in w.chat._md)
    check("切换后侧栏选中跟得上", w.sidebar.current_id() == a.id)
    check("待发附件不跨会话带走", not w._atts and w._att_row.count() == 0,
          f"{w._atts} / 格数 {w._att_row.count()}")
    check("输入草稿不跨会话保留", w.input.toPlainText() == "",
          repr(w.input.toPlainText()))
    check("常驻提示换场后清掉", "常驻提醒" not in w.composer_hint.text(),
          repr(w.composer_hint.text()))

    # 上一轮报错收尾没发结束事件，错误标记会留着；新一轮开工得忘掉它
    w._last_error = "上一轮报错"
    w.ctl.send = lambda *a, **k: None
    w._spawn_worker = lambda: None
    w._send_text("新一轮问话", [])
    check("新一轮开工清掉上一轮错误标记", w._last_error == "", repr(w._last_error))

    # 删掉当前会话（确认框直接按"是"）
    QMessageBox.question = staticmethod(lambda *args, **kwargs: QMessageBox.Yes)
    w._delete_session(a.id)
    check("删除后只剩乙 + 一个新的空会话",
          w.sidebar.list.count() == 2
          and w.sidebar.list.item(0).text() == "新会话",
          [w.sidebar.list.item(i).text() for i in range(w.sidebar.list.count())])
    check("删完自动开新会话", w.agent.session.is_empty and w.agent.session.id != a.id)
    check("文件已删", not store.path_of(a.id).exists())
    check("界面已清空", "会话甲的问题" not in w.chat._md)

    ok = all(checks)
    print(f"\n界面会话测试 {sum(checks)}/{len(checks)}:", "通过" if ok else "失败")
    w.close()
    shutil.rmtree(tmp, ignore_errors=True)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
