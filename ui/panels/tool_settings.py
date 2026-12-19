"""工具设置：分类在左，工具卡在右，每张卡一个拨动开关。

为什么单独一页、而不是留在右侧那一栏：右侧五个面板共享一个竖列，
工具清单被压到几百像素，四十多个工具要滚半天才找得到。而开关是**低频操作**——
你偶尔调一次，不该常驻占位置。挪进设置，位置还给主界面。

为什么拨一下立即生效、不走「保存」：开关的心智就是「拨了就是拨了」。
攒着等保存，拨完看不出区别，还会和「取消」打架——拨了三下再点取消，
该不该回滚？不设这个歧义。

为什么中文名当主标题、英文名缩成小灰字：界面是给人看的，英文名只在
配置和日志里对得上才有用；但真出问题时你得能照着英文名去搜，所以留着。
"""
from PySide6.QtCore import QRectF, Qt, QTimer, QVariantAnimation, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QLineEdit,
                               QListWidget, QListWidgetItem, QPushButton,
                               QScrollArea, QSizePolicy, QVBoxLayout, QWidget)

from core import toolnames, tools
from ui.theme import colors

MODE_LABEL = {"read": "只读", "write": "写文件", "exec": "执行命令"}


class Toggle(QWidget):
    """拨动开关：38×22 药丸，圆点带动画。

    比 13×13 的勾选框好在两点：一眼看出「开还是关」（勾选框空着和灰着很难分），
    以及整块可点，不用精准戳那个小方块。
    """

    toggled = Signal(bool)

    W, H, PAD = 38, 22, 3

    def __init__(self, on: bool = False, danger: bool = False, parent=None):
        super().__init__(parent)
        self._on = bool(on)
        self._danger = danger
        self._k = 1.0 if on else 0.0
        self._c = colors()
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(120)
        self._anim.valueChanged.connect(self._tick)
        self.setFixedSize(self.W, self.H)
        self.setCursor(Qt.PointingHandCursor)
        self.setAttribute(Qt.WA_Hover)
        self._hint = ""

    # ---- 外部 ----
    def set_hint(self, text: str) -> None:
        self._hint = text or ""
        self.setToolTip(self._hint)

    def is_on(self) -> bool:
        return self._on

    def set_on(self, on: bool, animate: bool = False) -> None:
        on = bool(on)
        if on == self._on:
            return
        self._on = on
        target = 1.0 if on else 0.0
        if animate:
            self._anim.stop()
            self._anim.setStartValue(self._k)
            self._anim.setEndValue(target)
            self._anim.start()
        else:
            self._k = target
            self.update()

    def _tick(self, v) -> None:
        self._k = float(v)
        self.update()

    # ---- 交互 ----
    def mousePressEvent(self, ev):
        if ev.button() == Qt.LeftButton and self.isEnabled():
            self.set_on(not self._on, animate=True)
            self.toggled.emit(self._on)
            ev.accept()
            return
        super().mousePressEvent(ev)

    # ---- 绘制 ----
    def paintEvent(self, _ev):
        c = self._c
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)

        r = QRectF(1, 1, self.W - 2, self.H - 2)
        rad = r.height() / 2
        path = QPainterPath()
        path.addRoundedRect(r, rad, rad)

        if not self.isEnabled():
            p.setPen(QPen(QColor(c["border"]), 1.4))
            p.setBrush(Qt.NoBrush)
            p.drawPath(path)
        elif self._on:
            fill = QColor(c["warn"] if self._danger else c["accent"])
            p.setPen(Qt.NoPen)
            p.fillPath(path, fill)
        else:
            p.setPen(QPen(QColor(c["dot_idle"]), 1.4))
            p.setBrush(Qt.NoBrush)
            p.drawPath(path)

        d = r.height() - 2 * self.PAD
        x = r.left() + self.PAD + self._k * (r.width() - d - 2 * self.PAD)
        y = r.top() + self.PAD
        if not self.isEnabled():
            knob = QColor(c["border"])
        elif self._on:
            knob = QColor("#ffffff")
        else:
            knob = QColor(c["muted"])
        p.setPen(Qt.NoPen)
        p.setBrush(knob)
        p.drawEllipse(QRectF(x, y, d, d))
        p.end()


