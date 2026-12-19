"""工具设置页：分类、卡片、拨动开关、搜索、全开全关。

重点是行为不是长相：拨一下要真的调到回调、计数要跟着变、
被权限挡住的要拨不动、搜索要能跨组找人。样子靠截图看，这里只管逻辑。
"""
import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from core import toolnames, tools  # noqa: E402
from core.tools.loader import load_builtin  # noqa: E402

load_builtin()
app = QApplication.instance() or QApplication([])

from ui.panels.tool_settings import Toggle, ToolSettingsPanel  # noqa: E402

PASS = 0
FAIL = 0


def chk(name: str, cond: bool, extra: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ok  {name}")
    else:
        FAIL += 1
        print(f"  !!  {name}   {extra}")


def main() -> int:
    # 记下原始状态，测完还回去（同进程里别的测试可能还看它）
    origin = set(tools.DISABLED)
    seen = []

    def on_toggle(name, on):
        seen.append((name, on))
        # 模拟 main_window：改的就是 registry 的那份集合
        if on:
            tools.DISABLED.discard(name)
        else:
            tools.DISABLED.add(name)

    def on_bulk(disabled):
        seen.append(("__bulk__", set(disabled)))
        tools.DISABLED.clear()
        tools.DISABLED.update(disabled)

    page = ToolSettingsPanel(on_toggle=on_toggle, on_bulk=on_bulk)
    # 必须真 show 出来：没显示的窗口里 isVisible() 恒为 False，
    # 搜索那几条断言会全部误判成「什么都没显示」
    page.resize(900, 600)
    page.show()
    app.processEvents()

    print("— 结构 —")
    chk(f"分类数与注册表一致（{page.nav.count()}）",
        page.nav.count() == len(tools.groups()))
    chk("默认停在文件组", page._cur == "fs", page._cur)
    chk("所有工具都建好了卡", len(page._cards) == len(tools.REGISTRY),
        f"{len(page._cards)} vs {len(tools.REGISTRY)}")
    chk("每组都有一行、带中文与账目",
        all("/" in page.nav.item(i).text()
            for i in range(page.nav.count())))
    chk("每个组都有标题块", len(page._heads) == len(tools.groups()))
    chk("总账写着开几个",
        "开" in page.summary.text() and str(len(tools.REGISTRY)) in page.summary.text(),
        page.summary.text())
    chk("每张卡都有中文名",
        all(c.lbl_zh.text() for c in page._cards.values()))

    print("— 拨开关 —")
    name = "read_file"
    card = page._cards[name]
    before = len([n for n in tools.REGISTRY if n in tools.DISABLED])
    chk("初始是开着的", card.toggle.is_on())
    QTest.mouseClick(card.toggle, Qt.LeftButton)
    chk("点了之后回调收到", seen and seen[-1] == (name, False), str(seen[-1:]))
    chk("开关状态翻转", not card.toggle.is_on())
    chk("停用集合真的进了", name in tools.DISABLED)
    after = len([n for n in tools.REGISTRY if n in tools.DISABLED])
    chk("关掉的计数 +1", after == before + 1, f"{before} → {after}")
    chk("卡片标记成 off", bool(card.property("off")), str(card.property("off")))
    chk("总账跟着减一", f"开 {len(tools.REGISTRY) - after}" in page.summary.text(), page.summary.text())

    QTest.mouseClick(card.toggle, Qt.LeftButton)
    chk("再点回去", card.toggle.is_on() and name not in tools.DISABLED)

    print("— 关掉的工具必须还能打开 —")
    # blocked_reason() 会把「已禁用」也当成理由返回。要是面板照单全收，
    # 关掉之后再重建，开关就被判成「用不了」变灰——工具一旦关了就再也开不回来。
    page._toggle("list_dir", False)
    page.reload()
    app.processEvents()
    card2 = page._cards["list_dir"]
    chk("关掉后重建，开关没被锁死", card2.toggle.isEnabled())
    chk("关掉后重建，开关是关着的", not card2.toggle.is_on())
    chk("关掉后重建，卡片是暗的", bool(card2.property("off")))
    QTest.mouseClick(card2.toggle, Qt.LeftButton)
    chk("再拨一下能开回来", "list_dir" not in tools.DISABLED)
    page._toggle("read_file", False)
    app.processEvents()

    print("— 被权限挡住的 —")
    blocked = [(n, c) for n, c in page._cards.items()
               if tools.REGISTRY[n].blocked_reason()]
    if blocked:
        n0, c0 = blocked[0]
        chk(f"被挡的开关点不动（{n0}）", not c0.toggle.isEnabled())
        seen.clear()
        QTest.mouseClick(c0.toggle, Qt.LeftButton)
        chk("点它也不会发回调", not seen, str(seen))
    else:
        print("  ..  当前没有受阻工具，跳过")

    print("— 搜索 —")
    page.search.setText("截屏")
    app.processEvents()
    vis = [n for n, c in page._cards.items() if c.isVisible()]
    chk("搜「截屏」跨组命中，只留下它", vis == ["screen_shot"], str(vis))
    shown_heads = [g for g, h in page._heads.items() if h.isVisible()]
    chk("只留下命中的那一组标题", shown_heads == ["desktop"], str(shown_heads))

    page.search.setText("")
    app.processEvents()
    chk("清空后卡片都回来", all(c.isVisible() for c in page._cards.values()))
    chk("清空后标题都回来", all(h.isVisible() for h in page._heads.values()))

    page.search.setText("read_file")
    app.processEvents()
    vis = [n for n, c in page._cards.items() if c.isVisible()]
    chk("搜英文名能中（描述里提到它的也算，grep 写到了 read_file）",
        "read_file" in vis, str(vis))

    page.search.setText("搜内容")
    app.processEvents()
    vis = [n for n, c in page._cards.items() if c.isVisible()]
    chk("搜中文名也能中", vis == ["grep"], str(vis))
    page.search.setText("")

    print("— 切分类 —")
    for i in range(page.nav.count()):
        g = page.nav.item(i).data(Qt.UserRole)
        if g == "desktop":
            page.nav.setCurrentRow(i)
            break
    app.processEvents()
    chk("切到桌面组", page._cur == "desktop", page._cur)
    chk("切组不重建卡片",
        len(page._cards) == len(tools.REGISTRY), str(len(page._cards)))
    chk("桌面组里有截屏", "screen_shot" in page._cards)

    print("— 全关 / 全开 —")
    seen.clear()
    page.btn_all_off.click()
    chk("全关发了 bulk", seen and seen[-1][0] == "__bulk__", str(seen[-1:]))
    chk("全关后所有工具都停", tools.DISABLED == set(tools.REGISTRY))
    chk("总账显示开 0", "开 0" in page.summary.text(), page.summary.text())

    seen.clear()
    page.btn_all_on.click()
    chk("全开后一个都不停", not tools.DISABLED, str(tools.DISABLED))

    print("— 开关控件本身 —")
    t = Toggle(on=False)
    got = []
    t.toggled.connect(got.append)
    QTest.mouseClick(t, Qt.LeftButton)
    chk("Toggle 自己发信号", got == [True], str(got))
    t.set_enabled = None  # 只占位，下面用真接口
    t.setEnabled(False)
    QTest.mouseClick(t, Qt.LeftButton)
    chk("禁用后点不动", got == [True], str(got))
    t.setEnabled(True)
    t.set_on(False)
    chk("set_on 直接改状态", not t.is_on())

    # 还原
    tools.DISABLED.clear()
    tools.DISABLED.update(origin)

    print(f"\n工具设置页：{PASS} 通过 / {FAIL} 失败")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
