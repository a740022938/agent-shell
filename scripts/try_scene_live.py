"""真机验证：按场景挂工具之后，桌面活还干得成吗？

对照两次，同一句话、同一个真窗口：
  A 场景档（tools.scene 缺省开）：只挂这一活要的组；
  B 老路（scene=false）：每轮挂满基础十组。

判据八条，全硬：
  1. A 认出了「桌面操作」，挂的就是 desktop + ui + 三组底座；
  2. A 下发的工具件数明显少于 B（省下来的就是模型的注意力）；
  3. A 照样把字真打进输入框（省工具不能省掉活）；
  4. A 的步数别跑飞（容许 2 步）；「看」了几次只记录——单轮看次数同样是模型运气；
  5. 两次都没撞上「工具不存在 / 调不动」这类错。

样本现造：ctypes 开窗（venv 里没有 Tcl，tkinter 起不来），中间一个白底输入框；
窗口要活在消息循环里才吃得到键盘，所以模型跑子线程、主线程抽消息。
"""
import ctypes
import sys
import threading
import time
from ctypes import wintypes
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import config, events, presets, tools  # noqa: E402
from core.agent import Agent  # noqa: E402
from core.session import Session  # noqa: E402
from core.tools import registry as treg  # noqa: E402

WANT = "场景档也打得进"
checks = []


def chk(name, ok, detail=""):
    checks.append(bool(ok))
    print(("  ok  " if ok else "  NG  ") + name + (f"   [{detail}]" if detail else ""))


