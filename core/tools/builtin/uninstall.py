"""卸软件工具：跑卸载器，跑完**清点残留**，能清的（空壳）替人清掉。

和 install_app 的分界：install_app 是「装完证明它在」，uninstall_app 是「卸完证明它没了」。
两者都必须有验收那一半——只跑卸载器、只看退出码，等于把「它说自己卸了」当「真卸干净了」。
真机上就见过：卸载器退出码 0、目录也没了，注册表里还留着两个空壳子键，
下次装同一个版本，安装器看见它们照样当成「已安装」。
"""
from __future__ import annotations

import time
from pathlib import Path

from ... import uninstall
from ..registry import tool


@tool(
    "uninstall_app",
    "卸一个软件：跑它的卸载器，跑完查一遍「该没的是不是真没了」，再清点残留。"
    "path 给安装包（.msi 走 msiexec /x）或软件目录里的 unins000.exe / uninstall.exe。"
    "**没有卸载器就干脆别给 path**（绿色软件、卸载器被删了、安装器只解压不登记，"
    "真机上 Python 3.11.9 就这样）：这时只按 own 指的位置清残留，不跑任何命令。"
    "**一定要给 verify**（file:/reg:/cmd:，期待结果是「都不存在了」），不然只知道卸载器自己说它卸了。"
    "watch 给「卸完该变空的地方」（注册表键、目录），它会在卸前卸后各拍一次快照，"
    "把只剩空壳的挑出来；own 给「这次卸的是哪一块」，**清只清 own 里面的**，"
    "不给 own 就不清（watch 的父键里可能还躺着别人，真机上就是这么误删过）。"
    "clean=true 才真删，而且只删空壳、只动 HKCU；删注册表前**先导出 .reg 备份**，"
    "备份不成功就不删（备份在 data\\regbackups\\，后悔了一句 reg import 就回来）。",
    {
        "type": "object",
        "properties": {
            "path": {"type": "string",
                     "description": "卸载器或安装包路径：.msi、unins000.exe、uninstall.exe。"
                                    "**找不到卸载器就别填**，只清残留时留空即可"},
            "silent": {"type": "string",
                       "description": "静默参数。不给就按文件名猜（unins*.exe → /VERYSILENT，"
                                      "uninstall*.exe → /S）；.msi 默认 /qn /norestart"},
            "verify": {"type": "string",
                       "description": "卸完核什么，一行一条，**全部要「不存在」**："
                                      "file:C:\\Program Files\\某软件（整个目录没了）/ "
                                      "reg:HKCU\\Software\\某软件 / cmd:某命令 --version（跑不起来了）"},
            "watch": {"type": "string",
                      "description": "卸前卸后各拍一次快照的地方，用来找空壳："
                                     "reg:HKCU\\Software\\Python 或 file:D:\\某目录。"
                                     "不给就用 verify 里那些"},
            "own": {"type": "string",
                    "description": "**这次卸的是哪一块**（清空的边界）："
                                   "reg:HKCU\\Software\\某软件 或 file:D:\\某目录。"
                                   "clean=true 时只清落在 own 里的空壳；不给 own 就一个都不清"},
            "clean": {"type": "boolean",
                      "description": "把查出来的空壳真删掉（只删「一条值都没有」的键和"
                                     "「一个文件都没有」的目录，且只动 HKCU）。默认 false 只报告"},
            "timeout": {"type": "integer", "description": "最多等多久（秒），默认 300"},
            "title": {"type": "string", "description": "任务名，默认「卸 某卸载器」"},
        },
        "required": [],
    },
    group="shell",
    mode="exec",
    timeout=300,
)
def uninstall_app(path: str = "", silent: str = "", verify: str = "",
                  watch: str = "", own: str = "", clean: bool = False,
                  timeout: int = 300, title: str = "") -> str:
    raw = str(path or "").strip().strip('"')
    verify = (verify or "").strip()
    watch_items = uninstall.split_items(watch or verify)
    own_items = uninstall.split_items(own)

    # HKLM 是整台机器的：这里一条都不动，**而且要在开头就说清**。
    # 真机验过（data\tmp\probe_hklm.py）：`delete_reg` 对 HKLM 是直接拒、连备份都不做，
    # 但工具层原来闷着往下走，最后反向验收还给那个键贴了个 ✅「注册表清了」——
    # 那键压根不存在，等于替用户认领了一件没干的事。所以：先点名，再从验收里摘出去。
    def _locked(items: list) -> list:
        seen, out = set(), []
        for it in items:
            p = str(it).strip()
            if not p.lower().startswith("reg:"):
                continue
            key = p.split(":", 1)[1].strip()
            if key and not uninstall.is_user_scope(key) and key not in seen:
                seen.add(key)
                out.append(key)
        return out

    locked = _locked(own_items + watch_items)
    locked_verify = _locked(uninstall.split_items(verify))

    dst = None
    cmd, note, code, out, seconds = "", "", None, "", 0.0
    if raw:
        dst = Path(raw).expanduser()
        try:
            cmd, note = uninstall.build(str(dst), silent=silent)
        except uninstall.UninstallError as e:
            return str(e)
        t0 = time.time()
        before = uninstall.snapshot(watch_items) if watch_items else {}
        code, out = uninstall._run(cmd, timeout=max(30, int(timeout or 300)))
        seconds = round(time.time() - t0, 1)
        after = uninstall.snapshot(watch_items) if watch_items else {}
        lines = [f"卸完了：{dst.name}（退出码 {code} · {uninstall.explain(code)} · {seconds} 秒）",
                 f"命令：{cmd}"]
    else:
        if not own_items:
            return ("没给 path（那就没有卸载器可跑），也没给 own（要清哪里）——我什么也没做。\n"
                    "要清残留就这样给：own=reg:HKCU\\Software\\某软件（可多行）、clean=true。")
        before, after = {}, uninstall.snapshot(own_items)
        lines = ["没跑卸载器（你没给 path）：只按 own 指的位置清残留，"
                 "命令没执行——绿色软件、卸载器已经没了的时候走这条。"]
    if note:
        lines.append(f"说明：{note}")
    if locked:
        lines.append("先说清：这些在 HKLM 下（整台机器的，要管理员），我一条都不动、也不备份——")
        lines += [f"  · {p}" for p in locked]
        lines.append("  只有你自己以管理员身份手动处理，这里的报告不包括它们。")
    tail = "\n".join([ln for ln in out.strip().splitlines() if ln.strip()][-12:])
    if tail:
        lines += ["卸载器自己说的最后几行：", tail]

    # ------------------------------------------------ 查不到的位置（watch 写错了？）
    blind = [e for e, a in (before or {}).items()
             if a.get("exists") is False
             and (after.get(e) or {}).get("exists") is False
             and a.get("kind") in ("reg", "file")]
    if blind:
        lines += ["", "—— 查不到的位置 ——"]
        for e in blind:
            lines.append(f"  ? {e} —— 卸前卸后都没查到。要么这地方本来就不存在，"
                         "要么 watch 写错了（键名/路径写错一个字母就查不到）。"
                         "这一条我没法替你判断，别把它当成「干净」。")
        lines.append("（真机踩过：watch 里写了个字面 `\\n` 而不是换行，"
                     "整个位置就查不到，界面显示「没有空壳」——那是假干净）")

    # ------------------------------------------------ 残留清点：还剩什么壳
    if raw:
        shells = uninstall.hollow(before, after) if watch_items else []
    else:
        shells = uninstall.residue(after)          # 没卸载器：只有「现在」可比
    mine: list = []
    cleaned = True                       # 清的时候有没有全清成功
    if shells:
        others = []
        for s in shells:
            (mine if uninstall.in_scope(s["path"], s["kind"], own_items) else others).append(s)
        head = (f"—— 残留清点：{len(shells)} 处空壳，其中 {len(mine)} 处属于这次卸载 ——" if raw
                else f"—— 残留清点：{len(shells)} 处空壳（按 own 指的位置查的）——")
        lines += ["", head]
        for s in shells:
            who = "这次卸载" if any(s is m for m in mine) else "别人的（不动）"
            lines.append(f"  • [{who}] {'注册表' if s['kind'] == 'reg' else '目录'} {s['path']}")
            have = s.get("before_values") or s.get("before_files") or 0
            lines.append(f"    {s['note']}（{'卸之前' if raw else '现在'}有 {have} 项）")
        if others:
            lines.append("上面标「别人的」那些落在 watch 范围内、但不属于这次卸载——"
                         "它们可能对应还装着的软件（版本号这类值本来就不指向任何文件），"
                         "所以**一个都不碰**。")
        if clean and not own_items:
            lines.append("clean 开了但没给 own，**一个都没清**：watch 的父键里可能还躺着别的软件，"
                         "我只清你指名的那一块。要清就加 own=reg:HKCU\\Software\\某软件")
        elif clean and mine:
            lines.append("清（只清 own 里的空壳、只动 HKCU；删之前先备份）：")
            gone_dirs = []
            for s in mine:
                if s["kind"] == "reg":
                    done, why = uninstall.delete_reg(s["path"])
                else:
                    done, why = uninstall.rmdir_tree(s["path"])
                    if done:
                        gone_dirs.append(s["path"])
                lines.append(("  ✔ " if done else "  ✘ ") + why)
                cleaned = cleaned and done
            note = uninstall.note_removed_dirs(gone_dirs)
            if note:
                lines.append("  " + note)
        elif clean and not mine:
            lines.append("own 里没有空壳，不用清。")
        elif not clean:
            lines.append("（clean 没开，这些都没动。要清就把 clean 设成 true 并给 own——"
                         "我只删 own 里「一条值都没有」或「值全指向已不在的文件」的键，"
                         "以及「一个文件都没有」的目录，也只动 HKCU 不动 HKLM）")
    elif watch_items:
        lines += ["", "—— 残留清点 ——", "没有空壳：watched 的那些位置要么整块没了，要么里面还有东西（那就不是残留）。"]
    else:
        lines += ["", "—— 残留清点 ——",
                  "没给 watch，没查空壳。下次可以给 reg:HKCU\\Software\\某软件 或 "
                  "file:D:\\某目录，我卸前卸后各拍一次快照比给你看。"]

    # ------------------------------------------------ 反向验收：该没的真没了？
    # 放在清理**之后**：清残留也算「卸」的一部分，要验的是最终状态。
    # （以前验在清理前面，报告里写着「❌ 还有东西在」而东西其实刚被清掉了——
    #   真机上模型自己都发现了这一点，还专门回头复查了一遍）
    # HKLM 那几条从验收里摘出去：不归我动，也就没资格替它说「没了」
    kept = [it for it in uninstall.split_items(verify)
            if not (str(it).lower().startswith("reg:")
                    and not uninstall.is_user_scope(str(it).split(":", 1)[1].strip()))]
    lines += ["", "—— 反向验收（清理之后看最终状态） ——"]
    if kept:
        ok, msg = uninstall.check_gone("\n".join(kept))
        lines.append(("✅ " if ok else "❌ ") + msg)
    else:
        ok = False
        msg = ""
        lines.append("（跳过：给的 verify 全在 HKLM 下，我不动它，也就不替它说「没了」）")
    lines += [f"  未处理：{p}（HKLM，得你自己以管理员身份看）" for p in locked_verify]
    if locked_verify and not kept:
        lines.append("")
        head = ("结论：这次没跑卸载器" if code is None
                else f"结论：卸载器跑完了（退出码 {code}）")
        lines.append(head + "，但你要验的全在 HKLM 下——"
                     "那几处我没碰、也验不了，别把这句当成「已清理」。")
        return "\n".join(lines)
    if not verify:
        lines.append("提醒：没给 verify，我只能转述卸载器自己的退出码，没法证明真卸干净了。"
                     "下次带上 file: / reg: 里的一条（写「应该没了」的那个位置）。")

    # ------------------------------------------------ 收尾结论（不许含糊）
    lines.append("")
    wiped = bool(clean and mine and cleaned)
    if not raw:
        if wiped:
            lines.append("结论：残留清掉了（没跑卸载器，只按 own 指的位置清；删之前都导了备份）。")
        elif ok or not shells:
            lines.append("结论：该清的位置查过了，没有需要动的东西。")
        else:
            lines.append("结论：还有壳没清（clean 没开，或者它不在 own 里）——见上面的清点。")
        return "\n".join(lines)
    if code in (0, 1605, 1614) and (ok or wiped):
        took = "（own 里的空壳已清）" if wiped else ""
        if not ok and wiped:
            lines.append("结论：卸载器自己没清干净，但**它留下的那些空壳我已经清掉了**，"
                         "现在这个软件算是彻底没了。" + took)
        else:
            lines.append("结论：卸干净了。" + took)
    elif code in (0, 1605, 1614) and not ok:
        lines.append("结论：卸载器说自己卸了，但**还有东西在**（见上面的反向验收）——"
                     "别报成功，把还在的那几样说清楚，或者换个卸载器路径再试一次。"
                     + ("（这次没能清掉：own 没给，或者要清的东西不在 own 里）"
                        if not wiped else ""))
    else:
        lines.append(f"结论：卸载没成功（{uninstall.explain(code)}）。"
                     "软件可能还开着占着文件，先关掉再试；也可能是这个卸载器不认这些参数。")
    return "\n".join(lines)
