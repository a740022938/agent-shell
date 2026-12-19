"""截 MCP 管理对话框，检查深色下的表格 / 列表 / 权限格。
加 --probe 就真启动一次 server、把探测到的工具清单也截进来。"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6.QtWidgets import QApplication  # noqa: E402

from core import config, mcpcfg  # noqa: E402
from ui import theme  # noqa: E402
from ui.dialogs.mcp_manage import McpDialog  # noqa: E402


def main():
    force = [a for a in sys.argv[1:] if a in ("--light", "--dark")]
    probe = "--probe" in sys.argv[1:]
    app = QApplication(sys.argv)
    theme.apply(app)
    if force:
        theme.force(force[0][2:])
        app.setStyleSheet(theme.qss())

    cfg = config.load()
    dlg = McpDialog(cfg)
    dlg.show()
    app.processEvents()
    # 选 browser 这台：它工具多、还有单独提权的，最能看出表格样式
    for r in range(dlg.list.count()):
        if dlg.list.item(r).data(0x0100) == "browser":
            dlg.list.setCurrentRow(r)
            break
    app.processEvents()

    if probe and dlg._cur:
        tools, err = mcpcfg.discover(dlg._cur, dlg.servers[dlg._cur],
                                     ROOT / "data" / "logs")
        dlg._on_probe(dlg._cur, tools, err)
        app.processEvents()

    tail = "-probe" if probe else ""
    out = ROOT / ("shot-mcp-" + theme.scheme() + tail + ".png")
    dlg.grab().save(str(out))
    print("saved", out, dlg.width(), "x", dlg.height())
    return 0


if __name__ == "__main__":
    sys.exit(main())
