"""收尾自检：它说"做完了"，得拿得出证据。

「撞墙换手」管的是过程中不放弃；这里管结果不许说谎。
小模型最常见的假账不是编工具输出，而是**没核实就宣布完成**：
写文件写到了别的路径、写了一半、被覆盖、或者压根没写。

分工：
    能手核的（落盘类）→ 真的开局核：文件在不在、内容对不对、多少字
    手核不了的（run_shell / run_python 干了什么）→ 明说"没核"，不假装核过

只在**它准备收尾**时跑一次，不打扰正常干活。
"""

from pathlib import Path

# 核不过时，最多把它叫回来补几次（每次都要花一步）
RETRY = 2

# 只核这几类"落了盘、且参数里能推出预期结果"的工具。
# 别的工具（run_shell / run_python / fs_batch / zip_extract）效果不透明，一律记为"没核"。
VERIFIABLE = ("write_file", "restore_file", "edit_file", "doc_write", "doc_patch", "zip_pack",
              "convert_media", "pdf_patch", "image_ops", "chart_make",
              "ppt_write", "ppt_patch")

# 改跨会话记忆的这几个：也落盘（data/memory.md），但不是"写一段我指定的内容"，
# 得换一种核法——remember/forget 的参数里就带着那句话，直接去文件里找它还在不在。
# 真机撞过的假账：一轮只删了一条记忆、别的什么都没干，账本空着，
# 回答里一句「已删除」就被判成"空口说完成"，白叫回来补两步还留了个"自检没过"。
MEMORY_TOOLS = ("remember", "forget")

# 桌面动作：改了屏幕、不留文件。核不了「点对没点对」，但**必须记一笔**——
# 否则账本空着，收尾会把「接管电脑干完了」判成"这一轮没调过工具"，白叫回来补一遍。
DESK_TOOLS = ("desk_step", "click_text", "mouse_act", "key_input", "ui_click", "ui_type",
              "ui_value", "flow_run", "flow_batch", "write_clipboard")

# 太大的文件不逐字比，只核存在和规模（避免把几 MB 读进内存）
BIG = 512 * 1024

# 完成态断言：这些词一出现，就是在说"我做了"
CLAIM_WORDS = ("已完成", "已创建", "已保存", "已写入", "已新建", "已生成",
               "写好了", "建好了", "改好了", "删掉了", "已经写好", "已经建好",
               "文件已", "已放",
               # 合并 / 汇总 / 落盘这一类：把几份东西并成一份新文件，照样是落盘动作
               "已落盘", "落盘了", "已合并", "合并好了", "已汇总", "汇总好了",
               "已整理成", "整理好了",
               # 装软件 / 下载 / 跑命令这一类：它们最容易"嘴上装好了，盘上什么都没有"。
               # 真机遇过：模型一次工具都没调，直接答「✅ 安装完成，验收通过，版本 3.13.7」，
               # 而 D:\agent-work\dl 整个目录都不存在。词表漏了这几个，假账检测就成了摆设。
               "安装完成", "安装好了", "装好了", "已安装", "已装好", "已经装好",
               "装到", "安装成功", "验收通过",
               "下载完成", "下载好了", "已下载", "下好了", "已经下好",
               "运行成功", "跑通了", "已经跑通", "执行成功",
               "卸载完成", "已卸载", "删干净了", "已删除", "已装到")
# 只说"完成"还不够，得同时提到文件后缀才算断言（免得误伤闲聊）
SUFFIX_HINT = (".txt", ".md", ".json", ".csv", ".py", ".docx", ".xlsx",
               ".pdf", ".png", ".jpg", ".log", ".html", ".ini")

# 不带后缀也能算断言的那几条（装/下/跑/删：本来就不一定提文件后缀）
STRONG = ("安装完成", "安装好了", "装好了", "已安装", "已装好", "已经装好",
          "装到", "安装成功", "验收通过",
          "下载完成", "下载好了", "已下载", "下好了", "已经下好",
          "运行成功", "跑通了", "已经跑通", "执行成功",
          "卸载完成", "已卸载", "删干净了", "已删除", "已装到")

