"""PPT 读写：从零生成 .pptx，或在别人给的 .pptx 上只改指定处。

两条对应 Word 那套：
  - `ppt_write` 从零建：每页给个标题 + 一串要点，16:9，中文雅黑。
  - `ppt_patch` 原文件上改：换文字（跨文本框、跨 run 都能换），末尾补一页；
    原有的版式、配色、别的页都留着，改前备份、改完重开核对。

PPT 文字住在「幻灯片 → 形状 → 文本框 → 段落 → 字符块(run)」里，和 docx 近似，
换字那段跨 run 的做法沿用 doc_patch：先把整段拼起来定位，再按字符区间切回各 run，
新字跟着原来那段第一个字符块的字体走。
"""
import re
from pathlib import Path

from ...readers import size_text
from ..registry import resolve, tool
from . import fs as _fs
from .office_patch import _cant_write, _show

PPTX = ".pptx"


# ---------------------------------------------------------------- 字体 / 遍历

def _set_run_font(run, size: int, bold: bool = False) -> None:
    """字符块设雅黑 + 字号；eastAsia 必须单独挂 a:ea，否则中文退回默认字体。"""
    from pptx.oxml.ns import qn

    run.font.name = "微软雅黑"
    run.font.size = __import__("pptx.util", fromlist=["Pt"]).Pt(size)
    run.font.bold = bold
    rpr = run._r.get_or_add_rPr()
    ea = rpr.find(qn("a:ea"))
    if ea is None:
        ea = rpr.makeelement(qn("a:ea"), {})
        rpr.append(ea)
    ea.set("typeface", "微软雅黑")


def _iter_paragraphs(prs):
    """按顺序产出每个文本框段落：(slide 序号, 形状名, 段落)。不递归组合形状。"""
    for si, slide in enumerate(prs.slides, 1):
        for shape in slide.shapes:
            if not shape.has_text_frame:
                continue
            for para in shape.text_frame.paragraphs:
                yield si, shape.name, para


def _all_dump(prs) -> str:
    return "\n".join(
        para.text for _, _, para in _iter_paragraphs(prs) if (para.text or "").strip()
    )


def _para_replace(p, old: str, new: str) -> int:
    """一个段落里跨 run 换掉 old（做法同 doc_patch：拼整段定位，再按区间切回 run）。"""
    runs = p.runs
    if not runs:
        return 0
    texts = [r.text or "" for r in runs]
    full = "".join(texts)
    hits = [m.start() for m in re.finditer(re.escape(old), full)] if old else []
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
            if e <= idx or s >= end or e == s:
                continue
            a, b = max(idx, s) - s, min(end, e) - s
            if first:
                runs[i].text = (runs[i].text or "")[:a] + new + (runs[i].text or "")[b:]
                first = False
            else:
                runs[i].text = (runs[i].text or "")[:a] + (runs[i].text or "")[b:]
    return len(hits)


# ---------------------------------------------------------------- 新建

def _fill_content(slide, title: str, bullets: list, body: str) -> None:
    title_ph = slide.shapes.title
    if title_ph is not None:
        title_ph.text = title
        if title_ph.text_frame.paragraphs[0].runs:
            _set_run_font(title_ph.text_frame.paragraphs[0].runs[0], 28, True)

    body_ph = None
    for ph in slide.placeholders:
        if ph.placeholder_format.idx == 1:
            body_ph = ph
            break
    if body_ph is None:
        return
    tf = body_ph.text_frame
    tf.clear()
    first = True
    for b in bullets:
        if first:
            p = tf.paragraphs[0]
            first = False
        else:
            p = tf.add_paragraph()
        p.text = str(b)
        if p.runs:
            _set_run_font(p.runs[0], 18)
    if body and body.strip():
        p = tf.add_paragraph() if not first else tf.paragraphs[0]
        p.text = body.strip()
        if p.runs:
            _set_run_font(p.runs[0], 16)


