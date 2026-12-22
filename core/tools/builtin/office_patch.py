"""改别人给的 Word / Excel：只动指定的那一处，原样式全留着。

为什么要有这一条：`doc_write` 是「从零生成」，样式是它自己定的；可用户真正常干的活是
「这份表按我说的改好发回去」——原文件有人家的字体、表格线、列宽、合并单元格、页眉，
整篇重出等于把人家的表推倒重来。`edit_file` 只管纯文本，`.docx` 是 zip 包，直接换字节
会把包换坏。所以这一条的原则是：**打开原文件，只改内存里那一处，原样存回去**。

三件最常做的事正好覆盖：
  ① `{"find": "旧字", "repl": "新字"}` 换一段文字——段落里跨 run 也能换，
     新字跟着原来那段第一个 run 的字体走，不会变成另一种字体；
  ② `{"cell": "B7", "value": 128, "sheet": "利润表"}` 填一个格子（只对 xlsx）；
  ③ `{"add": "新一段", "style": "h1|h2|bullet|number|normal"}` 段尾补一段（只对 docx）；
  ④ `{"del": "某句话"}` 把**含这句话的整段**删掉（不是清空文字——段落节点也删，空行不留）；
  ⑤ `{"del_row": "某句话"}` 删掉**含这句话的整行**（docx 表格 / xlsx 都行，下面的往上顶）；
  换字还能指定第几处：`{"find": "合计", "repl": "总计", "nth": 2}`——不给 nth 就是全换。

为什么"删"要单开一条而不是 `repl: ""`：`repl: ""` 只把字抹掉，空段落还在，
排版会留一行空档；删整段是把段落节点从文档树里摘掉，跟人在 Word 里按删除键一样。

改完**重新打开核一遍**：改没改成从盘上的文件看，不看内存里的对象。
"""
import difflib
import os
import re
from pathlib import Path

from ...readers import size_text
from ..registry import resolve, tool
from . import fs as _fs
from .office import _num

DOCX = ".docx"
XLSX = ".xlsx"

# add 的 style 别名 → python-docx 的样式名。None 表示正文样式
_STYLES = {
    "h1": "Heading 1", "h2": "Heading 2", "h3": "Heading 3", "title": "Title",
    "bullet": "List Bullet", "li": "List Bullet", "-": "List Bullet",
    "number": "List Number", "num": "List Number", "ol": "List Number", "1": "List Number",
    "normal": None, "p": None, "text": None, "": None,
}


def _show(text, n: int = 14) -> str:
    """截一段给人看。改文档的回执里全是「哪句话→哪句话」，太长了反而看不清。"""
    s = " ".join((text or "").split())
    return s if len(s) <= n else s[:n] + "…"


# ---------------------------------------------------------------- Word

def _para_count(p, old: str) -> int:
    """这个段落里有几处 old（跨 run 也算：按拼起来的整段文本数）。"""
    return (p.text or "").count(old) if old else 0


def _para_replace(p, old: str, new: str, only: int = 0) -> int:
    """在一个段落里换掉 old。跨 run 也能换，新字用第一个被覆盖的 run 的格式。

    Word 把一句话按「run」切成好几段（改过字体、动过拼音的地方就断开），
    直接对 run.text 做 replace 经常一个字都换不到。所以先把整段拼起来定位，
    再按字符区间切回各个 run：起点那个 run 放新字，其余被覆盖的部分清空。

    `only` 给了就只换这一段里的第几处（1 起），不给就是全换。
    换的时候**从后往前**改：先改后面的，前面那些字符下标才不会被打乱。
    """
    runs = p.runs
    if not runs:
        return 0
    texts = [r.text or "" for r in runs]
    full = "".join(texts)
    hits = [m.start() for m in re.finditer(re.escape(old), full)] if old else []
    if only:
        hits = hits[only - 1:only]
    if not hits:
        return 0
    pos, spans = 0, []
    for t in texts:
        spans.append((pos, pos + len(t)))
        pos += len(t)
    for idx in reversed(hits):
        end = idx + len(old)
        first = True
        for i, (s, e) in enumerate(spans):
            if e <= idx or s >= end or e == s:      # 没交集 / 空 run
                continue
            a, b = max(idx, s) - s, min(end, e) - s  # run 内的起止
            if first:
                runs[i].text = (runs[i].text or "")[:a] + new + (runs[i].text or "")[b:]
                first = False
            else:
                runs[i].text = (runs[i].text or "")[:a] + (runs[i].text or "")[b:]
    return len(hits)


