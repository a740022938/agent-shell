"""改别人给的 Word / Excel：只动指定的那一处，原样式全留着。

为什么要有这一条：`doc_write` 是「从零生成」，样式是它自己定的；可用户真正常干的活是
「这份表按我说的改好发回去」——原文件有人家的字体、表格线、列宽、合并单元格、页眉，
整篇重出等于把人家的表推倒重来。`edit_file` 只管纯文本，`.docx` 是 zip 包，直接换字节
会把包换坏。所以这一条的原则是：**打开原文件，只改内存里那一处，原样存回去**。

三件最常做的事正好覆盖：
  ① `{"find": "旧字", "repl": "新字"}` 换一段文字——段落里跨 run 也能换，
     新字跟着原来那段第一个 run 的字体走，不会变成另一种字体；
  ② `{"cell": "B7", "value": 128, "sheet": "利润表"}` 填一个格子（只对 xlsx）；
  ③ `{"add": "新一段", "style": "h1|h2|bullet|number|normal"}` 段尾补一段（只对 docx）。

改完**重新打开核一遍**：改没改成从盘上的文件看，不看内存里的对象。
"""
import difflib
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

def _para_replace(p, old: str, new: str) -> int:
    """在一个段落里换掉 old。跨 run 也能换，新字用第一个被覆盖的 run 的格式。

    Word 把一句话按「run」切成好几段（改过字体、动过拼音的地方就断开），
    直接对 run.text 做 replace 经常一个字都换不到。所以先把整段拼起来定位，
    再按字符区间切回各个 run：起点那个 run 放新字，其余被覆盖的部分清空。
    """
    runs = p.runs
    if not runs:
        return 0
    texts = [r.text or "" for r in runs]
    full = "".join(texts)
    idx = full.find(old)
    if idx < 0:
        return 0
    end = idx + len(old)
    pos, spans = 0, []
    for t in texts:
        spans.append((pos, pos + len(t)))
        pos += len(t)
    first = True
    for i, (s, e) in enumerate(spans):
        if e <= idx or s >= end or e == s:      # 没交集 / 空 run
            continue
        a, b = max(idx, s) - s, min(end, e) - s  # run 内的起止
        if first:
            runs[i].text = texts[i][:a] + new + texts[i][b:]
            first = False
        else:
            runs[i].text = texts[i][:a] + texts[i][b:]
    return 1


def _docx_spots(d):
    """按文档顺序给出每个能改的位置：("第 3 段", paragraph) / ("表 1 第 2 行第 1 格", paragraph)。"""
    out, pno = [], 0
    for p in d.paragraphs:
        if (p.text or "").strip():
            pno += 1
            out.append((f"第 {pno} 段", p))
    for ti, table in enumerate(d.tables, 1):
        for ri, row in enumerate(table.rows, 1):
            for ci, cell in enumerate(row.cells, 1):
                for p in cell.paragraphs:
                    if (p.text or "").strip():
                        out.append((f"表 {ti} 第 {ri} 行第 {ci} 格", p))
    return out


def _docx_near(d, find: str) -> list:
    """找不到时给两句最像的：小模型改错地方，多半是它看到的那句和盘上差一个字。"""
    pool = [(w, (p.text or "").strip()) for w, p in _docx_spots(d)]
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
                d.add_paragraph(add, style=st) if st else d.add_paragraph(add)
            except KeyError:                # 这份文档里没有那个样式（中文模板常见）
                d.add_paragraph(add)
                st = None
            out.append(f"✓ 段尾加了一段（{len(add)} 字，"
                       + (f"样式 {st}" if st else "正文样式") + "）")
            continue

        if (e.get("cell") or "").strip():
            out.append(f"✗ 第 {i} 条的 cell 是 Excel 的用法；Word 里改表格请用 find/repl")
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

        total, where = 0, []
        for name, p in _docx_spots(d):
            if _para_replace(p, find, new):
                total += 1
                where.append(name)
        if total:
            tail = "、".join(where[:3]) + ("等" if len(where) > 3 else "")
            out.append(f"✓ 「{_show(find)}」→「{_show(new)}」{total} 处（{tail}）")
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
                try:
                    old = ws[cell].value
                    ws[cell] = v
                except Exception as ex:     # noqa: BLE001  坐标写错要给回执，不是崩
                    out.append(f"✗ {ws.title} 的 {cell} 写不了：{type(ex).__name__}: {ex}")
                    continue
                out.append(f"✓ {ws.title}!{cell.upper()}："
                           f"{_show('' if old is None else str(old), 12) or '空'} → {_show(str(v), 12)}")
                continue

            if (e.get("add") or "").strip():
                out.append(f"✗ 第 {i} 条的 add 是 Word 的用法；Excel 用 cell 指定格子填值")
                continue

            find = e.get("find")
            if not isinstance(find, str) or not find:
                out.append(f"✗ 第 {i} 条既没有 cell 也没有 find，跳过")
                continue
            new = e.get("repl")
            new = new if isinstance(new, str) else ""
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
        dump = "\n".join([(p.text or "") for _, p in _docx_spots(d)])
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
                got = ws[cell].value
            except Exception:           # noqa: BLE001
                got = None
            finally:
                wb.close()
            want = e.get("value")
            want = _num(want) if isinstance(want, str) else want
            same = (got == want) or (str(got) == str(want))
            lines.append(("✓" if same else "✗") + f" 第 {i} 条：{cell.upper()} 盘上是 {_show(str(got), 12)}"
                         + ("" if same else f"，该是 {_show(str(want), 12)}"))
            continue
        if isinstance(find, str) and find:
            new = e.get("repl") if isinstance(e.get("repl"), str) else ""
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
    "edits 是清单，每条三选一："
    "① `{\"find\":\"旧文字\",\"repl\":\"新文字\"}` 换文字（Word 段落、Word 表格格子里、Excel 格子文字都能换）；"
    "② `{\"cell\":\"B7\",\"value\":128,\"sheet\":\"利润表\"}` 填一个格子（只 xlsx，sheet 可省）；"
    "③ `{\"add\":\"新一段\",\"style\":\"h1\"}` 段尾补一段（只 docx，style 可写 h1/h2/bullet/number/normal）。"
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
                        "sheet": {"type": "string", "description": "只对 xlsx：工作表名，默认当前表"},
                    },
                },
                "description": "改法清单，按顺序一条条执行",
            },
            "sheet": {"type": "string", "description": "只对 xlsx：默认工作表名（edits 里没写 sheet 时用）"},
        },
        "required": ["path", "edits"],
    },
    group="fs",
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
        return "edits 是空的：至少给一条改法（find/repl 或 cell/value 或 add）"

    before = f.stat().st_size
    bak = _fs._backup(f)
    try:
        if ext == DOCX:
            done = _patch_docx(f, edits)
        else:
            done = _patch_xlsx(f, edits, sheet)
    except ImportError as e:
        return f"本机缺依赖（{e.name}），{ext} 改不了；可以先用 run_python 装：pip install {e.name}"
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
    body += f"\n重开核对：{okn}/{len(re_lines)} 条对得上" + ("（有对不上的，见下）" if bad else "")
    if bad:
        body += "\n" + "\n".join("  " + x for x in bad)
    return body