def _build(path: Path, slides: list, cover: str, title: str) -> str:
    from pptx import Presentation
    from pptx.util import Inches

    prs = Presentation()
    prs.slide_width = Inches(13.333)
    prs.slide_height = Inches(7.5)

    if cover.strip():
        s = prs.slides.add_slide(prs.slide_layouts[0])
        if s.shapes.title is not None:
            s.shapes.title.text = cover.strip()
            if s.shapes.title.text_frame.paragraphs[0].runs:
                _set_run_font(s.shapes.title.text_frame.paragraphs[0].runs[0], 36, True)
        for ph in s.placeholders:
            if ph.placeholder_format.idx == 1 and title.strip():
                ph.text_frame.text = title.strip()
                if ph.text_frame.paragraphs[0].runs:
                    _set_run_font(ph.text_frame.paragraphs[0].runs[0], 20)

    for item in slides:
        layout = prs.slide_layouts[1]
        slide = prs.slides.add_slide(layout)
        _fill_content(slide, str(item.get("title") or ""),
                      item.get("bullets") or [], str(item.get("body") or ""))

    if title.strip():
        prs.core_properties.title = title.strip()
    prs.save(str(path))
    return f"{len(prs.slides._sldIdLst)} 页"


@tool(
    "ppt_write",
    "从零生成 PPT(.pptx)：16:9、中文雅黑。slides 是一页一页的清单，每页 "
    "`{\"title\":\"页标题\",\"bullets\":[\"要点一\",\"要点二\"],\"body\":\"可选补充段落\"}`。"
    "cover 给了就在最前加一页封面（标题=cover，副标题=title）；title 是演示文稿标题（可选）。",
    {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "输出 .pptx 路径"},
            "slides": {
                "type": "array",
                "description": "每页内容清单",
                "items": {
                    "type": "object",
                    "properties": {
                        "title": {"type": "string", "description": "本页标题"},
                        "bullets": {"type": "array", "items": {"type": "string"},
                                    "description": "要点列表（每条一段）"},
                        "body": {"type": "string", "description": "可选：补充段落，排在要点后"},
                    },
                },
            },
            "cover": {"type": "string", "description": "可选：封面主标题，给了就加一页封面"},
            "title": {"type": "string", "description": "演示文稿标题（可选，写进文档属性 / 封面副标题）"},
        },
        "required": ["path", "slides"],
    },
    group="doc",
    mode="write",
)
def ppt_write(path: str, slides, cover: str = "", title: str = "") -> str:
    f = resolve(path)
    if f.suffix.lower() != PPTX:
        return (f"{f.suffix.lower() or '无后缀'} 不是 PPT 格式：ppt_write 只生成 .pptx。"
                "要 Word/Excel/PDF 请用 doc_write")
    if isinstance(slides, dict):
        slides = [slides]
    slides = [s for s in (slides or []) if isinstance(s, dict)]
    if not slides and not cover.strip():
        return "内容是空的：至少给一页 slides 或一个 cover 封面标题"

    f.parent.mkdir(parents=True, exist_ok=True)
    bak = _fs._backup(f)
    try:
        detail = _build(f, slides, cover, title)
    except ImportError as e:
        return f"本机缺依赖（{e.name}），PPT 生成不了；可先用 run_python 装：pip install {e.name}"
    except Exception as e:                    # noqa: BLE001
        return f"生成 PPT 失败：{type(e).__name__}: {e}"

    if not f.is_file() or f.stat().st_size == 0:
        return f"生成后文件不在或为空：{f}（工具自己的问题，别对用户说成功）"
    msg = f"已生成 {f}（{size_text(f.stat().st_size)}，{detail}）"
    if bak:
        msg += f"，原文件已备份（批次 {Path(bak).relative_to(_fs.BACKUP_ROOT).parts[0]}）"
    return msg


# ---------------------------------------------------------------- 原文件上改

