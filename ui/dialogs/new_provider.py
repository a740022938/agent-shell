"""新建服务商：选一个预设当模板，填个名字就完事。

预设只是"起点"，建完还能在设置里逐项改——地址、模型、Key 都是普通字段。
"""
import copy

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QFormLayout, QLabel, QLineEdit,
)

from core import config


class NewProviderDialog(QDialog):
    def __init__(self, existing: set, parent=None):
        super().__init__(parent)
        self.setWindowTitle("新建服务商")
        self.setMinimumWidth(420)
        self.existing = set(existing or ())

        form = QFormLayout(self)

        self.preset = QComboBox()
        for key in ("deepseek", "openai", "ollama", "local", "custom"):
            p = config.PRESETS[key]
            self.preset.addItem(f"{p['label']}（{p['base_url'] or '自己填地址'}）", key)
        self.preset.currentIndexChanged.connect(self._sync_name)
        form.addRow("模板", self.preset)

        self.name = QLineEdit()
        self.name.setPlaceholderText("英文小写，用作配置里的键名，如 kimi")
        form.addRow("名字", self.name)

        tip = QLabel(
            "模板只帮你把地址和常用模型填好，建完可以在设置里逐项改。\n"
            "名字不能和已有的重复。"
        )
        tip.setObjectName("muted")
        tip.setWordWrap(True)
        form.addRow("", tip)

        btns = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        btns.accepted.connect(self._ok)
        btns.rejected.connect(self.reject)
        btns.button(QDialogButtonBox.Ok).setText("创建")
        btns.button(QDialogButtonBox.Cancel).setText("取消")
        form.addRow(btns)

        self._sync_name()

    def _sync_name(self) -> None:
        """名字跟模板走；这个名字已被占了就留空让人自己起，别自动加个 2 误导。"""
        key = self.preset.currentData()
        if key in self.existing:
            self.name.clear()
            self.name.setToolTip(f"「{key}」已经有了，换个名字")
        else:
            self.name.setText(key)
            self.name.setToolTip("")

    def _ok(self) -> None:
        name = self.name.text().strip()
        if not name:
            self.name.setFocus()
            return
        if name in self.existing:
            self.name.selectAll()
            self.name.setFocus()
            self.name.setToolTip("这个名字已经有了，换一个")
            return
        self.accept()

    def provider_name(self) -> str:
        return self.name.text().strip()

    def provider_data(self) -> dict:
        key = self.preset.currentData()
        data = copy.deepcopy(config.PRESETS[key])
        if key == "custom":
            data["label"] = self.provider_name()
        return data