def _cell_anchor(ws, cell: str) -> tuple:
    """这一格落在合并区里的话，值该写在哪一格。

    Excel 的合并区只有**左上角**那一格装值，其余格子是 MergedCell——往里写会直接
    抛 "attribute 'value' is read-only"，老回执只能写一句"写不了"，用户完全不知道
    该怎么办。这里把它翻成"值落在左上角 C3"，然后照那儿写，回执里说明白。

    返回 (合并区坐标或 "", 该写的格子坐标)。
    """
    up = (cell or "").strip().upper()
    try:
        from openpyxl.utils.cell import coordinate_from_string, column_index_from_string
        letters, row = coordinate_from_string(up)
        col = column_index_from_string(letters)
    except Exception:                        # noqa: BLE001  坐标本身不规整就原样试
        return "", up
    for mg in ws.merged_cells.ranges:
        if mg.min_row <= row <= mg.max_row and mg.min_col <= col <= mg.max_col:
            return str(mg.coord), f"{mg.coord.split(':')[0]}"
    return "", up


def _unmerge_for_delete(ws, rn: int) -> tuple:
    """删第 rn 行之前，先把会被牵连的合并区**拆下来**，记住它们该落到哪。

    为什么要拆、而且必须在删行**之前**拆：openpyxl 合并时只留左上角那格的值，其余格子
    直接清空；所以「先删行、后重新合并」会把搬上去的值当场抹掉。反过来「先合并、再删行」
    也不行——delete_rows 会把框和值错开（实测 A5:A7 的合并块删掉上面一行后值丢了）。
    只有「先拆 / 删行 / 再按新坐标挂回」三步走，值和框才一起上移。

    整块在上面 → 原样；整块在下面 → 上移一行；跨过这一行 → 缩掉一行；缩成单格才拆开（横向一格的不拆）。
    返回 (计划, 被挪动几处)。计划里是 (列起点, 列终点, 行起点, 行终点)。
    """
    plan, moved = [], 0
    for mg in list(ws.merged_cells.ranges):
        lo, hi = mg.min_row, mg.max_row
        if hi < rn:                          # 整块在上面，一动不动，不用拆
            continue
        plan.append((mg.min_col, mg.max_col, lo, hi))
        ws.unmerge_cells(str(mg.coord))
        moved += 1
    return plan, moved


def _remount_merges(ws, plan, rn: int) -> None:
    """删完行再按新坐标把合并区挂回去（rn 是刚删掉的那一行）。"""
    from openpyxl.utils import get_column_letter

    for c1, c2, lo, hi in plan:
        if lo >= rn:                         # 整块在被删行的下面：整体上移一格
            lo, hi = lo - 1, hi - 1
        else:                                # 跨过被删的这行：缩掉一格
            hi = hi - 1
        if hi <= lo and c1 == c2:            # 只剩一格（单格合并），没有合并的必要
            continue
        # 注：hi <= lo 但横向跨了列（A8:B8 这种一行两格）**不是**"只剩一格"，
        # 删掉上面一行后它该变成 A7:B7，别一并拆掉。
        a = f"{get_column_letter(c1)}{lo}"
        b = f"{get_column_letter(c2)}{hi}"
        try:
            ws.merge_cells(f"{a}:{b}")
        except Exception:                    # noqa: BLE001  挂不上就当没这块，别把整条改动弄挂
            pass


def _cant_write(f: Path) -> str:
    """动手之前先问一句：这份文件现在让不让我写。

    用户最常撞的两堵墙不是代码 bug，是环境：
      ① Word / Excel 正开着这份文件——Windows 下它是独占的，写进去直接
         `PermissionError: [Errno 13]`，用户看到一串英文等于"程序坏了"；
      ② 文件被设成只读（从别人那拷来的、从光盘/压缩包里解出来的很常见）。
    这两种都能用一句人话讲清、并且给一条出路，所以先探一下，别等异常。
    """
    tip = ("两个办法：① 先把这份文件关掉，再让我改一次；"
           "② 我另存一份副本改，原件一个字节都不碰。")
    if not os.access(f, os.W_OK):                 # 只读属性 / 没有写权限
        return f"这份文件是只读的，写不进去（{f}）。{tip}"
    try:
        with open(f, "r+b"):                      # 能拿到写句柄就说明没被独占
            pass
    except PermissionError:
        return f"这份文件现在被别的程序占着（Word / Excel 开着它就会这样）。{tip}"
    except OSError:                               # 其他毛病交给真正的改动去报
        pass
    return ""