def _skel_pptx(prs) -> dict:
    return {
        "幻灯片": len(prs.slides._sldIdLst),
        "文本框": sum(1 for _, _, p in _iter_paragraphs(prs) if (p.text or "").strip()),
    }


def _skeleton_of(f: Path) -> dict:
    try:
        from pptx import Presentation
        return _skel_pptx(Presentation(str(f)))
    except Exception:                        # noqa: BLE001  数骨架失败不拦改动
        return {}


def _patch_pptx(f: Path, edits: list) -> list:
    from pptx import Presentation

    prs = Presentation(str(f))
    out = []
    for i, e in enumerate(edits, 1):
        add = e.get("add")
        if isinstance(add, dict):
            layout = prs.slide_layouts[1]
            slide = prs.slides.add_slide(layout)
            _fill_content(slide, str(add.get("title") or ""),
                          add.get("bullets") or [], str(add.get("body") or ""))
            out.append(f"✓ 末尾补了一页（标题「{_show(str(add.get('title') or ''), 18)}」，"
                       f"{len(add.get('bullets') or [])} 条要点）")
            continue

        find = e.get("find")
        if not isinstance(find, str) or not find:
            out.append(f"✗ 第 {i} 条既没有 find 也没有 add，跳过")
            continue
        new = e.get("repl")
        new = new if isinstance(new, str) else ""
        if find == new:
            out.append(f"✗ 「{_show(find)}」新旧一模一样，没动")
            continue

        total, where = 0, []
        for si, _name, para in _iter_paragraphs(prs):
            if not (para.text or ""):
                continue
            hit = _para_replace(para, find, new)
            if hit:
                total += hit
                where.append(f"第 {si} 页")
        if total:
            uniq = list(dict.fromkeys(where))
            tail = "、".join(uniq[:3]) + ("等" if len(uniq) > 3 else "")
            out.append(f"✓ 「{_show(find)}」→「{_show(new) or '（删）'}」{total} 处（{tail}）")
        else:
            out.append(f"✗ 没找到「{_show(find, 20)}」（各页文本框里的文字要整串含它才算）")
    if any(x.startswith("✓") for x in out):
        prs.save(str(f))
    return out


def _recheck_pptx(f: Path, landed: list) -> list:
    from pptx import Presentation

    prs = Presentation(str(f))
    dump = _all_dump(prs)
    lines = []
    for i, e in enumerate(landed, 1):
        add = e.get("add")
        if isinstance(add, dict):
            title = str(add.get("title") or "")
            lines.append(("✓" if title and title in dump else "✗") +
                         f" 第 {i} 条：新页标题「{_show(title, 18)}」"
                         + ("在文件里" if title and title in dump else "没找到"))
            continue
        find, new = e.get("find"), e.get("repl")
        new = new if isinstance(new, str) else ""
        there = (new in dump) if new else True
        gone = (find not in dump) if not (new and find in new) else True
        if gone and there:
            lines.append(f"✓ 第 {i} 条：「{_show(new) or '（删）'}」在，旧的那句没了")
        elif not there:
            lines.append(f"✗ 第 {i} 条：新写的「{_show(new)}」在文件里没找到")
        else:
            lines.append(f"✗ 第 {i} 条：旧的「{_show(find)}」还在文件里")
    return lines


