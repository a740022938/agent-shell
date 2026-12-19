"""界面语言：把 Qt 自带的标准文案换成中文。

管的是框架自己弹出的东西——输入框右键菜单（Undo/Cut/Copy/Paste）、
文件选择框、标准按钮。自己写的文案本来就已经是中文。
"""
from PySide6.QtCore import QLibraryInfo, QTranslator

_keepers = []


def install(app) -> bool:
    """加载 Qt 自带中文翻译。返回是否成功。"""
    path = QLibraryInfo.path(QLibraryInfo.TranslationsPath)
    for name in ("qtbase_zh_CN", "qt_zh_CN"):
        tr = QTranslator(app)
        if tr.load(name, path):
            app.installTranslator(tr)
            _keepers.append(tr)  # 保住引用，否则会被回收
            return True
    return False
