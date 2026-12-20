"""真机走一遍「插头」整条路：

    侧栏入口 → 加一台插头 → 探测拿工具清单 → 保存 → 主窗重连后工具真出现

跑完把 config.json 还原（备份 config\\config.json.bak-mcp），不留痕。
用法：venv\\Scripts\\python.exe scripts\\try_mcp_manage.py [--dark]
"""
import atexit
import json
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import Qt, QTimer  # noqa: E402
from PySide6.QtWidgets import (QApplication, QCheckBox, QLabel,  # noqa: E402
                               QScrollArea)

from core import config, tools  # noqa: E402
from ui import theme  # noqa: E402
from ui.dialogs.settings import SettingsDialog  # noqa: E402
from ui.main_window import MainWindow  # noqa: E402

CFG = ROOT / "config" / "config.json"
BAK = ROOT / "config" / "config.json.bak-mcp"
NAME = "demo2"

_restored = False


def restore():
    global _restored
    if _restored or not BAK.exists():
        return
    shutil.copy2(BAK, CFG)
    BAK.unlink()
    _restored = True
    print("config.json 已还原", flush=True)


atexit.register(restore)

ok = []
bad = []


def chk(label, cond, detail=""):
    (ok if cond else bad).append(label)
    print(("  ok  " if cond else "  NG  ") + label + (f"   [{detail}]" if detail else ""),
          flush=True)