def _skel_docx(d) -> dict:
    """数一数这份 Word 的骨架：有字的段落、表格、表行、页眉、页脚、图片。

    为什么要数：模型会替工具**编副作用**。真机上就有一次，它回话说
    「doc_patch 会自动加一个空页脚，现已删掉」——而实测部件清单一个没增、一个没减。
    收尾自检只核「产物在不在」，管不到「它嘴上多说的那一句」。
    回执里把骨架摊开，「加了个页脚」这种话当场没处落脚。
    """
    names = [str(p.partname) for p in d.part.package.iter_parts()]
    return {
        "段落": sum(1 for p in d.paragraphs if (p.text or "").strip()),
        "表格": len(d.tables),
        "表行": sum(len(t.rows) for t in d.tables),
        "页眉": sum(1 for n in names if "/header" in n),
        "页脚": sum(1 for n in names if "/footer" in n),
        "图片": sum(1 for n in names if "/media/" in n),
    }


def _skel_xlsx(wb) -> dict:
    """Excel 的骨架：工作表、行、合并区（这三样最容易被改花）。"""
    return {
        "工作表": len(wb.sheetnames),
        "行": sum(ws.max_row for ws in wb.worksheets),
        "合并区": sum(len(ws.merged_cells.ranges) for ws in wb.worksheets),
    }


def _skeleton_of(f, ext) -> dict:
    """从**盘上**重新读一份来数（不信内存对象），数不出来就返回空，不拦改动。"""
    try:
        if ext == DOCX:
            from docx import Document
            return _skel_docx(Document(str(f)))
        from openpyxl import load_workbook
        wb = load_workbook(str(f))
        sk = _skel_xlsx(wb)
        wb.close()
        return sk
    except Exception:                        # noqa: BLE001  数骨架失败不该影响改文件
        return {}


def _skel_line(before: dict, after: dict) -> str:
    """把"改前 → 改后"的骨架压成一句：没变就直说没变，变了就说哪样变了几。"""
    if not before or not after:
        return ""
    bits = " · ".join(f"{k} {v}" for k, v in after.items())
    diff = [f"{k} {after[k] - before.get(k, after[k]):+d}"
            for k in after if k in before and after[k] != before[k]]
    return (f"骨架：{bits}（与改前相比：" + ("、".join(diff) if diff else "无增减")
            + "；工具只动上面这几条说的内容，没说的一律没发生）")


def _add_like_body(d, text: str, style) -> tuple:
    """段尾补一段，**格式跟着正文走**。

    为什么不能直接 add_paragraph(text)：python-docx 用的是模板里的默认格式（等线 / Calibri、
    五号），而别人给的文档多半是宋体小四、段首缩进两字、行距 1.5。补上去那一段
    一眼就看出来是"机器加的"——用户要的是"按我的意思改好发回去"，不是让人看出改过。

    做法：抄最后一段有字的正文的**段落属性**（对齐 / 缩进 / 行距 / 段距）和**第一个字符块的
    字符属性**（字体 / 字号 / 加粗）。给了 h1/bullet 这类显式样式时不抄——那是用户要"换个样式"。
    """
    from copy import deepcopy

    p = d.add_paragraph("", style=style) if style else d.add_paragraph("")
    if style:
        p.add_run(text)
        return p, f"样式 {style}"
    src = next((q for q in reversed(d.paragraphs) if q is not p and (q.text or "").strip()), None)
    if src is None:
        p.add_run(text)
        return p, "正文样式（文档里没有可抄的段落）"
    if src._p.pPr is not None:                   # 段落属性住在 w:pPr，且必须是第一个子节点
        mine = p._p.pPr
        if mine is not None:
            p._p.remove(mine)
        p._p.insert(0, deepcopy(src._p.pPr))
    run = p.add_run(text)
    if src.runs and src.runs[0]._r.rPr is not None:
        run._r.insert(0, deepcopy(src.runs[0]._r.rPr))
    font = src.runs[0].font if src.runs else None
    how = "跟着上一段的格式"
    if font is not None and (font.name or font.size):
        bit = (font.name or "") + (f" {font.size.pt:g}pt" if font.size else "")
        how = f"跟着上一段的格式：{bit.strip()}"
    return p, how


