"""截设置对话框（含新建服务商），检查下拉框/数字框在深色下的样式。"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6.QtWidgets import QApplication  # noqa: E402

from core import config  # noqa: E402
from ui import theme  # noqa: E402
from ui.dialogs.new_provider import NewProviderDialog  # noqa: E402
from ui.dialogs.settings import SettingsDialog  # noqa: E402


def main():
    force = [a for a in sys.argv[1:] if a in ("--light", "--dark")]
    app = QApplication(sys.argv)
    theme.apply(app)
    if force:
        theme.force(force[0][2:])
        app.setStyleSheet(theme.qss())

    dlg = SettingsDialog(config.load())
    dlg.show()
    app.processEvents()
    out = ROOT / ("shot-settings-" + theme.scheme() + ".png")
    dlg.grab().save(str(out))
    print("saved", out, dlg.width(), "x", dlg.height())

    nd = NewProviderDialog(set(dlg.cfg.get("providers") or {}), dlg)
    nd.show()
    app.processEvents()
    out2 = ROOT / ("shot-settings-new-" + theme.scheme() + ".png")
    nd.grab().save(str(out2))
    print("saved", out2, nd.width(), "x", nd.height())
    return 0


if __name__ == "__main__":
    sys.exit(main())
