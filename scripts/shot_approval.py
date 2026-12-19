"""截危险操作确认框的样子。"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6.QtWidgets import QApplication  # noqa: E402

from ui import i18n, theme  # noqa: E402
from ui.dialogs.approval import build  # noqa: E402

DEMO = {"command": "pip uninstall -y requests\nRemove-Item D:\\agent-work\\* -Recurse"}


def main():
    forced = [a for a in sys.argv[1:] if a in ("--light", "--dark")]
    app = QApplication([])
    theme.apply(app)
    i18n.install(app)
    if forced:
        theme.force(forced[0][2:])
        app.setStyleSheet(theme.qss())

    box = build(None, "run_shell", DEMO)
    box.show()
    app.processEvents()
    app.processEvents()

    out = ROOT / f"shot-approval-{theme.scheme()}.png"
    box.grab().save(str(out))
    print("saved", out, box.width(), "x", box.height())
    return 0


if __name__ == "__main__":
    sys.exit(main())