class ToolCard(QFrame):
    """一个工具：中文名当主标题，英文名小灰字，一句人话，右边开关。"""

    def __init__(self, name: str, tool, on: bool, why: str, on_toggle, parent=None):
        super().__init__(parent)
        self.setObjectName("toolCard")
        self.name = name
        self._on_toggle = on_toggle

        zh = toolnames.zh(name, tool.description or "") or name
        desc = (tool.description or "").strip()
        mode = tool.mode or ""

        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 9, 12, 9)
        lay.setSpacing(10)

        left = QVBoxLayout()
        left.setContentsMargins(0, 0, 0, 0)
        left.setSpacing(3)

        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(7)

        self.lbl_zh = QLabel(zh)
        self.lbl_zh.setObjectName("cardZh")
        top.addWidget(self.lbl_zh)

        lbl_en = QLabel(name)
        lbl_en.setObjectName("cardEn")
        top.addWidget(lbl_en)

        # 中文名和模式标签撞词时不重复：write_file 的短名就是「写文件」，
        # 后面再跟一个「写文件」标签，看起来像界面出错了
        if mode in MODE_LABEL and MODE_LABEL[mode] != zh:
            tag = QLabel(MODE_LABEL[mode])
            tag.setObjectName(f"tag_{mode}")
            tag.setToolTip({
                "read": "只读：不会改动任何文件",
                "write": "写文件：会创建、覆盖或回退文件",
                "exec": "执行命令：能改系统状态，权限不够时会被拦",
            }.get(mode, ""))
            top.addWidget(tag)

        top.addStretch(1)
        left.addLayout(top)

        if desc:
            lbl_desc = QLabel(_short(desc))
            lbl_desc.setObjectName("cardDesc")
            lbl_desc.setWordWrap(True)
            lbl_desc.setToolTip(desc)
            left.addWidget(lbl_desc)

        if why:
            warn = QLabel(f"用不了：{why}")
            warn.setObjectName("cardWhy")
            warn.setWordWrap(True)
            left.addWidget(warn)

        lay.addLayout(left, 1)

        self.toggle = Toggle(on=on, danger=(mode in ("write", "exec")))
        self.toggle.set_on(on)
        self.toggle.setEnabled(not why)
        if why:
            self.toggle.setToolTip(why)
        self.toggle.toggled.connect(lambda v: self._on_toggle and self._on_toggle(name, v))
        lay.addWidget(self.toggle, 0, Qt.AlignVCenter)

        self.set_on_state(on, why)

    def set_on_state(self, on: bool, why: str = "") -> None:
        """关掉后整张卡变淡——不然一屏四十张卡，看不出哪些是停的。"""
        self.setProperty("off", not on and not why)
        self.style().unpolish(self)
        self.style().polish(self)


def _short(text: str, limit: int = 78) -> str:
    """一句话说完。卡片上放整段描述会挤成三行，反而看不清。

    顺手去掉 `**`：工具描述是给模型读的 Markdown，卡片是纯文本 label，
    不去掉就会把星号原样露出来（`**图上任意一点的坐标**`）。
    """
    one = " ".join(text.replace("**", "").replace("`", "").split())
    return one if len(one) <= limit else one[: limit - 1].rstrip() + "…"


