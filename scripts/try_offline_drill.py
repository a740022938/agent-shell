r"""断网演练：本机那台真能不能顶上来干活。

断网后手只做了前半截（offline.py 会劝你切本机）。这一段补后半截：
把本机引擎（Strata 8080 或 llama.cpp 8686）真连上，跑一遍办公的活，量四件事——

  1. 首包多慢（本机冷首包是分钟级还是几十秒级）
  2. 活干不干成（删行 + 改金额 + 备注，合并格会不会被拆）
  3. 内存够不够（跑的时候整机吃了多少）
  4. 话多不多、会不会顺手写废话文件

跑法：venv\Scripts\python.exe scripts\try_offline_drill.py
前提：本机引擎已经起好（桌面启动器点过）。
不碰云端、不花额度；样本与产物只写 D:\agent-work\drill。
"""
import json
import socket
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import config, events, offline, tools   # noqa: E402
from core.agent import Agent                     # noqa: E402

BOX = Path("D:/agent-work/drill")
BOOK = "月度费用表.xlsx"
WEEK = "周报.docx"
checks = []


def chk(name, ok, detail=""):
    checks.append(bool(ok))
    print(("  ok  " if ok else "  NG  ") + name + (f"   [{detail}]" if detail else ""))


# ---------- 一、探本机是哪台、载了什么 ----------

def probe(cfg):
    """挑一台真起着、真载好模型的本机后端。"""
    cands = []
    for name, p in (cfg.get("providers") or {}).items():
        if not isinstance(p, dict):
            continue
        url = str(p.get("base_url") or "")
        if "127.0.0.1" not in url and "localhost" not in url:
            continue
        cands.append((name, url.rstrip("/"), str(p.get("api_key") or "")))
    for name, base, key in cands:
        try:
            req = urllib.request.Request(base + "/models",
                                         headers={"Authorization": "Bearer " + key})
            t0 = time.time()
            with urllib.request.urlopen(req, timeout=8) as r:
                data = json.loads(r.read().decode("utf-8"))
            ms = (time.time() - t0) * 1000
        except Exception as e:
            print(f"  探测 {name:<8} {base:<28} 连不上（{type(e).__name__}）")
            continue
        items = data.get("data") or []
        loaded = [m.get("id") for m in items
                  if str((m.get("status") or {}).get("value") or "").lower() == "loaded"]
        ids = [m.get("id") for m in items]
        print(f"  探测 {name:<8} {base:<28} 通（{ms:.0f}ms）· 列表 {ids} · 已载 {loaded}")
        if ids:
            return name, base, key, (loaded or ids)[0]
    return None


# ---------- 二、纯模型速度：首包与字速 ----------

def stream_once(base, key, model, prompt, max_tokens=160):
    body = json.dumps({"model": model, "stream": True, "max_tokens": max_tokens,
                       "messages": [{"role": "user", "content": prompt}]}).encode("utf-8")
    req = urllib.request.Request(base + "/chat/completions", data=body,
                                headers={"Authorization": "Bearer " + key,
                                         "Content-Type": "application/json"})
    t0 = time.time()
    first, n, out = None, 0, []
    with urllib.request.urlopen(req, timeout=900) as r:
        for raw in r:
            line = raw.decode("utf-8", "ignore").strip()
            if not line.startswith("data:"):
                continue
            payload = line[5:].strip()
            if payload == "[DONE]":
                break
            try:
                js = json.loads(payload)
            except Exception:
                continue
            piece = ((js.get("choices") or [{}])[0].get("delta") or {}).get("content") or ""
            if piece:
                if first is None:
                    first = time.time() - t0
                n += len(piece)
                out.append(piece)
    total = time.time() - t0
    tps = n / total if total else 0
    print(f"  首包 {first if first is None else round(first, 2)}s · "
          f"全量 {total:.1f}s · 约 {n} 字 · {tps:.1f} 字/秒")
    print("  回话：" + "".join(out)[:140].replace("\n", " "))
    return first, total, n, tps


# ---------- 三、内存 ----------

def mem_note(tag):
    try:
        import psutil
        vm = psutil.virtual_memory()
        mine = 0
        for pr in psutil.process_iter(["name", "memory_info"]):
            nm = (pr.info.get("name") or "").lower()
            if "strata" in nm or "llama" in nm:
                mine += pr.info["memory_info"].rss
        print(f"  [{tag}] 引擎进程合计 {mine / 1024 ** 3:.1f}G · "
              f"整机已用 {vm.used / 1024 ** 3:.1f}/{vm.total / 1024 ** 3:.1f}G（{vm.percent}%）")
        return mine / 1024 ** 3
    except Exception as e:
        print(f"  [{tag}] 内存没量到：{e}")
        return 0.0


# ---------- 四、造"同事发来的"样本 ----------

