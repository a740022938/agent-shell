"""危险操作确认框：单独成文件，界面和截图脚本共用同一套构造。

不用 QMessageBox 而自建 QDialog，是为了把命令原文用等宽字体完整摆在正文里，
宽度和留白可控。默认焦点落在「拒绝」，手滑按回车的后果是不放行。
"""
import json

from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QDialog, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QVBoxLayout,
)


class ApprovalDialog(QDialog):
    def __init__(self, parent, name: str, args: dict):
        super().__init__(parent)
        self.allowed = False
        self.setWindowTitle("需要你确认")
        self.setModal(True)
        self.setMinimumWidth(560)

        args = args or {}
        cmd = args.get("command") or args.get("cmd") or ""
        # 目录授权弹窗：正文只摆目录路径，按钮文案跟着动作走
        grant_path = args.get("path") if args.get("action") in ("grant", "revoke") else ""
        is_grant = bool(grant_path)

        v = QVBoxLayout(self)
        v.setContentsMargins(18, 16, 18, 14)
        v.setSpacing(10)

        if is_grant:
            if args.get("action") == "grant":
                head = QLabel("是否本次会话临时放行这个目录？（重启后失效，不写进设置）")
            else:
                head = QLabel("是否移除本次会话对这个目录的临时放行？")
        else:
            head = QLabel("要在本机执行命令：" if cmd else f"要执行危险工具：{name}")
        head.setStyleSheet("font-size:14px; font-weight:600;")
        v.addWidget(head)

        body = grant_path or cmd or json.dumps(args, ensure_ascii=False, indent=2)
        self.text = QPlainTextEdit(body)
        self.text.setReadOnly(True)
        self.text.setFont(QFont("Consolas", 10))
        self.text.setFixedHeight(min(170, 22 * (body.count("\n") + 2) + 16))
        v.addWidget(self.text)

        tip = QLabel("默认选「拒绝」，直接回车不会放行。选拒绝后它会收到理由并另想办法。")
        tip.setObjectName("muted")
        tip.setWordWrap(True)
        v.addWidget(tip)

        row = QHBoxLayout()
        row.addStretch(1)
        deny = QPushButton("拒绝")
        deny.setObjectName("ghost")
        deny.clicked.connect(self.reject)
        allow = QPushButton("允许执行" if not is_grant else
                            ("放行" if args.get("action") == "grant" else "移除"))
        allow.clicked.connect(self._allow)
        row.addWidget(deny)
        row.addWidget(allow)
        v.addLayout(row)

        deny.setDefault(True)       # 回车 = 拒绝
        deny.setFocus()

    def _allow(self) -> None:
        self.allowed = True
        self.accept()


def build(parent, name: str, args: dict) -> ApprovalDialog:
    return ApprovalDialog(parent, name, args)