def main():
    cfg = config.load()
    tools.configure(cfg)
    tools.load_builtin()
    cfg_scene = cfg
    cfg_old = {**cfg, "tools": {**(cfg.get("tools") or {}), "scene": False}}

    u = ctypes.windll.user32
    u.CreateWindowExW.restype = wintypes.HWND
    u.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR,
                                  wintypes.DWORD, ctypes.c_int, ctypes.c_int,
                                  ctypes.c_int, ctypes.c_int, wintypes.HWND, wintypes.HMENU,
                                  wintypes.HINSTANCE, wintypes.LPVOID]
    u.SendMessageW.restype = ctypes.c_ssize_t
    WS_OVERLAPPEDWINDOW, WS_VISIBLE = 0x00CF0000, 0x10000000
    WS_CHILD, WS_BORDER, WS_TABSTOP = 0x40000000, 0x00800000, 0x00010000
    WM_GETTEXT, WM_GETTEXTLENGTH = 0x000D, 0x000E

    win = u.CreateWindowExW(0, "STATIC", "场景实机窗", WS_OVERLAPPEDWINDOW | WS_VISIBLE,
                            260, 320, 520, 260, None, None, None, None)
    box = u.CreateWindowExW(0, "EDIT", "", WS_CHILD | WS_VISIBLE | WS_BORDER | WS_TABSTOP,
                            30, 110, 450, 34, win, None, None, None)
    u.SetWindowTextW(win, "场景实机窗")
    u.SetFocus(box)

    def box_text() -> str:
        n = u.SendMessageW(box, WM_GETTEXTLENGTH, 0, 0)
        buf = ctypes.create_unicode_buffer(int(n) + 8)
        u.SendMessageW(box, WM_GETTEXT, len(buf), ctypes.byref(buf))
        return buf.value

    task = (f"屏幕上有个窗口叫「场景实机窗」，窗口里有一个白色输入框。"
            f"用 desk_step 把这句话打进那个输入框：{WANT}。打完后把输入框里的内容念给我听。")
    text_of_task = f"屏幕上那个窗口，用 desk_step 把这句话打进输入框：{WANT}"

    def run_once(use_cfg, label):
        u.SetWindowTextW(box, "")
        calls, answer, notes = [], [], []

        seen_groups = []

        def emit(ev):
            t = ev.get("type")
            if t == events.TOOL_CALL:
                calls.append(ev.get("name"))
                if not seen_groups:                  # 收工时会清空，趁第一次调用记下来
                    seen_groups.extend(sorted(treg.active() or []))
            elif t == events.DELTA:
                answer.append(ev.get("text") or "")
            elif t == events.NOTE:
                notes.append(ev.get("text") or "")
            elif t == events.ERROR:
                print("  模型报错:", ev.get("message"))

        sess = Session()
        sess.messages.append({"role": "user", "content": task})
        res = {}

        def run():
            t0 = time.time()
            try:
                Agent(use_cfg, emit, sess).run()
            finally:
                res["cost"] = time.time() - t0

        th = threading.Thread(target=run, daemon=True)
        th.start()
        msg = wintypes.MSG()
        deadline = time.time() + 300
        while th.is_alive() and time.time() < deadline:
            while u.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):
                u.TranslateMessage(ctypes.byref(msg))
                u.DispatchMessageW(ctypes.byref(msg))
            time.sleep(0.02)
        th.join(timeout=10)

        out = {
            "label": label,
            "steps": len(calls),
            "calls": calls,
            "cost": res.get("cost", 0.0),
            "text": "".join(answer),
            "got": box_text().strip(),
            "groups": list(seen_groups),
            "tools": None,
            "notes": notes,
        }
        return out

    # 先只算「挂了几件」：真跑之前把这一轮的组摊开来看
    groups0, names0 = presets.pick(text_of_task, cfg_scene)
    treg.set_active(groups0)
    n_scene = len(treg.schemas())
    treg.set_active(config.lazy_groups(cfg_scene))
    n_base = len(treg.schemas())
    treg.set_active(None)
    n_all = len(treg.schemas())
    print(f"认场景：{presets.explain(text_of_task, cfg_scene)}")
    print(f"下发件数：场景 {n_scene} / 基础 {n_base} / 全量 {n_all}")

    print("\n— A 场景档（真的跑一遍）—")
    a = run_once(cfg_scene, "场景档")
    a["tools"] = n_scene
    print(f"  用时 {a['cost']:.1f}s，调了 {a['steps']} 次：{a['calls']}")
    print(f"  输入框里现在是：{a['got']!r}")

    print("\n— B 老路：每轮挂基础十组 —")
    b = run_once(cfg_old, "老路")
    b["tools"] = n_base
    print(f"  用时 {b['cost']:.1f}s，调了 {b['steps']} 次：{b['calls']}")
    print(f"  输入框里现在是：{b['got']!r}")

    print("\n— 判据 —")
    chk("A 认出「桌面操作」并挂上 desktop/ui",
        "桌面操作" in names0 and {"desktop", "ui"} <= set(a["groups"]), a["groups"])
    chk("A 只挂了底座 + 这两组（没有 fs/code 陪跑）",
        not ({"fs", "code", "job", "flow"} & set(a["groups"])), a["groups"])
    chk(f"A 下发 {n_scene} 件，明显少于老路 {n_base} 件", n_scene * 10 <= n_base * 7,
        f"{n_scene} vs {n_base}")
    chk("A 真用了 desk_step", "desk_step" in a["calls"], a["calls"])
    # 允许它顺手多打一个句号——那是模型的手抖，不是机制的问题
    chk("A 字真落进了输入框", WANT in a["got"], a["got"])
    # 步数别卡死：同一句话模型每次走的步数本来就会抖（实测 4~14），
    # 拿「A ≤ B」当硬判据等于在测模型的运气。改看两件真的说了算的事：
    # ① 步数别明显跑飞（容许 2 步）；② 「看」的次数——它想看几眼，才是机制管不管用的证据。
    look = {"screen_shot", "ui_tree", "ui_read", "ui_value", "read_clipboard", "uia"}
    look_a = sum(1 for n in a["calls"] if n in look)
    look_b = sum(1 for n in b["calls"] if n in look)
    chk(f"A 步数没跑飞（容许比老路多 2 步；B={b['steps']}）",
        a["steps"] <= b["steps"] + 2, f"{a['steps']} vs {b['steps']}")
    # 「看」的次数和步数一样是模型运气：单轮里 B 只看 1 次、A 看 2 次太正常了（快模型一轮就 5~8 步）。
    # 这条只记录，不当判据——判据留在"省下多少件工具"和"活干成没干成"这两件实打实的事上。
    print(f"（观察）看次数 A {look_a} 次 / B {look_b} 次；"
          f"步数 A {a['steps']} / B {b['steps']}")
    chk("A 没因为缺组而调不动", not any("不存在" in n or "没有这个工具" in n for n in a["notes"]),
        a["notes"][:2])
    chk("B 老路也照样干成（对照组有效）", WANT in b["got"], b["got"])

    print(f"\n场景档对比 {sum(checks)}/{len(checks)}:",
          "通过" if all(checks) else "失败",
          f"· 省下 {n_base - n_scene} 件工具 / 步数 {a['steps']} vs {b['steps']}")
    try:
        u.DestroyWindow(win)
    except Exception:                        # noqa: BLE001
        pass
    return 0 if all(checks) else 1


if __name__ == "__main__":
    sys.exit(main())