def _cjk(run, name="宋体"):
    from docx.oxml.ns import qn
    run.font.name = name
    run._element.rPr.rFonts.set(qn("w:eastAsia"), name)


def make_week():
    from docx.enum.table import WD_TABLE_ALIGNMENT
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Pt
    from docx import Document

    d = Document()
    d.sections[0].header.paragraphs[0].text = "某某公司 · 内部文件"
    title = d.add_paragraph()
    title.alignment = WD_ALIGN_PARAGRAPH.CENTER
    tr = title.add_run("十一月第二周工作周报")
    _cjk(tr)
    tr.font.size = Pt(16)
    tr.bold = True
    for line in ["本周完成情况：", "一、完成月度对账，差异两处已闭环。",
                 "二、梳理办公用品库存，补货一批。", "下周计划见附件。"]:
        p = d.add_paragraph()
        p.paragraph_format.first_line_indent = Pt(24)
        p.paragraph_format.line_spacing = 1.5
        r = p.add_run(line)
        _cjk(r)
        r.font.size = Pt(12)
    t = d.add_table(rows=4, cols=2)
    t.style = "Table Grid"
    t.alignment = WD_TABLE_ALIGNMENT.CENTER
    for i, txt in enumerate(["事项", "负责人"]):
        cell = t.rows[0].cells[i]
        cell.text = ""
        r = cell.paragraphs[0].add_run(txt)
        _cjk(r)
        r.bold = True
        cell.paragraphs[0].alignment = WD_ALIGN_PARAGRAPH.CENTER
    for i, (a, b) in enumerate([("对账", "王工"), ("补货", "李工"), ("周会", "张工")], start=1):
        t.rows[i].cells[0].text = a
        t.rows[i].cells[1].text = b
    d.save(str(BOX / WEEK))


def make_book():
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font

    wb = Workbook()
    ws = wb.active
    ws.title = "费用"
    ws["A1"] = "2026 年 11 月费用明细"
    ws.merge_cells("A1:F1")
    ws["A1"].font = Font(bold=True, size=14)
    ws["A1"].alignment = Alignment(horizontal="center")
    for i, h in enumerate(["项目", "预算", "实际", "差额", "负责人", "备注"], start=1):
        c = ws.cell(row=2, column=i, value=h)
        c.font = Font(bold=True)
        c.alignment = Alignment(horizontal="center")
    rows = [("房租", 4000, 4000, -200, "王工", ""),
            ("水电", 700, 620, 80, "李工", ""),
            ("办公用品", 300, 350, -50, "李工", ""),
            ("差旅", 1000, 1200, -200, "张工", ""),
            ("临时工工资", 800, 800, 0, "赵工", "待核")]
    for i, row in enumerate(rows, start=3):
        for j, v in enumerate(row, start=1):
            ws.cell(row=i, column=j, value=v)
    ws["A8"] = "合计"
    ws.merge_cells("A8:B8")
    ws["C8"] = "=SUM(C3:C7)"
    for col, w in zip("ABCDEF", (12, 10, 10, 8, 8, 14)):
        ws.column_dimensions[col].width = w
    for r in ws.iter_rows(min_row=3, max_row=8, min_col=2, max_col=4):
        for c in r:
            c.number_format = "#,##0"
    wb.save(str(BOX / BOOK))


# ---------- 五、驱动 Agent（和界面同一条路） ----------

def drive(cfg, text, tag, steps=20):
    cfg = dict(cfg)
    cfg["max_steps"] = steps
    cfg["ask_timeout"] = 15
    tools.configure(cfg)
    tools.load_all()
    evs = []
    ag = Agent(cfg, evs.append)
    ag.add_user(text)
    seen = []
    real = ag.client.stream

    def spy(messages, tool_schemas, *a, **kw):
        seen.append(len(tool_schemas or []))
        return real(messages, tool_schemas, *a, **kw)

    ag.client.stream = spy
    t0 = time.time()
    ag.run()
    dt = time.time() - t0
    said = "".join(e.get("text", "") for e in evs if e["type"] == events.DELTA)
    done = next((e for e in evs if e["type"] == events.DONE), {})
    used = [e.get("name") for e in evs if e["type"] == events.TOOL_CALL]
    print(f"  [{tag}] {dt:.1f}s · 请求 {len(seen)} 次 · 工具 {len(used)} 刀 · "
          f"收尾「{done.get('reason')}」")
    print(f"  [{tag}] 用了：{used}")
    print(f"  [{tag}] 回话：{(said or '')[:220].replace(chr(10), ' ')}")
    return ag, evs, seen, said, done, used, dt


