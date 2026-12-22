"""额外目录：工作目录之外点名放行的目录，读写真认它。

顺带钉死一条语义：「完全」权限管的是「能不能做」（mode），
不管「能在哪儿做」（路径沙箱）——这两件事不能混。
"""
import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6.QtWidgets import QApplication  # noqa: E402

from core import config, tools  # noqa: E402
from core.tools import registry as treg  # noqa: E402
import ui.dialogs.settings as S  # noqa: E402

checks = []


def chk(name, ok, detail=""):
    checks.append(bool(ok))
    print(("  ok  " if ok else "  NG  ") + name + (f"   [{detail}]" if detail else ""))


def cfg_for(work, extra=(), access="standard"):
    cfg = dict(config.DEFAULTS)
    cfg["work_dir"] = str(work)
    cfg["extra_roots"] = [str(x) for x in extra]
    cfg["access"] = access
    cfg["enable_shell"] = True
    return cfg


def main():
    tools.load_builtin()          # 只要内置那套，不扫用户的 tools 目录
    tmp = Path(tempfile.mkdtemp(prefix="xroots-"))
    work = tmp / "work"
    desk = tmp / "Desktop"
    work.mkdir()
    desk.mkdir()
    (desk / "note.txt").write_text("桌面上的东西", encoding="utf-8")

    print("— 越界：报错要给出路 —")
    tools.configure(cfg_for(work))
    try:
        tools.resolve(str(desk / "note.txt"))
        chk("越界被拦", False)
    except PermissionError as e:
        msg = str(e)
        chk("越界被拦", True)
        chk("报错提到「额外目录」", "额外目录" in msg, msg[:60])
        chk("报错点明完全档不含路径", "完全" in msg)

    print("— 加了额外目录就认 —")
    tools.configure(cfg_for(work, [desk]))
    chk("能解析到目标", tools.resolve(str(desk / "note.txt"))
        == (desk / "note.txt").resolve())
    out = tools.call("read_file", {"path": str(desk / "note.txt")})
    chk("真读得到内容", "桌面上的东西" in out, out[:30])
    (desk / "made.txt").write_text("x", encoding="utf-8")
    tools.call("write_file", {"path": str(desk / "made.txt"), "content": "改了"})
    chk("额外目录里也能写", (desk / "made.txt").read_text(encoding="utf-8") == "改了")
    listing = tools.call("list_dir", {"path": str(work)})
    chk("工作目录本身照旧能碰", "文件" in listing or listing.strip() != "", listing[:40])

    print("— 完全档 != 全盘 —")
    tools.configure(cfg_for(work, [], access="full"))
    try:
        tools.resolve(str(desk / "note.txt"))
        chk("完全档不放开路径", False, "竟然解析成功了")
    except PermissionError:
        chk("完全档不放开路径（仍要文件里点名）", True)
    chk("完全档的提示说清了边界",
        "能不能做" in treg.ACCESS_HINTS["full"],
        treg.ACCESS_HINTS["full"][:40])

    print("— 设置界面 —")
    app = QApplication.instance() or QApplication([])  # noqa: F841
    internal = config.DATA_DIR / "downloads"
    dlg = S.SettingsDialog(cfg_for(work, [desk, internal]))
    txt = dlg.roots.toPlainText()
    lines = [ln for ln in txt.splitlines() if ln.strip()]
    chk("第一行是主目录", lines and lines[0] == str(work), lines[:1])
    chk("界面显示额外放的目录", str(desk) in txt, txt)
    chk("界面不摆内部下载夹", "downloads" not in txt, txt)
    chk("work_dir() 取第一行", dlg.work_dir() == str(work), dlg.work_dir())

    # 加一行（模拟「加目录…」追加后的结果）→ 空行空格都该被清干净
    dlg.roots.setPlainText(f"{work}\n\n   {desk}   \n{tmp / 'X'}")
    got = dlg.extra_roots()
    chk("额外目录不含主目录", str(work) not in got, got)
    chk("保存时去空行去空格", got[:2] == [str(desk), str(tmp / "X")], got[:2])
    chk("去重", len(got) == len(set(got)), got)
    chk("内部下载夹不丢",
        any(S._is_download_dir(x) for x in got) or not internal.exists(), got)

    # 换主目录：第一行换掉，后面的行不动
    dlg2 = S.SettingsDialog(cfg_for(work, [desk]))
    dlg2.roots.setPlainText(f"{tmp / 'X'}\n{desk}")
    chk("换主目录后 work_dir 跟着走", dlg2.work_dir() == str(tmp / "X"),
        dlg2.work_dir())
    chk("原有额外目录没被冲掉", str(desk) in dlg2.extra_roots(), dlg2.extra_roots())

    vals = dlg.values()
    chk("values() 带回 work_dir", vals.get("work_dir") == str(work), vals.get("work_dir"))
    chk("values() 带回 extra_roots", vals.get("extra_roots") == got, vals.get("extra_roots"))

    print("— 不点名就不该多给 —")
    d3 = S.SettingsDialog(cfg_for(work))
    chk("默认就是不额外放行",
        [x for x in d3.extra_roots() if not S._is_download_dir(x)] == [],
        d3.extra_roots())
    chk("第一行也不会莫名变成额外目录", str(work) not in d3.extra_roots(), d3.extra_roots())

    print("— 路径里的环境变量能展开 —")
    os.environ["TEST_XROOT"] = str(desk)
    tools.configure(cfg_for(work, ["%TEST_XROOT%"]))
    chk("额外目录配置里的变量展开",
        any(str(desk) == str(r) for r in treg.EXTRA_ROOTS),
        [str(r) for r in treg.EXTRA_ROOTS])
    chk("传给 resolve 的字面量路径也展开",
        tools.resolve("%TEST_XROOT%\\note.txt") == (desk / "note.txt").resolve())

    print("— 内置本机引擎目录：存在才并进来 —")
    old_local = os.environ.get("LOCALAPPDATA")
    tmp2 = Path(tempfile.mkdtemp(prefix="xlocal-"))
    os.environ["LOCALAPPDATA"] = str(tmp2)
    chk("Strata 目录不存在就不并进来",
        str(tmp2 / "Strata") not in config._builtin_local_roots())
    (tmp2 / "Strata").mkdir()
    chk("存在才并进来",
        str(tmp2 / "Strata") in config._builtin_local_roots())
    chk("壳根目录始终在内", str(config.ROOT) in config._builtin_local_roots())
    old_panel = Path(r"C:\llama.cpp")
    chk("旧 llama.cpp 面板存在才并进来",
        (str(old_panel) in config._builtin_local_roots()) == old_panel.is_dir())
    if old_local is None:
        os.environ.pop("LOCALAPPDATA", None)
    else:
        os.environ["LOCALAPPDATA"] = old_local

    print("— 会话级临时放行：只活在本次进程，不落配置 —")
    tmp3 = Path(tempfile.mkdtemp(prefix="xsession-"))
    sess_dir = tmp3 / "SessionOnly"
    sess_dir.mkdir()
    tools.configure(cfg_for(work))
    treg.SESSION_ROOTS[:] = []          # 清掉别的用例可能留下的临时放行
    ok, msg = treg.grant_root(str(sess_dir))
    chk("会话授权放行成功", ok, msg)
    chk("只进会话临时名单", any(str(sess_dir) == str(r) for r in treg.SESSION_ROOTS))
    chk("没混进长期名单", not any(str(sess_dir) == str(r) for r in treg.EXTRA_ROOTS))
    chk("临时放行后能解析",
        tools.resolve(str(sess_dir / "x.txt")) == (sess_dir / "x.txt").resolve())
    tools.configure(cfg_for(work))      # 模拟换模型/切档重载，会话放行不该被冲掉
    chk("重载后会话放行仍在",
        any(str(sess_dir) == str(r) for r in treg.SESSION_ROOTS))
    ok2, msg2 = treg.revoke_root(str(sess_dir))
    chk("revoke 撤掉会话放行", ok2, msg2)
    chk("会话名单清空", len(treg.SESSION_ROOTS) == 0)

    print(f"\n额外目录测试 {sum(checks)}/{len(checks)}:",
          "通过" if all(checks) else "失败")
    return 0 if all(checks) else 1


if __name__ == "__main__":
    sys.exit(main())
