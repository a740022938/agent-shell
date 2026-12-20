"""桌面操作（认界面）的回归测试。

分两段：
  1-5 纯逻辑：按键解析、坐标换算、越界拦截、参数校验、窗口过滤——不需要动真屏幕
  6-7 真机：剪贴板和记事本端到端，跑完自己清理

跑法：venv\\Scripts\\python.exe tests\\test_desktop.py
"""
from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core import attach, desktop                        # noqa: E402
from core.tools.builtin import desktop as dtools        # noqa: E402

# 截图 / 存图的测试要改道：不改的话每跑一次就往 data\attachments 落几张哈希命名的孤儿。
attach.DIR = tempfile.mkdtemp(prefix="attach-test-")   # 别往用户附件库里存图


def main() -> int:
    passed = failed = 0

    def check(name, cond, detail=""):
        nonlocal passed, failed
        if cond:
            passed += 1
            print(f"  ok   {name}")
        else:
            failed += 1
            print(f"  FAIL {name}  {detail}")

    print("== 1. 按键解析 ==")
    check("ctrl → 0x11", desktop._vk_for("ctrl") == 0x11, desktop._vk_for("ctrl"))
    check("大小写都认", desktop._vk_for("CTRL") == desktop._vk_for("ctrl"))
    check("单字母 a → 'A'", desktop._vk_for("a") == 0x41, desktop._vk_for("a"))
    check("F5 → 0x74", desktop._vk_for("f5") == 0x74, desktop._vk_for("f5"))
    check("方向键", desktop._vk_for("left") == 0x25 and desktop._vk_for("down") == 0x28)
    check("乱写返回 None", desktop._vk_for("乱写") is None)

    ok, detail = desktop.press("")
    check("空组合键不静默", (not ok) and "没给按键" in detail, (ok, detail))
    ok, detail = desktop.press("乱写+ctrl")
    check("不认识的键点名报错", (not ok) and "不认识" in detail, (ok, detail))

    print("== 2. 屏幕与坐标 ==")
    vx, vy, vw, vh = desktop.virtual_screen()
    check("虚拟屏幕是正数", vw > 0 and vh > 0, (vx, vy, vw, vh))
    check("至少 800 宽（不像瞎报）", vw >= 800, vw)

    old = dict(dtools._origin)
    try:
        dtools._origin.update({"x": 100, "y": 50})
        check("坐标加原点偏移", dtools._abs(10, 20) == (110, 70), dtools._abs(10, 20))
        dtools._origin.update({"x": 0, "y": 0})
        check("单屏偏移为 0", dtools._abs(10, 20) == (10, 20))
    finally:
        dtools._origin.update(old)

    print("== 3. 参数校验（不该真动鼠标）==")
    out = dtools.mouse_act("click", 99999, 10)
    check("越界拦下来", "跑出屏幕" in out, out)
    dtools._origin.update({"x": 0, "y": 0})
    out = dtools.mouse_act("swat", 10, 10)
    check("不认识的动作列清单", "不认识的动作" in out and "drag" in out, out)
    out = dtools.key_input("type", "")
    check("type 没给文字", "没给 text" in out, out)
    out = dtools.key_input("key", keys="乱写")
    check("key 按键报错透传", "不认识" in out, out)
    out = dtools.key_input("jump")
    check("不认识的 action", "不认识" in out, out)

    print("== 4. 窗口 ==")
    out = dtools.list_windows(limit=10)
    check("列窗口有表头", out.startswith("[共 ") or "没有可见" in out, out[:60])
    out = dtools.focus_window("这个窗口肯定不存在xyzzy")
    check("找不到时给出现有窗口", "没找到" in out and ("现在开着的是" in out), out[:120])
    check("输入法宿主窗被跳过", any("Text Input" in t for t in desktop._SKIP_TITLES),
          desktop._SKIP_TITLES)

    print("== 5. 截屏 ==")
    out = dtools.screen_shot("")
    check("全屏截图成功", "[全屏截图" in out, out[:80])
    check("带附件标记", "[[attach:att://" in out, out[-60:])
    check("说明了坐标怎么给", "图上的坐标直接用" in out)
    aid = out.split("att://")[1].split("]]")[0] if "att://" in out else ""
    p = attach.path_of(aid) if hasattr(attach, "path_of") else None
    if p is None:                                  # 不同版本接口名不一样，退一步找
        cand = list((ROOT / "data" / "attach").rglob(f"{aid}*")) if aid else []
        p = cand[0] if cand else None
    check("附件文件真的落地了", bool(p) and Path(p).exists(), f"aid={aid} path={p}")

    print("== 6. 剪贴板往返 ==")
    try:
        saved = desktop.clipboard_get()
    except Exception:                              # noqa: BLE001
        saved = None
    check("写剪贴板成功", desktop.clipboard_set("回归-abc-123") is True)
    back = desktop.clipboard_get()
    check("读回来一致", back == "回归-abc-123", repr(back))
    out = dtools.read_clipboard()
    check("工具读剪贴板带字数", "回归-abc-123" in out and "10 字" in out, out[:100])
    if saved is not None:                          # 用完把人家原来的内容还回去
        desktop.clipboard_set(saved)

    print("== 7. 真机端到端（记事本）==")
    proc = subprocess.Popen(["notepad.exe"])
    try:
        time.sleep(2.6)
        d = desktop.find_window("记事本")
        check("找到记事本窗口", bool(d), d)
        if d:
            check("能切到前台", desktop.focus(d["hwnd"]) is True)
            time.sleep(0.7)
            sent, total = desktop.type_text("回归ABC123")
            check("打字事件全发出", sent == total and total > 0, (sent, total))
            time.sleep(0.4)
            desktop.press("ctrl+a")
            time.sleep(0.2)
            desktop.press("ctrl+c")
            time.sleep(0.5)
            got = desktop.clipboard_get()
            check("复制出来就是刚打的", got == "回归ABC123", repr(got))
            out = dtools.key_input("key", keys="ctrl+w")
            check("ctrl+w 关掉不报错", "已按" in out, out)
    finally:
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            subprocess.run(["taskkill", "/F", "/PID", str(proc.pid)],
                           capture_output=True, timeout=10)

    print(f"\n{passed} 通过 / {failed} 失败")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