def main():
    cfg = config.load()
    print(f"配置里的服务商：{cfg.get('provider')}")
    print("\n— 0. 断网提示现场实测（拿真环境问一句）—")
    try:
        raise socket.gaierror(11001, "getaddrinfo failed")
    except socket.gaierror as e:
        say = offline.hint(cfg, "deepseek", str(e), "https://api.deepseek.com/v1")
    print("  " + say.replace("\n", "\n  "))
    chk("断网提示里点了本机的名", ("本机" in say), say[:60])

    print("\n— 1. 探本机后端 —")
    got = probe(cfg)
    if not got:
        print("  本机一台都没通。先把桌面启动器点起来，再跑这一段。")
        return 2
    name, base, key, model = got
    cfg["provider"] = name
    cfg["providers"][name]["model"] = model
    config.apply_model_ctx(cfg, name, model)
    print(f"  就用：{name} / {model} · 窗口 {config.model_caps(cfg)}")
    print(f"  context：{cfg['context']}")

    print("\n— 2. 纯速度（一句话，测首包）—")
    stream_once(base, key, model, "用一句话回答：一加一等于几？", max_tokens=120)

    print("\n— 3. 造样本 —")
    BOX.mkdir(parents=True, exist_ok=True)
    for f in BOX.iterdir():
        if f.is_file():
            f.unlink()
    make_week()
    make_book()
    before = {f.name for f in BOX.iterdir()}
    print(f"  {BOX}：{sorted(before)}")
    mem_note("跑前")

    print("\n— 4. 真活一：改表（删行 + 改金额 + 备注）—")
    task1 = (f"改一下 {BOX / BOOK}：把「临时工工资」整行删掉；"
             f"把「房租」这一行的实际金额改成 3800，备注写「已核对」。改完说清改了哪几格。")
    ag1, evs1, seen1, said1, done1, used1, dt1 = drive(cfg, task1, "改表")
    mem_note("改表中")

    from openpyxl import load_workbook
    wb = load_workbook(str(BOX / BOOK))
    ws = wb["费用"]
    names = [str(ws.cell(row=r, column=1).value or "").strip() for r in range(3, 12)]
    chk("真用了 doc_patch", "doc_patch" in used1, used1[:6])
    chk("「临时工工资」那行没了", "临时工工资" not in names, names)
    rent = next((r for r in range(3, 12)
                 if str(ws.cell(row=r, column=1).value or "").strip() == "房租"), None)
    col = {str(ws.cell(row=2, column=i).value or "").strip(): i for i in range(1, 7)}
    chk("房租实际金额成了 3800",
        rent is not None and str(ws.cell(row=rent, column=col.get("实际", 3)).value).strip() == "3800",
        rent and (rent, ws.cell(row=rent, column=col.get("实际", 3)).value))
    chk("备注写上了「已核对」",
        rent is not None and "已核对" in str(ws.cell(row=rent, column=col.get("备注", 6)).value or ""))
    merged = {str(x) for x in ws.merged_cells.ranges}
    chk("合并大标题没被拆", "A1:F1" in merged, merged)
    chk("合计行的合并区跟着上移（A7:B7）", "A7:B7" in merged, merged)
    wb.close()

    print("\n— 5. 真活二：改文档（段尾补一句 + 改页眉）—")
    task2 = (f"改一下 {BOX / WEEK}：在最后补一段「本周无重大风险事项。」，格式跟上面的正文一样；"
             f"页眉里的「内部文件」改成「内部资料」。")
    ag2, evs2, seen2, said2, done2, used2, dt2 = drive(cfg, task2, "改文档")

    from docx import Document
    from docx.shared import Pt
    d = Document(str(BOX / WEEK))
    last = d.paragraphs[-1]
    chk("真用了 doc_patch", "doc_patch" in used2, used2[:6])
    chk("末段就是补的那句", last.text.strip() == "本周无重大风险事项。", last.text)
    run = last.runs[0] if last.runs else None
    chk("字体跟着正文（宋体）", run is not None and run.font.name == "宋体", run and run.font.name)
    chk("字号跟着正文（12pt）", run is not None and run.font.size == Pt(12))
    head = d.sections[0].header.paragraphs[0].text
    chk("页眉改成「内部资料」", "内部资料" in head, head)

    print("\n— 6. 废话文件 —")
    after = {f.name for f in BOX.iterdir()}
    extra = sorted(after - before - {BOOK, WEEK})
    chk("除了两件文件没多写别的", not extra, extra)
    print(f"  多出来的：{extra or '无'}")

    print("\n— 7. 汇总 —")
    print(f"  改表：{dt1:.0f}s / {len(seen1)} 请求 / {len(used1)} 刀 / 收尾 {done1.get('reason')}")
    print(f"  改文档：{dt2:.0f}s / {len(seen2)} 请求 / {len(used2)} 刀 / 收尾 {done2.get('reason')}")
    bad = sum(1 for v in checks if not v)
    print(f"\n断网演练：{len(checks) - bad}/{len(checks)} " + ("通过" if not bad else f"失败 {bad} 项"))
    print(f"产物在 {BOX}")
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())
