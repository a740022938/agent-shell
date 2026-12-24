"""主题：跟随系统深浅色，并提供全局 QSS。

检测顺序：Qt 的 colorScheme() → Windows 注册表 → 默认浅色。
主窗口监听 colorSchemeChanged，系统一换主题就整体重刷。
"""
from pathlib import Path

from PySide6.QtCore import Qt

from core import palette

_ASSETS = Path(__file__).resolve().parent.parent / "assets"
_scheme = "light"
# 用户偏好：auto 才去问系统，dark / light 就是定死。
# 存两件事而不是一件：只存"当前是哪套"的话，系统一换主题用户的选择就被冲掉了，
# 而用户按住深色这件事恰恰是他不想被系统改的。
_pref = "auto"


def detect(app) -> str:
    try:
        s = app.styleHints().colorScheme()
        if s == Qt.ColorScheme.Dark:
            return "dark"
        if s == Qt.ColorScheme.Light:
            return "light"
    except Exception:
        pass

    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
        ) as k:
            light, _ = winreg.QueryValueEx(k, "AppsUseLightTheme")
        return "light" if light else "dark"
    except Exception:
        return "light"


def apply(app, pref: str = None) -> str:
    """定这次用哪套配色并全局刷一遍 QSS。

    `pref` 给了就一并改偏好（设置里存的 ui.theme 启动时传进来）；
    不给就沿用上次的偏好。auto 才去问系统。
    """
    global _scheme
    if pref is not None:
        set_pref(pref)
    _scheme = detect(app) if _pref == "auto" else _pref
    app.setStyleSheet(qss())
    return _scheme


def set_pref(name: str) -> None:
    global _pref
    _pref = name if name in ("auto", "dark", "light") else "auto"


def pref() -> str:
    return _pref


def follow_system() -> bool:
    return _pref == "auto"


def force(name: str) -> None:
    """测试用：强制指定配色，绕过系统检测。只在 auto 档有用。"""
    global _pref
    _pref = "auto"
    global _scheme
    _scheme = name if name in ("light", "dark") else "light"


def scheme() -> str:
    return _scheme


def colors() -> dict:
    return palette.get(_scheme)


def dark_titlebar(win, dark: bool) -> None:
    """把 Windows 那根标题栏也刷成暗的。

    标题栏是系统画的，QSS 够不着，于是深色界面顶着一根白条——比任何
    配色问题都跳。直接叫 DWM 画：属性 20 是新编号，19 是 1809~1903 的老编号，
    两个都试一次，谁先认就用谁。非 Windows / 老系统静默跳过，不影响启动。
    """
    try:
        import ctypes
        import sys
        if sys.platform != "win32":
            return
        hwnd = int(win.winId())
        val = ctypes.c_int(1 if dark else 0)
        dwm = ctypes.windll.dwmapi
        # 参数必须显式声明：不声明时 HWND 按 c_int 传，64 位下会被截断。
        # 低地址的句柄碰巧没事，崩在别人机器上就没法查了。
        dwm.DwmSetWindowAttribute.argtypes = [
            ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_uint]
        # 两个编号都设一遍，不能"成功就 return"：
        # Win10 22H2 上 20 返回 S_OK 但值不落地（最大化后尤其），
        # 只认返回码会把"设了"当成"生效了"。
        for attr in (20, 19):
            try:
                dwm.DwmSetWindowAttribute(
                    ctypes.c_void_p(hwnd), attr, ctypes.byref(val), 4)
            except Exception:            # noqa: BLE001  单个编号失败不影响另一个
                pass
    except Exception:                    # noqa: BLE001  刷不上就算了，不能因为标题栏启动不了
        return