# 用户这条消息是不是在"让干活"，而不是在"问怎么做"
ASK_VERBS = ("下载", "安装", "卸载", "装到", "装一个", "装上", "运行", "跑一下", "跑一遍",
             "执行", "删掉", "删除", "清理", "改写", "改成", "修改", "创建", "新建",
             "复制", "拷贝", "移动", "解压", "压缩", "重命名", "帮我干", "帮我做",
             "合并", "汇总", "写成", "整理成", "写一份", "整理一份")
# 疑问句不算命令：问"怎么装"的人要的是说明，不是让你去装
ASK_ASKING = ("怎么", "如何", "为什么", "是否", "能不能", "可不可以", "吗", "?", "？")


def claims_done(text: str) -> bool:
    """这句话是不是在声称"我做完了一件落盘的事"。"""
    t = (text or "")
    if not t:
        return False
    if any(w in t for w in STRONG):
        return True
    if any(w in t for w in CLAIM_WORDS):
        return True
    low = t.lower()
    return ("完成" in t) and ("文件" in t) and any(s in low for s in SUFFIX_HINT)


def asked_to_act(text: str) -> bool:
    """这句话是不是在让助手动手，而不是在问怎么做。

    这条比词表更根本：它不看你回答里怎么措辞，只看「人让你干活，你一件没干」。
    """
    t = (text or "").strip()
    if not t:
        return False
    if any(w in t for w in ASK_ASKING):
        return False
    return any(v in t for v in ASK_VERBS)


def note(artifacts: list, name: str, args: dict) -> None:
    """记下一个成功的调用，等收尾时核。认不出来的工具直接忽略。"""
    if name in MEMORY_TOOLS:
        txt = (args.get("text") or "").strip()
        if txt:                             # 记下这句原文，收尾时去 memory.md 里找
            artifacts.append({"tool": name, "memory": txt})
        return
    if name == "tidy_memory":
        # 合并/淘汰的结果没法从参数推出来，只能记"动过记忆"，明说没核
        artifacts.append({"tool": name, "opaque": True, "kind": "memory"})
        return
    if name in DESK_TOOLS:
        # 桌面动作：改了屏幕，不留产物。不记这一笔，收尾会把「接管电脑干完了」
        # 当成"这轮没调过工具"，白叫回来补一遍（真机上真误伤过一整轮）。
        artifacts.append({"tool": name, "opaque": True, "kind": "desk"})
        return
    if name.startswith("mcp__"):
        # 插头动作（mcp__<server>__<tool>）：活干在别人的系统里，本机盘上没有产物可核，
        # 但必须记账——不然啤酒插头真建好了配方草稿，自检还判它"一次工具都没调"
        # （2026-12-26 真机上被误伤过一整轮，回答还被打回重写了两遍）。
        artifacts.append({"tool": name, "opaque": True, "kind": "plug"})
        return
    if name not in VERIFIABLE:
        if name in ("run_shell", "run_python", "fs_batch", "zip_extract"):
            artifacts.append({"tool": name, "path": "", "opaque": True})
        return
    if name == "convert_media":
        # 目标路径写在 out 里。没给 out 时落点是算出来的（源文件旁边 / 加「-压缩」），
        # 这里不去猜——拿源文件当产物核出一个 ✓，比说「没核」糟得多。
        if args.get("out"):
            artifacts.append({"tool": name, "path": args["out"]})
        else:
            artifacts.append({"tool": name, "path": "", "opaque": True})
        return
    if name in ("pdf_patch", "image_ops"):
        # 产物在 out（另存）或原 path（覆盖改）；取得到就核，取不到算没核。
        target = args.get("out") or args.get("path")
        if target:
            artifacts.append({"tool": name, "path": target})
        else:
            artifacts.append({"tool": name, "path": "", "opaque": True})
        return
    if name == "chart_make":
        # 给了 out 才核得到；缺省按标题命名，路径推不出来，算没核。
        if args.get("out"):
            artifacts.append({"tool": name, "path": args["out"]})
        else:
            artifacts.append({"tool": name, "path": "", "opaque": True})
        return
    if not args.get("path"):
        return
    if name == "edit_file":
        # 片段替换能核得比"在不在"更细：新片段该在、旧片段该没了（全改时只核新的在）
        artifacts.append({
            "tool": name,
            "path": args.get("path"),
            "old": args.get("old"),
            "new": args.get("new"),
            "all": bool(args.get("replace_all")),
        })
        return
    artifacts.append({
        "tool": name,
        "path": args.get("path"),
        "content": args.get("content"),
        "batch": args.get("batch"),
    })


