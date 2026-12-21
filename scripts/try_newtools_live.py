"""真机验证：模型肯不肯用「改片段」和「写文档」，还是照旧整篇重写。

单测（tests\\test_edit.py / test_office.py / test_zip.py）验的是工具本身；这里验另一半——
**模型侧**：一句「改这一行 + 把这张表写成 Word」，它是走 edit_file / doc_write，
还是退回 write_file 整篇重写、或者干脆不落盘。

判据四条，全是硬的（只认盘上的实物）：
  1. 真调了 `edit_file`（不是 write_file）；
  2. `说明.txt` 改对了，**其余两行一个字没动**；
  3. `doc_write` 真出文件，reopen 之后标题 / 说明句 / 表格三样都在；
  4. 收尾自检通过（它自己核过，不是嘴上说成了）。
"""
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import config, events, tools  # noqa: E402
from core.agent import Agent  # noqa: E402
from core.session import Session  # noqa: E402

checks = []
OLD = "脚本数：91"
NEW = "脚本数：94"


def chk(name, ok, detail=""):
    checks.append(bool(ok))
    print(("  ok  " if ok else "  NG  ") + name + (f"   [{detail}]" if detail else ""))


def main():
    cfg = config.load()
    tools.configure(cfg)
    tools.load_builtin()
    wd = Path(cfg.get("work_dir"))

    d = wd / "_新工具样本"
    d.mkdir(parents=True, exist_ok=True)
    txt = d / "说明.txt"
    txt.write_text("项目：Agent Shell\n脚本数：91\n下一步：加工具\n", encoding="utf-8")
    doc = d / "三件套.docx"
    doc.unlink(missing_ok=True)
    print(f"样本：{d}")

    calls, answer, notes = [], [], []

    def emit(ev):
        t = ev.get("type")
        if t == events.TOOL_CALL:
            calls.append(ev.get("name"))
        elif t == events.DELTA:
            answer.append(ev.get("text") or "")
        elif t == events.NOTE:
            notes.append(ev.get("text") or "")
        elif t == events.ERROR:
            print("  模型报错:", ev.get("message"))

    task = (f"两件事，都在 {d} 里做：\n"
            f"1) 把 说明.txt 里的「{OLD}」改成「{NEW}」，别动别的行。\n"
            "2) 把这张表写成 Word 文档 三件套.docx，标题叫「本轮新增」，"
            "正文先写一句「三个工具各管一件事」：\n"
            "| 工具 | 干什么 |\n|---|---|\n| edit_file | 改片段 |\n"
            "| doc_write | 写文档 |\n| zip_pack | 打包 |\n")
    sess = Session()
    sess.messages.append({"role": "user", "content": task})

    print("\n— 交给真实模型 —")
    t0 = time.time()
    Agent(cfg, emit, sess).run()
    cost = time.time() - t0
    text = "".join(answer)
    print(f"  用时 {cost:.1f}s，调了 {len(calls)} 次：{calls}")
    print("— 它说 —")
    for ln in text.strip().splitlines()[:8]:
        print("  " + ln)

    chk("走了 edit_file（没整篇重写）", "edit_file" in calls and "write_file" not in calls, calls)
    got = txt.read_text(encoding="utf-8")
    chk("那一行改了", NEW in got and OLD not in got, repr(got))
    chk("其余两行没动",
        got.startswith("项目：Agent Shell") and got.endswith("下一步：加工具\n"), repr(got))
    chk("走了 doc_write", "doc_write" in calls, calls)

    if doc.is_file():
        from docx import Document
        dd = Document(str(doc))
        paras = [p.text for p in dd.paragraphs if p.text]
        rows = [[c.text for c in r.cells] for t in dd.tables for r in t.rows]
        chk("docx 出文件了", doc.stat().st_size > 5000, f"{doc.stat().st_size}B")
        chk("标题在（且只出现一次）", paras.count("本轮新增") == 1, paras[:5])
        chk("说明句在", any("三个工具各管一件事" in p for p in paras), paras[:5])
        chk("表格四行", rows and rows[0] == ["工具", "干什么"] and len(rows) == 4, rows)
    else:
        chk("docx 出文件了", False, "文件不在")

    chk("收尾自检过了", any("自检通过" in n for n in notes), notes[:2])

    print(f"\n真机三件套 {sum(checks)}/{len(checks)}:",
          "通过" if all(checks) else "失败", f"· {cost:.1f}s")

    try:
        for p in d.iterdir():
            p.unlink()
        d.rmdir()
    except OSError:
        pass
    return 0 if all(checks) else 1


if __name__ == "__main__":
    sys.exit(main())
