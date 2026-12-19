"""工具清单：按分组折叠列出所有已注册工具，勾选即启用/停用（写回 config）。

停用的工具会同时从 schema 里消失，模型看不到它，也就不可能调用。

面板是要常看的东西，几十行全摊开就只能滚着找——所以按组折叠：
- 有项被关掉或被权限挡住的组**默认摊开**（不然你根本不知道哪儿不对）
- 全开的组**默认收着**，一眼看到「有哪些能力」，不是「有哪些行」
- 你手动点开/收起的组，下次刷新还保持你上次的样子
- 组标题自带账目：「fs  4 个 · 全开」/「MCP · browser  16 个 · 5 个关着/被挡」
"""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QHBoxLayout, QLabel, QSizePolicy,
                               QToolButton, QVBoxLayout, QWidget)

from core import toolnames, tools

MODE_LABEL = {"read": "只读", "write": "写文件", "exec": "执行命令"}


class _ToolRow(QWidget):
    """一行工具：勾选框（英文名）+ 灰色中文。点这一行任意位置都算勾/取消。

    中文标签设成鼠标穿透，事件落到这一行再由这里转给勾选框——
    不然想关一个工具还得精准戳那个 13×13 的小方块。
    """

    def __init__(self, cb: QCheckBox, zh_text: str, parent=None):
        super().__init__(parent)
        self.cb = cb
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(7)
        lay.addWidget(cb)
        if zh_text:
            lbl = QLabel(zh_text)
            lbl.setObjectName("toolZh")
            lbl.setAttribute(Qt.WA_TransparentForMouseEvents)
            lay.addWidget(lbl)
        lay.addStretch(1)

    def mousePressEvent(self, ev):
        if self.cb.isEnabled():
            self.cb.toggle()
        super().mousePressEvent(ev)


class ToolsListPanel(QWidget):
    def __init__(self, on_toggle=None, parent=None):
        super().__init__(parent)
        self._on_toggle = on_toggle
        self._open = {}          # 组名 → 用户手动选过的展开状态
        self._heads = {}         # 组名 → (标题按钮, [工具名…])，勾选后就地改字
        self._summary = None
        self._v = QVBoxLayout(self)
        self._v.setContentsMargins(2, 2, 2, 2)
        self._v.setSpacing(4)
        self._v.addStretch(1)
        self.reload()

    def _clear(self) -> None:
        while self._v.count() > 1:
            item = self._v.takeAt(0)
            w = item.widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()
        self._heads = {}
        self._summary = None

    def reload(self) -> None:
        self._clear()
        groups = tools.groups()
        # 内置工具在前，MCP 外挂的垫底（好找，也不会挤掉常看的那几组）
        order = sorted(groups, key=lambda g: (g.startswith("mcp:"), g))

        total = len(tools.REGISTRY)
        off = len([n for n in tools.REGISTRY if n in tools.DISABLED])
        summary = QLabel(f"{total} 个工具 · " +
                         (f"{off} 个关掉" if off else "全开"))
        summary.setObjectName("toolsSummary")
        self._summary = summary
        self._v.insertWidget(self._v.count() - 1, summary)

        for gname in order:
            self._v.insertWidget(self._v.count() - 1,
                                 self._group(gname, sorted(groups[gname])))

    def _group(self, gname: str, names: list) -> QWidget:
        rows = []
        for name in names:
            t = tools.REGISTRY[name]
            why = None if name in tools.DISABLED else t.blocked_reason()
            rows.append((name, t, name not in tools.DISABLED and not why, why))
        n_off = len([r for r in rows if not r[2]])
        state = "全开" if not n_off else f"{n_off} 个关着/被挡"

        wrap = QWidget()
        wv = QVBoxLayout(wrap)
        wv.setContentsMargins(0, 0, 0, 0)
        wv.setSpacing(2)

        head = QToolButton()
        head.setObjectName("groupHead")
        head.setCheckable(True)
        head.setAutoRaise(True)
        head.setCursor(Qt.PointingHandCursor)
        head.setText(f"{self._title(gname)}   {len(rows)} 个 · {state}")
        head.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        head.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

        body = QWidget()
        bv = QVBoxLayout(body)
        bv.setContentsMargins(12, 1, 0, 3)
        bv.setSpacing(2)
        for name, t, on, why in rows:
            # MCP 工具的真名是 mcp__browser__click，组标题已经写了是哪个 server，
            # 行内省掉这段前缀（工具提示里仍给全名，配置和日志里对得上）
            shown = name
            if name.startswith("mcp__"):
                parts = name.split("__", 2)
                if len(parts) == 3 and parts[2]:
                    shown = parts[2]
            cb = QCheckBox(shown)
            cb.setChecked(on)
            mode = MODE_LABEL.get(t.mode, t.mode)
            head_tip = f"{name}\n[{mode}] {(t.description or '')[:160]}"
            if why:
                # 被权限/放行挡住的工具：勾不动，但说清为什么
                cb.setEnabled(False)
                cb.setToolTip(f"{why}\n（先用输入框下面的权限选择放开）")
            else:
                cb.setToolTip(head_tip)
            cb.toggled.connect(lambda on_, n=name: self._toggle(n, on_))
            bv.addWidget(_ToolRow(cb, toolnames.zh(name, t.description)))

        expanded = self._open.get(gname, bool(n_off))
        body.setVisible(expanded)
        head.blockSignals(True)          # 别让「设初值」被当成用户点了一下
        head.setChecked(expanded)
        head.setArrowType(Qt.DownArrow if expanded else Qt.RightArrow)
        head.blockSignals(False)

        def flip(on, g=gname, b=body, h=head):
            self._open[g] = on
            b.setVisible(on)
            h.setArrowType(Qt.DownArrow if on else Qt.RightArrow)

        head.toggled.connect(flip)
        wv.addWidget(head)
        wv.addWidget(body)
        self._heads[gname] = (head, [r[0] for r in rows])
        return wrap

    def _refresh_counts(self) -> None:
        """勾一下之后就地改账目——不整块重建，免得展开状态和滚动位置被抖掉。"""
        total = len(tools.REGISTRY)
        off = len([n for n in tools.REGISTRY if n in tools.DISABLED])
        if self._summary is not None:
            self._summary.setText(f"{total} 个工具 · " +
                                  (f"{off} 个关掉" if off else "全开"))
        for gname, (head, names) in self._heads.items():
            n_off = 0
            for n in names:
                t = tools.REGISTRY.get(n)
                if t is None:
                    continue
                if n in tools.DISABLED or t.blocked_reason():
                    n_off += 1
            state = "全开" if not n_off else f"{n_off} 个关着/被挡"
            head.setText(f"{self._title(gname)}   {len(names)} 个 · {state}")

    @staticmethod
    def _title(gname: str) -> str:
        """分组标题带中文：`fs  文件` / `MCP · 浏览器（browser）`。"""
        return toolnames.group(gname)

    def _toggle(self, name: str, enabled: bool) -> None:
        if self._on_toggle:
            self._on_toggle(name, enabled)
        self._refresh_counts()