@tool(
    "ppt_patch",
    "在别人给的 PPT(.pptx) 上只改指定处：原有版式、配色、其余页面都留着（不是重出一份）。"
    "edits 清单每条选一种：① `{\"find\":\"旧文字\",\"repl\":\"新文字\"}` 换文字"
    "（遍历所有页的文本框，跨字符块也能换，新字跟原字体）；"
    "② `{\"add\":{\"title\":\"新页标题\",\"bullets\":[\"要点一\",\"要点二\"]}}` 末尾补一页。"
    "改前自动备份，改完重开核对。要整份重做、换模板请用 ppt_write。",
    {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "要改的 .pptx"},
            "edits": {
                "type": "array",
                "description": "改法清单，按顺序一条条执行",
                "items": {
                    "type": "object",
                    "properties": {
                        "find": {"type": "string", "description": "要换掉的原文（不能带换行）"},
                        "repl": {"type": "string", "description": "换成什么（空字符串就是删掉）"},
                        "add": {"type": "object", "description": "末尾补一页",
                                "properties": {
                                    "title": {"type": "string"},
                                    "bullets": {"type": "array", "items": {"type": "string"}},
                                    "body": {"type": "string"},
                                }},
                    },
                },
            },
        },
        "required": ["path", "edits"],
    },
    group="doc",
    mode="write",
)
def ppt_patch(path: str, edits) -> str:
    f = resolve(path)
    if not f.is_file():
        return f"文件不存在：{f}（要新建 PPT 请用 ppt_write）"
    if f.suffix.lower() != PPTX:
        return f"{f.suffix.lower() or '无后缀'} 不能这样改：ppt_patch 只改 .pptx"

    if isinstance(edits, dict):
        edits = [edits]
    edits = [e for e in (edits or []) if isinstance(e, dict)]
    if not edits:
        return "edits 是空的：至少给一条改法（find/repl 或 add 一页）"

    why = _cant_write(f)
    if why:
        return why
    before = f.stat().st_size
    sk_before = _skeleton_of(f)
    bak = _fs._backup(f)
    try:
        done = _patch_pptx(f, edits)
    except ImportError as e:
        return f"本机缺依赖（{e.name}），PPT 改不了；可先用 run_python 装：pip install {e.name}"
    except PermissionError:
        return (f"写不进去：文件在这一瞬间被别的程序拿走了（多半是刚打开 PowerPoint）。"
                f"关掉它再让我改一次；备份在批次 "
                f"{Path(bak).relative_to(_fs.BACKUP_ROOT).parts[0] if bak else '无'}")
    except Exception as e:                  # noqa: BLE001
        return f"改 PPT 失败（文件没动过，备份在批次 " \
               f"{Path(bak).relative_to(_fs.BACKUP_ROOT).parts[0] if bak else '无'}）：{type(e).__name__}: {e}"

    posed = sum(1 for x in done if x.startswith("✓"))
    after = f.stat().st_size
    head = (f"已改 {f}（{size_text(before)} → {size_text(after)}，"
            f"{posed}/{len(edits)} 条落地）")
    if bak:
        head += f"，原文件已备份（批次 {Path(bak).relative_to(_fs.BACKUP_ROOT).parts[0]}）"
    body = head + "\n" + "\n".join("  " + x for x in done)

    landed = [e for e, x in zip(edits, done) if x.startswith("✓")]
    if not landed:
        return body + "\n一条都没落地：别对用户说改好了"
    try:
        re_lines = _recheck_pptx(f, landed)
    except Exception as e:                  # noqa: BLE001
        return body + f"\n（重开核对时出错：{type(e).__name__}: {e}，改了但没核上）"
    bad = [x for x in re_lines if x.startswith("✗")]
    okn = len(re_lines) - len(bad)
    body += f"\n重开核对：{okn}/{len(re_lines)} 条对得上" + ("（对不上的标了 ✗）" if bad else "")
    body += "\n" + "\n".join("  " + x for x in re_lines)
    sk = _skeleton_of(f)
    if sk_before and sk:
        bits = " · ".join(f"{k} {v}" for k, v in sk.items())
        diff = [f"{k} {sk[k] - sk_before.get(k, sk[k]):+d}" for k in sk
                if k in sk_before and sk[k] != sk_before[k]]
        body += "\n骨架：" + bits + "（与改前相比：" + ("、".join(diff) if diff else "无增减") + "）"
    body += "\n（原文件已改好并回读核对：到此为止，不用再另写一份修改记录 / 留痕文件）"
    return body