def _docx_spots(d):
    """按文档顺序给出每个能改的位置：(名字, 段落, 区域)。

    区域是 body / table / header / footer——"删整段"只该动正文，页眉页脚整段删下去
    等于把页眉清空，表格格子里删段落等于把格子弄空，这两种都得单独说清。
    页眉页脚以前扫不到，改页眉上那行标题只能整篇重出，这一刀补上。
    """
    out, pno = [], 0
    for p in d.paragraphs:
        if (p.text or "").strip():
            pno += 1
            out.append((f"第 {pno} 段", p, "body"))
    for ti, table in enumerate(d.tables, 1):
        for ri, row in enumerate(table.rows, 1):
            for ci, cell in enumerate(row.cells, 1):
                for p in cell.paragraphs:
                    if (p.text or "").strip():
                        out.append((f"表 {ti} 第 {ri} 行第 {ci} 格", p, "table"))
    for si, sec in enumerate(d.sections, 1):
        for kind, part in (("页眉", sec.header), ("页脚", sec.footer)):
            # 关键：这个文档本来没有页眉/页脚时，`part.paragraphs` 会**现场造一个空的出来**
            # （python-docx 的 _add_definition），于是"只删了一段"的文档改完平白多出空页眉空页脚。
            # 真机上模型看见了，如实回了句「doc_patch 会自动加一个空页脚」——当时我们以为它在编。
            if part.is_linked_to_previous:      # 没这个部件，别为了找字把它造出来
                continue
            tag = kind if len(d.sections) == 1 else f"{kind} {si}"
            for p in part.paragraphs:
                if (p.text or "").strip():
                    out.append((tag, p, "header" if kind == "页眉" else "footer"))
    return out