def qss() -> str:
    c = colors()
    arrow = (_ASSETS / f"arrow-down-{_scheme}.svg").as_posix()
    check = (_ASSETS / "check.svg").as_posix()
    return f"""
QWidget {{ background:{c['bg']}; color:{c['fg']};
          font-family:"Microsoft YaHei UI"; font-size:13px; }}
QMainWindow, QDialog {{ background:{c['bg']}; }}
/* 页签：自己画一条下划线。
   系统默认那套在深色下是灰底灰字——设置页顶上「模型/工具/插头/存储」几乎看不见，
   而它恰恰是这一页唯一的入口。 */
QTabWidget::pane {{ border:none; border-top:1px solid {c['hr']}; top:-1px; }}
QTabBar::tab {{ background:transparent; color:{c['muted']};
                padding:7px 12px 6px 12px; margin-right:4px; border:none;
                border-bottom:2px solid transparent; }}
QTabBar::tab:hover {{ color:{c['fg']}; }}
QTabBar::tab:selected {{ color:{c['fg']}; font-weight:600;
                         border-bottom:2px solid {c['accent']}; }}
QLabel {{ background:transparent; color:{c['fg']}; }}
QLabel#panelTitle {{ font-size:14px; font-weight:600; }}
QLabel#statusText {{ color:{c['muted']}; font-size:12px; padding:2px 4px; }}
QLabel#sideTitle {{ color:{c['muted']}; font-size:12px; font-weight:600;
                   padding:2px 4px 6px 4px; }}
QLabel#panelArrow {{ color:{c['muted']}; font-size:11px; }}
QLabel#panelBadge {{ color:{c['muted']}; font-size:11px; }}
QLabel#muted {{ color:{c['muted']}; font-size:12px; }}
/* 插头页那盏灯：背后那个服务在不在（只对配了 health 的插头出现） */
QLabel#healthOn {{ color:{c['ok']}; font-size:12px; }}
QLabel#healthOff {{ color:{c['muted']}; font-size:12px; }}
QLabel#groupTitle {{ color:{c['muted']}; font-size:11px; font-weight:600;
                    padding:8px 0 1px 2px; }}
/* 流程那一行总账：看着像小标题，实际能点开（第七十五刀） */
QPushButton#flowHead {{ background:transparent; border:none; color:{c['muted']};
                        font-size:11px; font-weight:600; text-align:left;
                        padding:8px 0 1px 2px; }}
QPushButton#flowHead:hover {{ color:{c['accent']}; }}
QLabel#toolsSummary {{ color:{c['muted']}; font-size:11px; padding:2px 2px 4px 2px; }}
QLabel#toolZh {{ color:{c['muted']}; font-size:11px; padding-top:1px; }}
/* 工具设置页：左边分类、右边卡片，每张卡一个拨动开关 */
QListWidget#groupNav {{ background:transparent; border:none; outline:none; }}
QListWidget#groupNav::item {{ padding:6px 8px; border-radius:6px; color:{c['fg']}; }}
QListWidget#groupNav::item:hover {{ background:{c['ghost_bg']}; }}
QListWidget#groupNav::item:selected {{ background:{c['ghost_hover']}; color:{c['accent']};
                                      font-weight:600; }}
QWidget#cardHolder {{ background:transparent; }}
QFrame#toolCard {{ background:{c['card_bg']}; border:1px solid {c['card_border']};
                  border-radius:7px; }}
QFrame#toolCard[off="true"] {{ background:{c['ghost_bg']}; border-color:{c['border']}; }}
QFrame#toolCard[off="true"] QLabel {{ color:{c['muted']}; }}
QLabel#cardZh {{ font-size:13px; font-weight:600; }}
QLabel#cardEn {{ color:{c['muted']}; font-size:11px; }}
QLabel#cardDesc {{ color:{c['muted']}; font-size:12px; }}
QLabel#cardWhy {{ color:{c['err']}; font-size:11px; }}
QLabel#tag_read {{ color:{c['ok']}; background:{c['ghost_bg']}; border-radius:4px;
                  padding:1px 6px; font-size:10px; }}
QLabel#tag_write {{ color:{c['accent']}; background:{c['ghost_bg']}; border-radius:4px;
                   padding:1px 6px; font-size:10px; }}
QLabel#tag_exec {{ color:{c['warn']}; background:{c['ghost_bg']}; border-radius:4px;
                  padding:1px 6px; font-size:10px; }}
QToolButton#groupHead {{ color:{c['muted']}; font-size:11px; font-weight:600;
                        text-align:left; padding:4px 2px 2px 2px; border:none;
                        background:transparent; }}
QToolButton#groupHead:hover {{ color:{c['fg']}; }}
QToolButton#groupHead:checked {{ color:{c['fg']}; }}
QLabel#planItem {{ font-size:12px; }}
QLabel#planDone {{ font-size:12px; color:{c['muted']}; }}
QLabel#planDoing {{ font-size:12px; color:{c['accent']}; font-weight:600; }}
QLabel#planHead {{ font-size:11px; color:{c['muted']}; padding:0 0 3px 0; }}
QLabel#planNote {{ font-size:11px; color:{c['muted']}; font-style:italic; padding-left:2px; }}
QLabel#planCount {{ color:{c['muted']}; font-size:11px; }}
QLabel#planDot {{ font-size:11px; font-weight:600; border-radius:9px; }}
QLabel#planDot[planState="done"] {{ color:#fff; background:{c['ok']}; }}
QLabel#planDot[planState="doing"] {{ color:#fff; background:{c['accent']}; }}
QLabel#planDot[planState="todo"] {{ color:{c['dot_idle']}; background:transparent; }}
QLabel#planDot[planState="skip"] {{ color:{c['muted']}; background:transparent; }}
QWidget#planRow[doing="true"] {{ border:1px solid {c['accent']}; border-radius:6px; background:{c['ghost_bg']}; }}
QLabel#planStateText[state="done"] {{ color:{c['ok']}; }}
QLabel#planStateText[state="doing"] {{ color:{c['accent']}; }}
QLabel#planStateText[state="todo"] {{ color:{c['muted']}; }}
QLabel#planStateText[state="skip"] {{ color:{c['muted']}; }}
QLabel#observerTaskTitle {{ color:{c['fg']}; font-size:13px; font-weight:600; padding:0 10px; }}

QWidget#sidebar {{ background:{c['panel']}; border-right:1px solid {c['border']}; }}
QListWidget#sessionList {{ background:transparent; border:none; outline:none; }}
QListWidget#sessionList::item {{ padding:7px 8px; border-radius:6px; color:{c['fg']}; }}
QListWidget#sessionList::item:selected {{ background:{c['ghost_hover']}; color:{c['accent']}; }}

QListWidget#mcpList {{ background:transparent; border:none; outline:none; }}
QListWidget#mcpList::item {{ padding:7px 8px; border-radius:6px; color:{c['fg']}; }}
QListWidget#mcpList::item:hover {{ background:{c['ghost_bg']}; }}
QListWidget#mcpList::item:selected {{ background:{c['ghost_hover']}; color:{c['accent']}; }}

QFrame#panel {{ background:{c['panel']}; border:1px solid {c['border']};
               border-radius:8px; }}
QFrame#panelHeader {{ background:transparent; border:none; border-radius:7px; }}
QFrame#panelHeader:hover {{ background:{c['ghost_bg']}; }}

QCheckBox {{ background:transparent; color:{c['fg']}; spacing:7px; padding:1px 0; }}
QCheckBox::indicator {{ width:13px; height:13px; border-radius:3px;
                       border:1px solid {c['border']}; background:{c['input_bg']}; }}
QCheckBox::indicator:hover {{ border-color:{c['accent']}; }}
QCheckBox::indicator:checked {{ background:{c['accent']}; border-color:{c['accent']};
                               image:url("{check}"); }}
QCheckBox::indicator:disabled {{ background:{c['ghost_bg']}; border-color:{c['border']}; }}

QTextBrowser {{ background:{c['panel']}; color:{c['fg']};
               border:1px solid {c['border']}; border-radius:8px; padding:10px; }}
QScrollArea#chatArea, QWidget#chatHost {{ background:{c['bg']}; border:none; }}
QLabel#userText {{ background:{c['ghost_bg']}; color:{c['fg']};
                  border-radius:12px; padding:10px 14px; }}
/* 图片气泡：白边一圈，看着像贴纸，不跟文字气泡抢 */
QLabel#bubbleThumb {{ border:1px solid {c['border']}; border-radius:10px;
                      background:{c['panel']}; }}
QWidget#attBar {{ background:transparent; }}
QWidget#attChip {{ background:{c['ghost_bg']}; border:1px solid {c['border']};
                   border-radius:8px; }}
QLabel#attThumb {{ background:transparent; color:{c['ghost_fg']}; font-size:12px; }}
/* 产物卡：对话流里「写完了，点开看看」的那一张 */
QWidget#artifactCard {{ background:{c['card_bg']}; border:1px solid {c['card_border']};
                        border-radius:8px; }}
QWidget#artifactCard:hover {{ border-color:{c['accent']}; }}
QLabel#artifactBadge {{ background:{c['accent']}; color:#ffffff; border-radius:6px;
                        font-size:13px; font-weight:600; }}
QLabel#artifactName {{ font-size:13px; font-weight:600; }}
QLabel#artifactMeta {{ color:{c['muted']}; font-size:11px; }}
QLabel#artThumb {{ background:transparent; border-radius:6px; }}
QPushButton#artPlay {{ background:{c['accent']}; color:#ffffff; border:none;
                      border-radius:17px; font-size:14px; padding:0; }}
QPushButton#artPlay:hover {{ background:{c['accent']}; border:1px solid {c['fg']}; }}
/* 细轨细柄：0 位置时那个柄只是个点，别做粗了像颗痣。
   柄平时用灰的——蓝柄停在 0 位置会像「第二个按钮」，看图的人会先去点它。 */
QSlider#artBar {{ min-height:14px; }}
QSlider#artBar::groove:horizontal {{ height:4px; background:{c['border']};
                                    border-radius:2px; }}
QSlider#artBar::sub-page:horizontal {{ background:{c['accent']}; border-radius:2px; }}
QSlider#artBar::handle:horizontal {{ width:9px; margin:-3px 0; border-radius:5px;
                                    background:{c['muted']}; }}
QSlider#artBar::handle:horizontal:hover {{ background:{c['accent']}; }}
QLabel#artCover {{ background:#0d0d0f; color:#ffffff; border:1px solid {c['border']};
                  border-radius:6px; font-size:18px; }}
/* 右栏预览（第七十七刀）：一件东西的主位，样式跟着面板走，不再套一层白盒 */
/* 预览那块跟面板长一个样：右栏换页时不该从「有框的卡」变成「一片裸底」 */
QWidget#previewPane {{ background:{c['panel']}; border:1px solid {c['border']};
                       border-radius:8px; }}
QLabel#previewTitle {{ font-size:13px; font-weight:600; }}
QPushButton#previewClose {{ background:transparent; border:none; color:{c['muted']};
                            font-size:12px; padding:0; border-radius:5px; }}
QPushButton#previewClose:hover {{ background:{c['ghost_bg']}; color:{c['fg']}; }}
/* 音频/视频/压缩包这类只给一个「大字徽标」，按类型写汉字（图/音/影/文/件） */
QLabel#previewBadge {{ background:{c['card_bg']}; border:1px solid {c['border']};
                       border-radius:10px; color:{c['ghost_fg']}; font-size:40px;
                       font-weight:600; }}
QLabel#previewInfo {{ color:{c['muted']}; font-size:11px; }}
QPlainTextEdit#previewText {{ background:{c['input_bg']}; color:{c['fg']};
                              font-size:12px; border:1px solid {c['border']};
                              border-radius:6px; padding:6px; }}
QPushButton#previewBtn {{ background:{c['ghost_bg']}; border:1px solid {c['border']};
                          border-radius:5px; color:{c['fg']}; font-size:12px;
                          padding:0 10px; }}
QPushButton#previewBtn:hover {{ border-color:{c['accent']}; color:{c['accent']}; }}
/* 右栏播放位：音频那张「脸」要小一号（previewBadge 的 40px 是占了整个主位的） */
QLabel#mediaFace {{ background:{c['card_bg']}; border:1px solid {c['border']};
                    border-radius:10px; color:{c['ghost_fg']}; font-size:28px;
                    font-weight:600; }}
/* 进度条：默认那根又细又暗，右栏里看着像没加载 */
QSlider#mediaSeek::groove:horizontal {{ height:4px; background:{c['border']};
                                        border-radius:2px; }}
QSlider#mediaSeek::sub-page:horizontal {{ background:{c['accent']}; border-radius:2px; }}
QSlider#mediaSeek::handle:horizontal {{ width:10px; height:10px; margin:-4px 0;
                                        border-radius:5px; background:{c['accent']}; }}
QSlider#mediaSeek::handle:horizontal:hover {{ background:{c['fg']}; }}
/* 底行那颗角标：预览占着右栏时，进度就剩这么一块地儿 */
QPushButton#planBadge {{ background:{c['ghost_bg']}; border:1px solid {c['border']};
                         border-radius:5px; color:{c['muted']}; font-size:11px;
                         padding:0 8px; }}
QPushButton#planBadge:hover {{ color:{c['accent']}; border-color:{c['accent']}; }}
/* 手机接入角标：和进度角标同属底栏信息行，同款灰底小角标，不抢主按钮的蓝 */
QPushButton#phoneBadge {{ background:{c['ghost_bg']}; border:1px solid {c['border']};
                          border-radius:5px; color:{c['muted']}; font-size:11px;
                          padding:0 8px; }}
QPushButton#phoneBadge:hover {{ color:{c['accent']}; border-color:{c['accent']}; }}
/* 进度页顶上那行「上次看的」：低调，但点得动——它是一条门，不是一句话 */
QPushButton#lastSeen {{ background:transparent; border:none; color:{c['muted']};
                        font-size:11px; text-align:left; padding:2px 2px 0 4px; }}
QPushButton#lastSeen:hover {{ color:{c['accent']}; }}
QLabel#notice {{ color:{c['err']}; font-size:13px; padding:2px; }}
QLabel#noticeOk {{ color:{c['fg']}; font-size:13px; padding:2px;
                   border-left:2px solid {c['accent']}; padding-left:8px; }}
QPlainTextEdit {{ background:{c['input_bg']}; color:{c['fg']}; font-size:14px;
                 border:1px solid {c['input_border']}; border-radius:8px; padding:8px; }}
QLineEdit {{ background:{c['input_bg']}; color:{c['fg']};
            border:1px solid {c['input_border']}; border-radius:6px; padding:6px 8px; }}
QSpinBox {{ background:{c['input_bg']}; color:{c['fg']};
           border:1px solid {c['input_border']}; border-radius:6px; padding:4px 6px; }}
QDoubleSpinBox {{ background:{c['input_bg']}; color:{c['fg']};
                 border:1px solid {c['input_border']}; border-radius:6px; padding:4px 6px; }}
QComboBox {{ background:{c['input_bg']}; color:{c['fg']};
            border:1px solid {c['input_border']}; border-radius:6px; padding:5px 8px; }}
QComboBox:hover {{ border-color:{c['accent']}; }}
QComboBox:focus {{ border-color:{c['accent']}; }}
QComboBox::drop-down {{ border:none; width:22px; }}
/* QSS 一旦接管 QComboBox，自带箭头就不再画了，得自己给一张（QSS 的 border 拼三角会渲染成小方块） */
QComboBox::down-arrow {{ image:url("{arrow}"); width:10px; height:10px; }}
QComboBox QAbstractItemView {{ background:{c['panel']}; color:{c['fg']};
                              border:1px solid {c['border']};
                              selection-background-color:{c['ghost_hover']};
                              selection-color:{c['fg']}; }}
/* 表格：深色下不给表头写死颜色，标题字会糊在背景里看不清 */
QTableWidget {{ background:{c['input_bg']}; color:{c['fg']};
               border:1px solid {c['border']}; border-radius:8px;
               gridline-color:{c['border']}; }}
QTableWidget::item {{ padding:2px 6px; }}
QTableWidget::item:selected {{ background:{c['ghost_hover']}; color:{c['fg']}; }}
QHeaderView {{ background:{c['panel']}; }}
QHeaderView::section {{ background:{c['panel']}; color:{c['muted']};
                       border:none; border-bottom:1px solid {c['border']};
                       padding:5px 6px; font-size:12px; }}
QTableCornerButton::section {{ background:{c['panel']}; border:none; }}

QPushButton {{ background:{c['accent']}; color:#ffffff; border:none;
              border-radius:6px; padding:7px 18px; }}
QPushButton:hover {{ background:{c['accent_hover']}; }}
QPushButton:disabled {{ background:{c['accent_disabled']}; }}
QPushButton#ghost {{ background:{c['ghost_bg']}; color:{c['ghost_fg']}; }}
QPushButton#ghost:hover {{ background:{c['ghost_hover']}; }}
/* 小方按钮（设置里服务商的 ＋ －）：窄，常规 18px 内边距会把字挤没 */
QPushButton#tiny {{ background:{c['ghost_bg']}; color:{c['ghost_fg']};
                    padding:0; font-size:14px; border-radius:6px; }}
QPushButton#tiny:hover {{ background:{c['ghost_hover']}; color:{c['accent']}; }}
QPushButton#msgAction {{ background:transparent; border:none; color:{c['muted']};
                        font-size:11px; padding:1px 2px; }}
QPushButton#msgAction:hover {{ color:{c['accent']}; }}
/* MCP 工具权限那一格：点着切档，颜色跟着档位走（只读灰 / 标准蓝 / 执行红） */
QPushButton#modeBtn {{ background:{c['ghost_bg']}; color:{c['ghost_fg']};
                       border:none; border-radius:5px; padding:3px 8px;
                       font-size:12px; text-align:left; }}
QPushButton#modeBtn[mode="read"] {{ color:{c['muted']}; }}
QPushButton#modeBtn[mode="write"] {{ background:{c['ghost_bg']}; color:{c['accent']};
                                     font-weight:600; }}
QPushButton#modeBtn[mode="exec"] {{ background:{c['ghost_bg']}; color:{c['err']};
                                    font-weight:600; }}
QPushButton#jumpBottom {{ background:{c['panel']}; color:{c['fg']};
                         border:1px solid {c['border']}; border-radius:17px;
                         font-size:14px; padding:0px; }}
QPushButton#jumpBottom:hover {{ background:{c['ghost_hover']};
                               border-color:{c['accent']}; color:{c['accent']}; }}

/* 输入区下方的控制条：思考模式 + 访问权限 */
QWidget#composerBar {{ background:transparent; }}
QPushButton#chip {{ background:transparent; color:{c['muted']};
                    border:1px solid {c['border']}; border-radius:13px;
                    padding:4px 12px; font-size:12px; }}
QPushButton#chip:hover {{ border-color:{c['accent']}; color:{c['accent']}; }}
QPushButton#chip:checked {{ background:{c['accent']}; color:#ffffff;
                            border-color:{c['accent']}; }}
QPushButton#chip:checked:hover {{ background:{c['accent_hover']};
                                  border-color:{c['accent_hover']}; }}
QComboBox#accessBox {{ font-size:12px; padding:3px 8px; border-radius:13px; }}
QComboBox#accessBox::drop-down {{ width:18px; }}
QComboBox#modelBox {{ font-size:12px; padding:3px 8px; border-radius:13px; }}
QComboBox#modelBox::drop-down {{ width:18px; }}
QComboBox#modelBox:disabled {{ color:{c['muted']}; }}
QComboBox#modeBox {{ font-size:12px; padding:5px 10px; border-radius:13px; }}
QComboBox#modeBox::drop-down {{ width:18px; }}
QComboBox#modeBox:disabled {{ color:{c['muted']}; }}
QLabel#composerHint {{ color:{c['warn']}; font-size:11px; }}

/* 发送/停止：一颗按钮两种意思。空闲是主色，跑起来是红的（红=要你注意） */
QPushButton#runBtn {{ background:{c['accent']}; color:#ffffff; border:none;
                      border-radius:10px; font-size:14px; min-width:76px; }}
QPushButton#runBtn:hover {{ background:{c['accent_hover']}; }}
/* 停止：实心红底白字，深浅两套都不许虚。
   hover 不换底色（深色那版 err 是亮粉，白字压上去看不清），
   改成描一圈白边——鼠标在不在上面，一眼就知道。 */
QPushButton#runBtn[mode="stop"] {{ background:{c['err_btn']}; color:#ffffff; border:none; }}
QPushButton#runBtn[mode="stop"]:hover {{ background:{c['err_btn']}; color:#ffffff;
                                        border:2px solid rgba(255,255,255,0.70); }}

/* 思考过程：左边一根竖线，灰字，和正文区分开 */
QPushButton#reasonHead {{ background:transparent; border:none; color:{c['muted']};
                          font-size:12px; padding:2px 0; text-align:left; }}
QPushButton#reasonHead:hover {{ color:{c['accent']}; }}
QPushButton#reasonHead[state="run"] {{ color:{c['warn']}; }}
QTextBrowser#reasonBody {{ background:transparent; border:none;
                           border-left:2px solid {c['hr']}; border-radius:0;
                           padding:2px 10px; color:{c['muted']}; font-size:12px; }}

/* 工具时间线：跟着回答往下走的一串步骤，默认收成一行 */
QPushButton#stepHead {{ background:transparent; border:none; color:{c['muted']};
                        font-size:12px; padding:2px 0; text-align:left; }}
QPushButton#stepHead:hover {{ color:{c['accent']}; }}
QPushButton#stepHead[state="run"] {{ color:{c['warn']}; }}
QPushButton#stepHead[state="done"] {{ color:{c['ok']}; }}
QPushButton#stepHead[state="fail"] {{ color:{c['err']}; }}
QLabel#stepHead {{ background:transparent; font-size:12px; padding:2px 0; }}
QLabel#stepLine {{ background:transparent; padding:1px 0; }}

/* 顶上那一条：灯 + 模型 + 本轮进度 + 停止 */
QWidget#topBar {{ background:{c['panel']}; border:1px solid {c['border']};
                  border-radius:8px; }}
QLabel#lamp {{ font-size:15px; background:transparent; }}
QLabel#lamp[state="ok"] {{ color:{c['ok']}; }}
QLabel#lamp[state="loading"] {{ color:{c['warn']}; }}
QLabel#lamp[state="error"] {{ color:{c['err']}; }}
QLabel#lamp[state="down"] {{ color:{c['dot_idle']}; }}
QPushButton#topModel {{ font-size:13px; background:transparent; border:none;
                        color:{c['fg']}; padding:2px 5px; border-radius:5px;
                        text-align:left; }}
QPushButton#topModel:hover {{ background:{c['ghost_bg']}; color:{c['accent']}; }}
QLabel#topStep {{ color:{c['muted']}; font-size:12px; background:transparent; }}
/* 顶栏的停止是备用入口（主按钮在输入框右侧），所以不做成大红块——
   但也不能淡到看不见：字用红，底留幽灵，扫一眼就知道那儿能点。 */
QPushButton#topStop {{ background:{c['ghost_bg']}; color:{c['err_btn']}; border:none;
                       border-radius:6px; font-size:12px; padding:4px 12px; }}
QPushButton#topStop:hover {{ background:{c['err_btn']}; color:#ffffff; }}

/* 这一轮的账：模型 · 在哪跑 · 首字 · 速度 · 出多少 · 用时。脚注，小一号 */
QLabel#metricsLine {{ background:transparent; color:{c['muted']}; font-size:11px;
                      padding:4px 0 2px 0; }}

/* 模型提问卡片 */
QWidget#questionCard {{ background:{c['card_bg']}; border:1px solid {c['card_border']};
                        border-radius:10px; }}
QLabel#qaWho {{ color:{c['muted']}; font-size:11px; font-weight:600;
                background:transparent; }}
QLabel#qaQuestion {{ font-size:15px; background:transparent; }}
QPushButton#qaOption {{ background:{c['input_bg']}; color:{c['fg']};
                        border:1px solid {c['input_border']}; border-radius:8px;
                        padding:9px 12px; font-size:13px; text-align:left; }}
QPushButton#qaOption:hover {{ border-color:{c['accent']}; color:{c['accent']}; }}
QPushButton#qaOption:checked {{ border-color:{c['accent']}; background:{c['ghost_bg']}; }}
QPushButton#qaOption:disabled {{ color:{c['muted']}; border-color:{c['border']}; }}
QPushButton#qaOk {{ font-size:13px; padding:6px 16px; }}
QLabel#qaHint {{ color:{c['muted']}; font-size:12px; background:transparent; }}
QLabel#qaResult {{ color:{c['accent']}; font-size:12px; background:transparent; }}

QFrame#toolCard {{ background:{c['card_bg']}; border:1px solid {c['card_border']};
                  border-radius:8px; }}
QScrollArea {{ border:none; background:transparent; }}
QStatusBar {{ background:{c['bg']}; }}
QStatusBar::item {{ border:none; }}

QScrollBar:vertical {{ background:transparent; width:10px; margin:0; }}
QScrollBar::handle:vertical {{ background:{c['border']}; border-radius:5px; min-height:24px; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height:0; }}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background:transparent; }}
QSplitter::handle {{ background:transparent; }}
QToolTip {{ background:{c['panel']}; color:{c['fg']}; border:1px solid {c['border']}; }}
"""