class ToolSettingsPanel(QWidget):
    """设置里的「工具」页。

    左：分类竖排，带 `8/8` 账目，一眼看出哪组有关有漏。
    右：当前分类的工具卡。
    顶：搜索 + 全开/全关 + 总账。

    分类竖排而不是横铺：12 个组横着排，每个只剩 70 px，
    「定时跑流程」这种名字放不下；竖排还顺带能显示每组的开关计数。
    """

    def __init__(self, on_toggle=None, on_bulk=None, provider_label="", parent=None):
        super().__init__(parent)
        self._on_toggle = on_toggle
        self._on_bulk = on_bulk
        self.provider_label = provider_label or ""
        self._cards: dict = {}
        self._heads: dict = {}
        self._groups: list = []
        self._cur = ""

        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(8)

        # ---- 顶部：搜索 / 全开全关 / 总账 ----
        bar = QHBoxLayout()
        bar.setContentsMargins(0, 0, 0, 0)
        bar.setSpacing(7)

        self.search = QLineEdit()
        self.search.setPlaceholderText("搜工具：名字、英文名、干什么都行")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._filter)
        bar.addWidget(self.search, 1)

        self.btn_all_on = QPushButton("全开")
        self.btn_all_on.setObjectName("ghost")
        self.btn_all_on.setToolTip("把所有工具都打开")
        self.btn_all_on.clicked.connect(lambda: self._bulk(True))
        bar.addWidget(self.btn_all_on)

        self.btn_all_off = QPushButton("全关")
        self.btn_all_off.setObjectName("ghost")
        self.btn_all_off.setToolTip("全部关掉，用到哪个再开——本地小模型工具少反而选得准")
        self.btn_all_off.clicked.connect(lambda: self._bulk(False))
        bar.addWidget(self.btn_all_off)

        self.summary = QLabel("")
        self.summary.setObjectName("toolsSummary")
        bar.addWidget(self.summary)
        v.addLayout(bar)

        self.hint = QLabel(self._hint_text())
        self.hint.setObjectName("muted")
        self.hint.setWordWrap(True)
        v.addWidget(self.hint)

        # ---- 主体：左分类 + 右卡片 ----
        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(10)

        self.nav = QListWidget()
        self.nav.setObjectName("groupNav")
        self.nav.setFixedWidth(150)
        self.nav.setFrameShape(QFrame.NoFrame)
        # 竖排列表不需要横滚；不关会挂一条空白槽在底下，像多出个控件
        self.nav.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.nav.currentRowChanged.connect(self._pick_group)
        body.addWidget(self.nav)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.holder = QWidget()
        self.holder.setObjectName("cardHolder")
        self.cards = QVBoxLayout(self.holder)
        self.cards.setContentsMargins(0, 0, 6, 8)
        self.cards.setSpacing(6)
        self.cards.addStretch(1)
        self.scroll.setWidget(self.holder)
        body.addWidget(self.scroll, 1)

        v.addLayout(body, 1)

        self.reload()

    # ---------- 数据 ----------

    def _hint_text(self) -> str:
        who = f"「{self.provider_label}」" if self.provider_label else "当前"
        return (f"正在设置{who}这一档的工具。拨一下立刻生效，不用点保存；"
                f"各服务商各存一套，换模型自动换成那一档，关掉的工具不占上下文。")

    def reload(self) -> None:
        groups = tools.groups()
        order = sorted(groups, key=lambda g: (g.startswith("mcp:"), g))
        self._groups = order

        self.nav.blockSignals(True)
        self.nav.clear()
        for g in order:
            item = QListWidgetItem("")
            item.setData(Qt.UserRole, g)
            self.nav.addItem(item)
        self.nav.blockSignals(False)

        self._build_all(order, groups)
        self._paint_nav()
        self._refresh_counts()

        # 默认停在「文件」组：那是日常调得最多的一组。
        # 落在 ask（只有 ask_user 一个）会显得这页是空的。
        home = "fs" if "fs" in order else (order[0] if order else "")
        keep = self._cur if self._cur in order else home
        self._cur = keep
        self._jump(keep)

    def _paint_nav(self) -> None:
        """组名 + `8/8` 账目。关着的组一进列表就看得出。"""
        groups = tools.groups()
        for i in range(self.nav.count()):
            item = self.nav.item(i)
            g = item.data(Qt.UserRole)
            names = groups.get(g) or []
            on = sum(1 for n in names
                     if n not in tools.DISABLED
                     and not (tools.REGISTRY[n].blocked_reason()
                              if n in tools.REGISTRY else None))
            title = toolnames.group(g)
            item.setText(f"{title}   {on}/{len(names)}")

    # ---------- 卡片 ----------

    @staticmethod
    def _state(t):
        """返回 (开关该在的位置, 真正的权限说明)。

        blocked_reason() 是给模型看的：它把「你自己把它关了」也当成一条理由
        （`工具 xxx 已在配置里禁用`）。这页不能照单全收——照那样判，
        关掉一个工具之后它的开关就变灰，再也打不开了。
        所以先问 DISABLED（那是开关自己的事），剩下拿到的才是真权限问题。
        """
        if t.name in tools.DISABLED:
            return False, ""
        why = t.blocked_reason() or ""
        return (not why), why

    def _build_all(self, order, groups) -> None:
        """一次把 45 张卡全建出来，分组标题夹在中间。

        为什么不按分类现建现删：那样搜索就得跨组重建，切回来会丢滚动位置，
        而且「搜到一个不在当前组的东西」只能把你硬拽走。全建好之后，
        分类只是滚动锚点，搜索只是显隐——两件事互不干扰。
        45 张卡一次构建约几十毫秒，比每次重建划算。
        """
        while self.cards.count() > 1:
            it = self.cards.takeAt(0)
            w = it.widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()
        self._cards = {}
        self._heads = {}

        for g in order:
            head = QLabel(toolnames.group(g))
            head.setObjectName("groupTitle")
            self.cards.insertWidget(self.cards.count() - 1, head)
            self._heads[g] = head
            # 排序：真用不了的垫底，其余按中文名。
            # 注意不能用 blocked_reason() 判断——它对「已禁用」也返回非空，
            # 那样每关一个工具，它就跑到组末尾去了；关掉该留在原位变暗。
            for n in sorted(groups.get(g) or [],
                            key=lambda n: (bool(self._state(tools.REGISTRY[n])[1]),
                                           toolnames.zh(n) or n)):
                t = tools.REGISTRY[n]
                on, why = self._state(t)
                card = ToolCard(n, t, on, why, self._toggle)
                self._cards[n] = card
                self.cards.insertWidget(self.cards.count() - 1, card)

    def _jump(self, gname: str) -> None:
        """滚到某组的标题，并把左边列表选中同步过去（不再重建卡片）。"""
        head = self._heads.get(gname)
        if head is not None:
            self.scroll.ensureWidgetVisible(head, 0, 0)
            # 布局这会儿还在变（长描述换行、卡片高度重算），当场取 y 拿到的是
            # 中间态——一设就滚过头，组标题跑到视口外面去。等这一轮事件走完
            # 再对一次；第一次显示时一轮没算完，60ms 再兜一次。
            for delay in (0, 60):
                QTimer.singleShot(delay, lambda h=head: self._snap_top(h))
        for i in range(self.nav.count()):
            if self.nav.item(i).data(Qt.UserRole) == gname:
                self.nav.blockSignals(True)
                self.nav.setCurrentRow(i)
                self.nav.blockSignals(False)
                break

    def _snap_top(self, head) -> None:
        """把某组标题对齐到滚动区顶部（不是「让它可见」——那个会留半截上一组）。"""
        bar = self.scroll.verticalScrollBar()
        if bar.maximum() <= 0 or not head.isVisible():
            return
        bar.setValue(max(0, head.y() - 4))

    def showEvent(self, ev):
        """第一次显示时补滚一次。

        构造期 reload 里那次 _jump 是空转的：窗口还没显示，滚动区没有真实尺寸，
        ensureWidgetVisible 算不出位置。结果就是左边亮着「文件」、右边停在最顶上。
        """
        super().showEvent(ev)
        if self._cur:
            self._jump(self._cur)

    # ---------- 交互 ----------

    def _pick_group(self, row: int) -> None:
        if row < 0:
            return
        g = self.nav.item(row).data(Qt.UserRole)
        self._cur = g
        self.search.clear()          # 手动选组＝从这组从头看，别让旧搜索词挡着
        self._jump(g)

    def _filter(self, text: str) -> None:
        """搜索纯做显隐，不切组：命中的卡片和它所属的组标题留下，其余藏起来。"""
        q = (text or "").strip().lower()
        if not q:
            for card in self._cards.values():
                card.setVisible(True)
            for head in self._heads.values():
                head.setVisible(True)
            return
        hit_groups = set()
        for name, card in self._cards.items():
            t = tools.REGISTRY[name]
            hay = " ".join([name, toolnames.zh(name) or "",
                            t.description or ""]).lower()
            ok = q in hay
            card.setVisible(ok)
            if ok:
                hit_groups.add(t.group)
        for g, head in self._heads.items():
            head.setVisible(g in hit_groups)
        if hit_groups:
            self.scroll.verticalScrollBar().setValue(0)

    def _toggle(self, name: str, on: bool) -> None:
        if self._on_toggle:
            self._on_toggle(name, on)
        self._refresh_counts()

    def _bulk(self, on: bool) -> None:
        if not self._on_bulk:
            return
        all_names = set(tools.REGISTRY)
        disabled = set() if on else set(all_names)
        self._on_bulk(disabled)
        self.reload()

    def _refresh_counts(self) -> None:
        total = len(tools.REGISTRY)
        off = len([n for n in tools.REGISTRY if n in tools.DISABLED])
        self.summary.setText(f"{total} 个 · 开 {total - off}")
        self._paint_nav()
        for name, card in self._cards.items():
            t = tools.REGISTRY.get(name)
            if t is None:
                continue
            on, why = self._state(t)
            # 开关本身也要拉回一致：别处（全关/configure/reload）改了停用集合，
            # 只改卡片背景不改开关，就会出现「卡片是暗的、开关还亮着」
            card.toggle.set_on(on)
            card.set_on_state(on, why)