def main() -> int:
    dark = "--dark" in sys.argv
    app = QApplication([])
    app.setStyle("Fusion")
    theme.apply(app)
    if dark:
        theme.force("dark")
        app.setStyleSheet(theme.qss())

    # 1) 先备份，脚本怎么退都会还原
    shutil.copy2(CFG, BAK)
    print("已备份 config.json", flush=True)

    w = MainWindow()
    w.resize(1240, 780)
    w.show()
    if dark:
        w.chat.restyle()
        w.flow.restyle()
        w._update_info()
    app.processEvents()

    before = {n for n in tools.REGISTRY if n.startswith("mcp__")}
    print(f"开窗前已有 MCP 工具 {len(before)} 个", flush=True)

    st = {"stage": "click", "t0": time.time(), "probe_deadline": 0, "reload_deadline": 0}
    dlg_ref = {}

    def fail(msg):
        print("失败：" + msg, flush=True)
        finish()

    def finish():
        try:
            w.mcp and w.mcp.close()
        except Exception:                                  # noqa: BLE001
            pass
        restore()
        print(f"\n结果：{len(ok)} 项通过 / {len(bad)} 项不过", flush=True)
        app.quit()

    def tick():
        """主循环：一点点点推进，全部靠状态机，不做 sleep 阻塞。"""
        now = time.time()
        if now - st["t0"] > 90:
            return fail("总超时 90 秒")

        if st["stage"] == "click":
            # 从侧栏那个按钮走，而不是直接 new 一个对话框——这才是真机路径
            chk("侧栏有插头入口按钮", w.sidebar.mcp_btn.isVisible(),
                w.sidebar.mcp_btn.text())
            st["stage"] = "wait_modal"
            st["t0"] = now
            QTimer.singleShot(80, w.sidebar.mcp_btn.click)   # 会卡在 dialog.exec()
            return

        if st["stage"] == "wait_modal":
            dlg = QApplication.activeModalWidget()
            if not isinstance(dlg, SettingsDialog):
                if now - st["t0"] > 8:
                    return fail("点了侧栏按钮，没弹出设置框")
                return
            dlg_ref["w"] = dlg                 # 外层设置框（保存/关窗归它）
            dlg_ref["d"] = dlg.plug_page       # 插头页本身
            chk("侧栏按钮真的打开了设置框", True)
            chk("而且停在插头页", dlg.tabs.currentIndex() == 2, dlg.tabs.currentIndex())
            chk("插头页列出了现有插头", dlg.plug_page.list.count() >= 2,
                dlg.plug_page.list.count())
            st["stage"] = "add"
            return

        if st["stage"] == "add":
            dlg = dlg_ref["d"]
            n0 = dlg.list.count()
            dlg._add()
            dlg.name.setText(NAME)
            dlg.cmd.setText(sys.executable)
            dlg.args.setPlainText(str(ROOT / "mcp" / "demo_server.py"))
            dlg.desc.setText("真机验证用的样例 server")
            chk("添加后清单多一台", dlg.list.count() == n0 + 1, dlg.list.count())
            st["stage"] = "probe"
            st["probe_deadline"] = now + 25
            dlg._start_probe()
            return

        if st["stage"] == "probe":
            dlg = dlg_ref["d"]
            worker = dlg._probe
            if worker and worker.isRunning():
                if now > st["probe_deadline"]:
                    return fail("探测 25 秒没回来")
                return
            rows = dlg.table.rowCount()
            names = [dlg.table.item(r, 0).text() for r in range(rows)
                     if dlg.table.item(r, 0)]
            chk("探测真拿到了工具", rows >= 3, f"{rows} 行")
            chk("工具名对得上 server 的", "sys_info" in names, ", ".join(names[:5]))
            notes = [dlg.table.item(r, 2) for r in range(rows)]
            chk("探测结果带说明",
                any((it.text() or "").strip() for it in notes if it is not None))
            hint = dlg.probe_hint.text()
            chk("提示说了连上几个工具", "连上了" in hint, hint)
            dlg_ref["w"].grab().save(str(ROOT / f"shot-mcp-live-{theme.scheme()}.png"))
            st["stage"] = "save"
            return

        if st["stage"] == "save":
            dlg = dlg_ref["d"]
            dlg_ref["w"]._ok()                # 点设置的「保存」：先 flush 插头页，再 accept
            # 写盘在 exec() 返回后由主窗做，这里先关窗
            chk("对话框收下了这台", NAME in dlg.servers, ", ".join(dlg.servers))
            chk("工具权限表没塞垃圾",
                (dlg.servers.get(NAME) or {}).get("tool_modes") == {},
                (dlg.servers.get(NAME) or {}).get("tool_modes"))
            chk("标记了改动 → 会重连", dlg.mcp_changed is True)
            st["stage"] = "reconnect"
            st["save_t"] = now
            st["reload_deadline"] = now + 30
            return

        if st["stage"] == "reconnect":
            # exec() 才刚返回，主窗的 config.save / 重连都要等下一轮事件循环
            if not st.get("saw_file") and now - st["save_t"] < 8:
                servers = ((json.loads(CFG.read_text(encoding="utf-8")).get("mcp") or {})
                           .get("servers") or {})
                if NAME not in servers:
                    return
                st["saw_file"] = True
                chk("保存写进了 config.json", NAME in servers, ", ".join(servers))
            got = {n for n in tools.REGISTRY if n.startswith(f"mcp__{NAME}__")}
            if not got and now < st["reload_deadline"]:
                return
            chk("保存后 config.json 有这台", st.get("saw_file") is True)
            chk("重连后工具真注册进来了", bool(got), f"{len(got)} 个")
            # 工具页在设置里（主窗没有 tools_list 了），重开一个不显示也查得到
            dlg2 = SettingsDialog(w.cfg, w)
            dlg2.tabs.setCurrentIndex(1)
            # 不用勾选框判断了：工具卡是自绘开关，QCheckBox 一个都找不到。
            # 组标题才是稳定信号——它说明这一组真的被面板收进去了。
            heads = [lb.text() for lb in dlg2.tools_page.findChildren(QLabel)]
            chk("面板里有这组的标题", any(NAME in h for h in heads),
                " / ".join([h for h in heads if "MCP" in h]) or f"{len(heads)} 个标题")
            dlg2.tabs.setCurrentIndex(1)
            dlg2.resize(880, 760)
            dlg2.setAttribute(Qt.WA_DontShowOnScreen, True)
            dlg2.show()
            for _ in range(4):
                app.processEvents()
            dlg2.repaint()
            app.processEvents()
            dlg2.grab().save(str(ROOT / f"shot-tools-mcp-{theme.scheme()}.png"))
            dlg2.close()
            st["stage"] = "restore"
            return

        if st["stage"] == "restore":
            # 还原配置 + 把这一台从内存里摘掉，模拟「删掉不留影子」
            restore()
            cfg = json.loads(CFG.read_text(encoding="utf-8"))
            chk("配置还原成没这台", NAME not in ((cfg.get("mcp") or {}).get("servers") or {}))
            w.grab().save(str(ROOT / f"shot-main-mcp-{theme.scheme()}.png"))
            st["stage"] = "done"
            return

        if st["stage"] == "done":
            return finish()

    timer = QTimer()
    timer.timeout.connect(tick)
    timer.start(200)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