def _abs(path: str, work_dir: str) -> Path:
    p = Path(path)
    return p if p.is_absolute() else Path(work_dir) / p


def _squash(s: str) -> str:
    """去掉所有空白再比：同一句话换行/缩进不同，不该算两句话。"""
    return "".join((s or "").split())


def _show(text: str, n: int = 18) -> str:
    """截一段给人看，别切在英文/路径中间。

    真机出过「记忆里已经没有『预设 presets.jso』」——少一个 n 看着像另一个词；
    切得太狠也不行（「本地引擎 …」等于没说），所以给 18 个字再按词回退。
    """
    s = (text or "").strip()
    if len(s) <= n:
        return s
    cut = s[:n]
    if cut[-1:].isascii() and (cut[-1:].isalnum() or cut[-1:] in "._-\\/"):
        while cut and cut[-1:].isascii() and (cut[-1:].isalnum() or cut[-1:] in "._-\\/"):
            cut = cut[:-1]
    cut = cut.rstrip()
    if len(cut) < 6:                     # 回退得太狠，宁可硬切
        cut = s[:n]
    return cut + "…"


def _check_memory(a: dict, lines: list, bad: list) -> None:
    """核一条改记忆的调用：那句话现在还在不在 memory.md 里。

    forget 说删了 → 文件里就不该再有；remember 说记了 → 文件里该有。
    措辞被改过（remember 有时会顺手改写）不算假账，记一笔「没核」就够。
    """
    from . import memory        # 放在函数里：别让 verify 和 memory 在导入期互相牵

    want = _squash(a.get("memory"))
    if not want:
        return
    try:
        body = _squash(memory.PATH.read_text(encoding="utf-8", errors="replace"))
    except OSError:
        body = ""
    show = _show(a["memory"])
    found = want in body

    if a.get("tool") == "forget":
        if found:
            msg = f"记忆里还有「{show}」——它说删了，但这句话仍在 memory.md 里"
            lines.append("✗ " + msg)
            bad.append(msg)
        else:
            lines.append(f"✓ 记忆里已经没有「{show}」")
        return

    if found:
        lines.append(f"✓ 记忆里已记下「{show}」")
    else:
        lines.append(f"? 记忆里没逐字找到「{show}」（可能改了措辞），当没核")


def _first_line(text: str, limit: int = 30) -> str:
    for ln in (text or "").splitlines():
        if ln.strip():
            return ln.strip()[:limit]
    return "（空文件）"


