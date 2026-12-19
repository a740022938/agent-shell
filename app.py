"""入口：自动切到项目 venv 的 Python 再启动界面。"""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
VENV_PY = ROOT / "venv" / "Scripts" / "python.exe"


def _in_venv() -> bool:
    # 比父目录而不是比文件名：venv 里 python.exe / pythonw.exe 都可能被用来启动
    try:
        return Path(sys.executable).resolve().parent == VENV_PY.resolve().parent
    except OSError:
        return False


if VENV_PY.exists() and not _in_venv():
    subprocess.Popen([str(VENV_PY), str(Path(__file__).resolve())] + sys.argv[1:])
    sys.exit(0)

sys.path.insert(0, str(ROOT))

if __name__ == "__main__":
    from ui.main_window import main

    main()