def _docx_near(d, find: str) -> list:
    """找不到时给两句最像的：小模型改错地方，多半是它看到的那句和盘上差一个字。"""
    pool = [(w, (p.text or "").strip()) for w, p, _ in _docx_spots(d)]
    texts = [t for _, t in pool]
    near = difflib.get_close_matches(find, texts, n=2, cutoff=0.5)
    if not near:                            # 再退一步：谁包含 find 的前半截
        head = find[:max(4, len(find) // 2)]
        near = [t for _, t in pool if head and head in t][:2]
    return [_show(t, 18) for t in near]


def _patch_docx(f, edits: list) -> list:
    import docx

    d = docx.Document(str(f))
    out = []
    for i, e in enumerate(edits, 1):
        add = e.get("add")
        if isinstance(add, str) and add.strip():
            st = _STYLES.get(str(e.get("style") or "").strip().lower(), None)
            try:
                _para, how = _add_like_body(d, add, st)
            except KeyError:                # 这份文档里没有那个样式（中文模板常见）
                _para, how = _add_like_body(d, add, None)
                how += "（这份文档没有那个样式，退回正文格式）"
            out.append(f"✓ 段尾加了一段（{len(add)} 字，{how}）")
            continue

        if (e.get("cell") or "").strip():
            out.append(f"✗ 第 {i} 条的 cell 是 Excel 的用法；Word 里改表格请用 find/repl")
            continue

        dele = e.get("del")
        if isinstance(dele, str) and dele.strip():
            hit = next(((w, p, a) for w, p, a in _docx_spots(d)
                        if dele.strip() in (p.text or "")), None)
            if hit is None:
                near = _docx_near(d, dele.strip())
                out.append(f"✗ 没找到含「{_show(dele, 20)}」的段落"
                           + (f"；相近的是「{'」「'.join(near)}」" if near else ""))
                continue
            w, para, area = hit
            if area != "body":
                where = "表格里" if area == "table" else f"{w}里" if area in ("header", "footer") else "这里"
                out.append(f"✗ 「{_show(dele)}」在{where}（{w}）：删整段会把那一格 / 页眉弄空；"
                           "删整行用 del_row，只想抹字用 repl 给空字符串")
                continue
            el = para._element                       # 摘段落节点，不是清空文字
            parent = el.getparent()
            if parent is None:
                out.append(f"✗ 「{_show(dele)}」这一段摘不下来（结构里没有父节点）")
                continue
            parent.remove(el)
            out.append(f"✓ 删掉了{w}（整段摘掉：「{_show(para.text or dele, 18)}」）")
            continue

        drow = e.get("del_row")
        if isinstance(drow, str) and drow.strip():
            hit = None
            for ti, table in enumerate(d.tables, 1):
                for ri, row in enumerate(table.rows, 1):
                    if drow.strip() in "".join((c.text or "") for c in row.cells):
                        hit = (ti, ri, row)
                        break
                if hit:
                    break
            if hit is None:
                out.append(f"✗ 表里没有哪一行含「{_show(drow, 20)}」（del_row 只删表格行）")
                continue
            ti, ri, row = hit
            tr = row._tr
            tr.getparent().remove(tr)
            out.append(f"✓ 删掉了表 {ti} 第 {ri} 行（含「{_show(drow)}」，下面的往上顶）")
            continue

        find = e.get("find")
        if not isinstance(find, str) or not find:
            out.append(f"✗ 第 {i} 条既没有 find 也没有 add，跳过")
            continue
        if "\n" in find or "\r" in find:
            out.append(f"✗ 「{_show(find)}」带换行：跨段落的替换没做，一段一条")
            continue
        new = e.get("repl")
        new = new if isinstance(new, str) else ""
        if find == new:
            out.append(f"✗ 「{_show(find)}」新旧一模一样，没动")
            continue

        try:
            nth = int(e.get("nth") or 0)
        except (TypeError, ValueError):
            nth = 0
        total, where = 0, []
        seen = 0                                     # 全文第几处（nth 用）
        for name, p, _area in _docx_spots(d):
            cnt = _para_count(p, find)
            if not cnt:
                continue
            if nth:
                # 目标就在这一段里的第 (nth - seen) 处，别的段落只数不改
                if seen < nth <= seen + cnt:
                    if _para_replace(p, find, new, only=nth - seen):
                        total, where = 1, [name]
                        # 只改一处时"旧字全没了"不成立（别处还在），把该剩几处记下来给核对用
                        e["_left"] = sum(_para_count(q, find) for _, q, _ in _docx_spots(d))
                    break
                seen += cnt
                continue
            hit = _para_replace(p, find, new)
            if hit:
                total += hit
                where.append(name)
        if total:
            tail = "、".join(where[:3]) + ("等" if len(where) > 3 else "")
            tag = f"第 {nth} 处" if nth else f"{total} 处"
            out.append(f"✓ 「{_show(find)}」→「{_show(new) or '（删）'}」{tag}（{tail}）")
        else:
            near = _docx_near(d, find)
            out.append(f"✗ 没找到「{_show(find, 20)}」"
                       + (f"；文档里相近的是「{'」「'.join(near)}」" if near else "；这份 Word 里没有这句话"))
    if any(x.startswith("✓") for x in out):   # 一条都没中就别重写这个包
        d.save(str(f))
    return out


# ---------------------------------------------------------------- Excel

def _patch_xlsx(f, edits: list, sheet: str = "") -> list:
    import openpyxl

    wb = openpyxl.load_workbook(str(f))       # 不用 read_only：要写回去
    out = []
    try:
        for i, e in enumerate(edits, 1):
            cell = str(e.get("cell") or "").strip()
            if cell:
                name = str(e.get("sheet") or sheet or "").strip()
                try:
                    ws = wb[name] if name else wb.active
                except KeyError:
                    out.append(f"✗ 没有叫「{name}」的工作表（这份文件有：{'、'.join(wb.sheetnames)}）")
                    continue
                if "value" not in e:
                    out.append(f"✗ 第 {i} 条给了 cell 却没给 value")
                    continue
                v = e.get("value")
                v = _num(v) if isinstance(v, str) else v
                # 合并区只有左上角那格装值：写别处会抛 read-only，用户也不知道该写哪
                merged, where = _cell_anchor(ws, cell)
                note = (f"（{merged} 是合并区，值落在左上角 {where}）" if merged
                        and where != cell.upper() else "")
                try:
                    old = ws[where].value
                    ws[where] = v
                except Exception as ex:     # noqa: BLE001  坐标写错要给回执，不是崩
                    out.append(f"✗ {ws.title} 的 {cell} 写不了：{type(ex).__name__}: {ex}")
                    continue
                out.append(f"✓ {ws.title}!{where}："
                           f"{_show('' if old is None else str(old), 12) or '空'} → "
                           f"{_show(str(v), 12)}{note}")
                continue

            if (e.get("add") or "").strip():
                out.append(f"✗ 第 {i} 条的 add 是 Word 的用法；Excel 用 cell 指定格子填值")
                continue

            drow = e.get("del_row")
            if isinstance(drow, str) and drow.strip():
                name = str(e.get("sheet") or sheet or "").strip()
                if name and name not in wb.sheetnames:
                    out.append(f"✗ 没有叫「{name}」的工作表（有：{'、'.join(wb.sheetnames)}）")
                    continue
                sheets = [wb[name]] if name else wb.worksheets
                hit = None
                for ws in sheets:
                    for row in ws.iter_rows():
                        if any(isinstance(c.value, str) and drow.strip() in c.value for c in row):
                            hit = (ws, row[0].row if row else 0,
                                   " | ".join(str(c.value) for c in row if c.value is not None))
                            break
                    if hit:
                        break
                if hit is None:
                    out.append(f"✗ 表里没有哪一行含「{_show(drow, 20)}」")
                    continue
                ws, rn, txt = hit
                plan, moved = _unmerge_for_delete(ws, rn)  # 先拆合并区（合并会吃掉格里的值）
                ws.delete_rows(rn)              # 下面的整行往上顶，不做空格覆盖
                _remount_merges(ws, plan, rn)   # 再按新坐标挂回去（delete_rows 不管合并）
                out.append(f"✓ 删掉了 {ws.title} 第 {rn} 行（「{_show(txt, 24)}」，下面的往上顶"
                           + (f"；{moved} 处合并单元格跟着挪了" if moved else "") + "）")
                continue

            find = e.get("find")
            if not isinstance(find, str) or not find:
                out.append(f"✗ 第 {i} 条既没有 cell 也没有 find，跳过")
                continue
            new = e.get("repl")
            new = new if isinstance(new, str) else ""
            if e.get("nth"):
                out.append(f"✗ 第 {i} 条：nth 只对 Word 认；Excel 的 find 是整表每格都换，"
                           "要只改一格请给 cell")
                continue
            if find == new:
                out.append(f"✗ 「{_show(find)}」新旧一模一样，没动")
                continue

            name = str(e.get("sheet") or sheet or "").strip()
            sheets = [wb[name]] if name and name in wb.sheetnames else wb.worksheets
            if name and name not in wb.sheetnames:
                out.append(f"✗ 没有叫「{name}」的工作表（有：{'、'.join(wb.sheetnames)}）")
                continue
            hits = []
            for ws in sheets:
                if (ws.max_row or 0) * (ws.max_column or 0) > 400_000:
                    out.append(f"✗ {ws.title} 太大了（{ws.max_row} 行），整表逐格扫会卡死；用 cell 指定格子改")
                    continue
                for row in ws.iter_rows():
                    for c in row:
                        if isinstance(c.value, str) and find in c.value:
                            c.value = c.value.replace(find, new)
                            hits.append(f"{ws.title}!{c.coordinate}")
            if hits:
                out.append(f"✓ 「{_show(find)}」→「{_show(new)}」{len(hits)} 格"
                           f"（{'、'.join(hits[:3])}{'等' if len(hits) > 3 else ''}）")
            else:
                out.append(f"✗ 表里没找到「{_show(find, 20)}」（格子里的文字要整串含它才算）")
        if any(x.startswith("✓") for x in out):   # 没改动就别保存，省得把人家文件重新写一遍
            wb.save(str(f))
    finally:
        wb.close()
    return out


# ---------------------------------------------------------------- 重开核对

def _recheck(f, ext: str, edits: list, sheet: str = "") -> list:
    """改没改成，从盘上重开一次看。内存里的对象说改了不算。"""
    import docx
    import openpyxl

    lines = []
    if ext == DOCX:
        d = docx.Document(str(f))
        dump = "\n".join([(p.text or "") for _, p, _ in _docx_spots(d)])
    else:
        wb = openpyxl.load_workbook(str(f))
        try:
            dump = "\n".join(
                str(c.value) for ws in wb.worksheets for row in ws.iter_rows() for c in row
                if c.value is not None)
        finally:
            wb.close()

    for i, e in enumerate(edits, 1):
        find = e.get("find")
        dele = e.get("del")
        drow = e.get("del_row")
        if isinstance(dele, str) and dele.strip():
            gone = dele.strip() not in dump
            lines.append(("✓" if gone else "✗") + f" 第 {i} 条：删的那段"
                         + ("确实没了" if gone else f"「{_show(dele)}」还在盘上"))
            continue
        if isinstance(drow, str) and drow.strip():
            gone = drow.strip() not in dump
            lines.append(("✓" if gone else "✗") + f" 第 {i} 条：删的那一行"
                         + ("确实没了" if gone else f"「{_show(drow)}」还在盘上"))
            continue
        add = e.get("add")
        if isinstance(add, str) and add.strip():
            lines.append(("✓" if add.strip() in dump else "✗") + f" 第 {i} 条：加的那段"
                         + ("" if add.strip() in dump else "在文件里没找到"))
            continue
        cell = str(e.get("cell") or "").strip()
        if cell and ext == XLSX:
            name = str(e.get("sheet") or sheet or "").strip()
            wb = openpyxl.load_workbook(str(f))
            try:
                ws = wb[name] if name and name in wb.sheetnames else wb.active
                _mg, where = _cell_anchor(ws, cell)
                got = ws[where].value
            except Exception:           # noqa: BLE001
                got = None
            finally:
                wb.close()
            want = e.get("value")
            want = _num(want) if isinstance(want, str) else want
            same = (got == want) or (str(got) == str(want))
            lines.append(("✓" if same else "✗") + f" 第 {i} 条：{where} 盘上是 {_show(str(got), 12)}"
                         + ("" if same else f"，该是 {_show(str(want), 12)}"))
            continue
        if isinstance(find, str) and find:
            new = e.get("repl") if isinstance(e.get("repl"), str) else ""
            left = e.get("_left")
            if isinstance(left, int):        # 只改第 N 处：核"改了一处、别处还按数剩着"
                got = dump.count(find)
                good = got == left and ((new in dump) if new else True)
                lines.append(("✓" if good else "✗") + f" 第 {i} 条：第 {e.get('nth')} 处换成"
                             f"「{_show(new)}」，盘上还剩 {got} 处（该剩 {left} 处）")
                continue
            there = (new in dump) if new else True
            # 「水电」→「水电气」这种，旧字本身就是新字的前缀：再找「旧的没了」
            # 只会自己骗自己（新的里面就含它），这时只核新的在
            gone = (find not in dump) if not (new and find in new) else True
            if gone and there:
                lines.append(f"✓ 第 {i} 条：「{_show(new) or '（删）'}」在，旧的那句没了")
            elif not there:
                lines.append(f"✗ 第 {i} 条：新写的「{_show(new)}」在文件里没找到")
            else:
                lines.append(f"✗ 第 {i} 条：旧的「{_show(find)}」还在文件里")
    return lines


@tool(
    "doc_patch",
    "改别人给的 Word(.docx) / Excel(.xlsx)：只动指定的那一处，原字体、表格线、列宽、"
    "合并单元格都留着（这是在原文件上改，不是重出一份）。"
    "edits 是清单，每条选一种："
    "① `{\"find\":\"旧文字\",\"repl\":\"新文字\"}` 换文字（Word 正文、表格格子、页眉页脚、Excel 格子都能换；"
    "全文每个出现都换，只想改某一处就加 `\"nth\":2` 指第 2 处）；"
    "② `{\"cell\":\"B7\",\"value\":128,\"sheet\":\"利润表\"}` 填一个格子（只 xlsx，sheet 可省）；"
    "③ `{\"add\":\"新一段\",\"style\":\"h1\"}` 段尾补一段（只 docx，style 可写 h1/h2/bullet/number/normal）；"
    "④ `{\"del\":\"某句话\"}` 删掉含这句话的**整段**（段落在，排版不空行；只对 docx 正文）；"
    "⑤ `{\"del_row\":\"某句话\"}` 删掉含这句话的**整行**（docx 表格行 / xlsx 行都行，下面的往上顶）。"
    "要「把这段删了」就用 del，别用 repl 给空字符串——那样只抹字、空段落还占一行。"
    "改前自动备份，改完重开核对。PDF 改不了（那是排版结果），要改得给源的 Word/Excel。",
    {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "要改的文件：.docx 或 .xlsx"},
            "edits": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "find": {"type": "string", "description": "要换掉的原文（不能带换行）"},
                        "repl": {"type": "string", "description": "换成什么（空字符串就是删掉）"},
                        "cell": {"type": "string", "description": "Excel 坐标，如 B7"},
                        "value": {"description": "cell 的新值：数字/文字都行"},
                        "add": {"type": "string", "description": "在 Word 段尾追加的一段文字"},
                        "style": {"type": "string", "description": "add 的样式：h1/h2/h3/bullet/number/normal"},
                        "del": {"type": "string", "description": "删掉含这句话的整段（docx 正文；整段摘掉，不留空行）"},
                        "del_row": {"type": "string", "description": "删掉含这句话的整行（docx 表格行 / xlsx 行）"},
                        "nth": {"type": "integer", "description": "find/repl 只改第几处（1 起；不给=全换；只对 docx）"},
                        "sheet": {"type": "string", "description": "只对 xlsx：工作表名，默认当前表"},
                    },
                },
                "description": "改法清单，按顺序一条条执行",
            },
            "sheet": {"type": "string", "description": "只对 xlsx：默认工作表名（edits 里没写 sheet 时用）"},
        },
        "required": ["path", "edits"],
    },
    group="doc",
    mode="write",
)
def doc_patch(path: str, edits, sheet: str = "") -> str:
    f = resolve(path)
    if not f.is_file():
        return f"文件不存在：{f}（要新建文档请用 doc_write）"
    ext = f.suffix.lower()
    if ext not in (DOCX, XLSX):
        return (f"{ext or '无后缀'} 不能这样改：doc_patch 只改 .docx / .xlsx。"
                "PDF 是排版结果、改不了，要改请给源的 Word/Excel；纯文本请用 edit_file")

    if isinstance(edits, dict):
        edits = [edits]
    edits = [e for e in (edits or []) if isinstance(e, dict)]
    if not edits:
        return "edits 是空的：至少给一条改法（find/repl、cell/value、add、del、del_row 之一）"

    why = _cant_write(f)
    if why:
        return why
    before = f.stat().st_size
    sk_before = _skeleton_of(f, ext)
    bak = _fs._backup(f)
    try:
        if ext == DOCX:
            done = _patch_docx(f, edits)
        else:
            done = _patch_xlsx(f, edits, sheet)
    except ImportError as e:
        return f"本机缺依赖（{e.name}），{ext} 改不了；可以先用 run_python 装：pip install {e.name}"
    except PermissionError:
        return (f"写不进去：文件在这一瞬间被别的程序拿走了（多半是刚打开 Word / Excel）。"
                f"关掉它再让我改一次；备份在批次 "
                f"{Path(bak).relative_to(_fs.BACKUP_ROOT).parts[0] if bak else '无'}")
    except Exception as e:                  # noqa: BLE001  库里抛什么就让人看见什么
        return f"改 {ext} 失败了（文件没动过，备份在批次 {Path(bak).relative_to(_fs.BACKUP_ROOT).parts[0] if bak else '无'}）：{type(e).__name__}: {e}"

    posed = sum(1 for x in done if x.startswith("✓"))
    after = f.stat().st_size
    head = (f"已改 {f}（{size_text(before)} → {size_text(after)}，"
            f"{posed}/{len(edits)} 条落地）")
    if bak:
        head += f"，原文件已备份（批次 {Path(bak).relative_to(_fs.BACKUP_ROOT).parts[0]}）"
    body = head + "\n" + "\n".join("  " + x for x in done)

    # 只核"说改了"的那几条：没找到的没必要再核一遍
    landed = [e for e, x in zip(edits, done) if x.startswith("✓")]
    if not landed:
        return body + "\n一条都没落地：别对用户说改好了"
    try:
        re_lines = _recheck(f, ext, landed, sheet)
    except Exception as e:                  # noqa: BLE001
        return body + f"\n（重开核对时出错：{type(e).__name__}: {e}，改了但没核上）"
    bad = [x for x in re_lines if x.startswith("✗")]
    okn = len(re_lines) - len(bad)
    body += f"\n重开核对：{okn}/{len(re_lines)} 条对得上" + ("（对不上的标了 ✗）" if bad else "")
    body += "\n" + "\n".join("  " + x for x in re_lines)   # 每条都摊开：只说"N/N"等于让人信我
    sk = _skel_line(sk_before, _skeleton_of(f, ext))
    if sk:
        body += "\n" + sk
    # 这一句是给模型的：改完原文件就到此为止，别再写一个「修改留痕.md」当账本。
    # 提示词里也写了同样的意思，但回执离当下更近，弱模型更容易听。
    body += "\n（原文件已改好并回读核对：到此为止，不用再另写一份修改记录 / 留痕文件）"
    return body