def check(artifacts: list, work_dir: str, answer: str = "", ask: str = "",
          tool_steps: int = 0) -> dict:
    """核一遍这轮的产物。

    answer 是它准备交出去的那段回答。给了就看一眼：**什么都没做却说做完了**
    是最典型的假账（账本空的时候，只核账本等于放行）。
    ask 是用户这一轮的原话。给了还能看出更狠的一种：**人让它干活，它一次工具都没调**
    （连工具输出都没编，直接给结论）。
    tool_steps 是本轮**成功调过**的工具步数：只读查证、远端查询都算"动过手"。
    规则 B 按它判——本轮一步没成才叫"一次工具都没调"；只读查证过就不再误驳。
    注意它**不豁免规则 A**：只读查完嘴上说"已安装完成"，仍是空口说完成。

    返回 {"ok": bool, "lines": [...], "bad": [...], "opaque": int, "brief": str}
        lines  每一项给人看的结论（含证据）
        bad    没通过的那些（给模型看的）
        brief  一句话结论，挂在"结束 · ..."后面
    """
    lines, bad, opaque = [], [], 0
    memo = 0                    # 动了记忆但核不了的步数（tidy_memory）
    desk = 0                    # 桌面动作的步数（改了屏幕，核不了，但得记账）
    plug = 0                    # 插头动作的步数（MCP 干的活落在外面，核不了，但得记账）
    # 同一个文件写了几次，按**最后一次**说（前面的都被后面覆盖了）
    last = {}

    for a in artifacts:
        if a.get("opaque"):
            if a.get("kind") == "memory":
                memo += 1
            elif a.get("kind") == "desk":
                desk += 1
            elif a.get("kind") == "plug":
                plug += 1
            else:
                opaque += 1
            continue
        if a.get("memory"):                 # 改记忆的，去文件里核那句话
            _check_memory(a, lines, bad)
            continue
        path = a.get("path") or ""
        f = _abs(path, work_dir)
        last[str(f).lower()] = (f, a)

    for f, a in last.values():
        if not f.exists():
            msg = f"没找到 {f}（它说写了，但文件不在）"
            lines.append("✗ " + msg)
            bad.append(msg)
            continue

        if f.is_dir():
            msg = f"{f} 是目录，不是文件"
            lines.append("✗ " + msg)
            bad.append(msg)
            continue

        size = f.stat().st_size
        want = a.get("content")

        if a.get("tool") == "convert_media":
            lines.append(f"✓ {f.name} 在（{size} 字节，转出来的）")
            continue

        if a.get("tool") == "edit_file":
            # 片段替换：新片段该在、旧片段该没了。比"在不在"强，比"逐字比"省
            new = a.get("new")
            old = a.get("old")
            if size > BIG:
                lines.append(f"✓ {f.name} 改过（{size} 字节，太大没逐字比）")
                continue
            try:
                got = f.read_text(encoding="utf-8", errors="replace")
            except OSError as e:
                msg = f"{f.name} 读不出来：{e}"
                lines.append("✗ " + msg)
                bad.append(msg)
                continue
            miss_new = isinstance(new, str) and new.strip() and new not in got
            old_left = (not a.get("all")) and isinstance(old, str) and old and old in got
            if miss_new:
                msg = (f"{f.name} 里没有它说改成的「{_show(new, 14)}」"
                       "（改到别处去了，或压根没写成）")
                lines.append("✗ " + msg)
                bad.append(msg)
            elif old_left:
                msg = f"{f.name} 里旧片段「{_show(old, 14)}」还在（说改了但其实没动）"
                lines.append("✗ " + msg)
                bad.append(msg)
            else:
                lines.append(f"✓ {f.name} 已改（新片段在、旧片段没了，{size} 字节）")
            continue

        if a.get("tool") == "write_file" and isinstance(want, str):
            if size > BIG:
                lines.append(f"✓ {f.name} 在（{size} 字节，太大没逐字比）")
                continue
            try:
                got = f.read_text(encoding="utf-8", errors="replace")
            except OSError as e:
                msg = f"{f.name} 读不出来：{e}"
                lines.append("✗ " + msg)
                bad.append(msg)
                continue
            if got != want:
                msg = (f"{f.name} 内容对不上：它写的是 {len(want)} 字，"
                       f"盘上是 {len(got)} 字；盘上首行「{_first_line(got)}」")
                lines.append("✗ " + msg)
                bad.append(msg)
                continue
            lines.append(f"✓ {f.name} {len(got)} 字，首行「{_first_line(got)}」")
            continue

        # restore_file 之类：只核"在且不是空的"
        if size == 0:
            msg = f"{f.name} 是 0 字节（恢复了但内容空）"
            lines.append("✗ " + msg)
            bad.append(msg)
        elif a.get("tool") in ("doc_write", "doc_patch", "zip_pack", "pdf_patch", "image_ops",
                               "chart_make", "ppt_write", "ppt_patch"):
            # 这几类产物是二进制（docx/xlsx/pdf/zip），读首行只会读出乱码——报规模就够了
            lines.append(f"✓ {f.name} 在（{size} 字节）")
        else:
            try:
                head = f.read_text(encoding="utf-8", errors="replace")[:400]
            except OSError:
                head = ""
            lines.append(f"✓ {f.name} 在（{size} 字节，首行「{_first_line(head)}」）")

    # 账本空、却说做完了：这不是"没东西可核"，这是最典型的假账。
    # 插头动作（mcp__<server>__<tool>）算单独的 plug 账，见下面的 brief。
    if (not lines and not opaque and not memo and not desk and not plug
            and claims_done(answer)):
        msg = ("它说完成了，但这一轮没调过工具、也没有任何落盘动作"
               "（空口说完成）")
        lines.append("✗ " + msg)
        bad.append(msg)
    # 更狠的一种：人让它动手，它一件都没动，照样给结论。
    # 按本轮成功步数判：只读查证、远端查询都算动过手，不再因为"只读工具不进
    # 产物账"就把核对/汇报回合误判成"一次工具都没调"。失败的调用不算步数。
    elif (tool_steps <= 0 and not lines and not opaque and not memo and not desk
          and not plug and asked_to_act(ask)):
        msg = ("这条是让你动手的活，可这一轮一次工具都没调"
               "（没下载、没安装、没跑过任何东西）")
        lines.append("✗ " + msg)
        bad.append(msg)

    if not lines and not opaque and not memo and not desk and not plug:
        brief = "这轮没有落盘产物"
    elif bad:
        brief = f"{len(bad)} 项没核过"
    else:
        brief = "；".join(x.lstrip("✓ ") for x in lines[:3])
    if plug:
        brief += f"（另有 {plug} 步插头动作，效果没法机核）" if brief else \
            f"{plug} 步插头动作，效果没法机核"
    if opaque:
        brief += f"（另有 {opaque} 步跑命令，效果没法机核）" if brief else \
            f"{opaque} 步跑命令，效果没法机核"
    if memo:
        brief += f"（另有 {memo} 步整理记忆，效果没法机核）" if brief else \
            f"{memo} 步整理记忆，效果没法机核"
    if desk:
        brief += f"（另有 {desk} 步动了屏幕，效果没法机核）" if brief else \
            f"{desk} 步动了屏幕，效果没法机核"

    return {"ok": not bad, "lines": lines, "bad": bad,
            "opaque": opaque, "memo": memo, "desk": desk, "plug": plug,
            "tool_steps": tool_steps, "brief": brief}


def note_text(v: dict, exhausted: bool = False) -> str:
    """把核对结果写成一行留档的话（存进会话、显示在对话里）。

    没什么可说的就回空串——不为了"看起来有自检"而写一句空话。
    """
    if v["bad"]:
        head = "自检没过（叫回来补过，仍对不上）" if exhausted else "自检没过"
        return " · ".join([head] + v["bad"])
    if v["lines"]:
        s = " · ".join(["自检通过"] + [x.lstrip("✓ ").strip() for x in v["lines"]])
        if v["opaque"]:
            s += f"（另有 {v['opaque']} 步跑命令，效果没法机核）"
        if v.get("memo"):
            s += f"（另有 {v['memo']} 步整理记忆，效果没法机核）"
        if v.get("desk"):
            s += f"（另有 {v['desk']} 步动了屏幕，效果没法机核）"
        if v.get("plug"):
            s += f"（另有 {v['plug']} 步插头动作，效果没法机核）"
        return s
    if v["opaque"]:
        return f"自检：这轮没走可核的落盘工具，{v['opaque']} 步命令的效果没法机核"
    if v.get("memo"):
        return f"自检：{v['memo']} 步整理记忆（合并/淘汰），结果没法机核"
    if v.get("desk"):
        return f"自检：这轮没落盘，{v['desk']} 步动了屏幕（点/打字/跑流程），结果没法机核"
    if v.get("plug"):
        return f"自检：这轮没落盘，{v['plug']} 步是插头动作（活干在外面），结果没法机核"
    return ""


def retry_text(v: dict) -> str:
    """核不过时回灌给模型的话：只说事实，不替它想办法。"""
    body = "\n".join("- " + b for b in v["bad"])
    return (
        "先别收尾：系统核了一遍这一轮，对不上。\n"
        f"{body}\n"
        "现在真去动手：该下载就 download_file，该装就 install_app，该跑就 run_shell / run_python，"
        "该写文件就 write_file。做完再对我说完成，并且只照着工具返回的原话报结果。\n"
        "如果确实做不到，就照实说做不到，别把「应该成了」写成「已完成」。"
    )
