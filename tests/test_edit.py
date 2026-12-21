"""edit_file：按片段改，换行字节原样保留，出错不动盘。

用独立目录 data/edit-test，备份根也挪进沙盒，不动真备份树。
"""
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import config, tools, verify  # noqa: E402
from core.tools import registry  # noqa: E402
from core.tools.builtin import fs  # noqa: E402

checks = []


def check(name, ok, detail=""):
    checks.append(ok)
    print(("  OK  " if ok else "  FAIL") + f" {name}" + (f" — {detail}" if detail else ""))


def call(name, args):
    try:
        return registry.call(name, args)
    except Exception as e:                    # noqa: BLE001  越界之类的，测的就是它抛不抛
        return f"{type(e).__name__}: {e}"


def main():
    work = ROOT / "data" / "edit-test"
    bak = ROOT / "data" / "edit-test-bak"
    shutil.rmtree(work, ignore_errors=True)
    shutil.rmtree(bak, ignore_errors=True)
    work.mkdir(parents=True)
    fs.BACKUP_ROOT = bak

    cfg = config.load()
    cfg["work_dir"] = str(work)
    cfg["access"] = "full"
    tools.configure(cfg)
    tools.load_all()

    # ---- 1. 基本替换，CRLF 不许被改写 ----
    print("1. 基本替换")
    f = work / "a.txt"
    f.write_bytes("第一行\r\n第二行\r\n第三行\r\n".encode("utf-8"))
    r = call("edit_file", {"path": "a.txt", "old": "第二行", "new": "第二行（改）"})
    print("  ", r)
    raw = f.read_bytes()
    check("改对了", raw.decode("utf-8") == "第一行\r\n第二行（改）\r\n第三行\r\n", raw[:40])
    check("报出替换处数和行号", "1 处" in r and "第 2 行" in r, r)
    check("CRLF 一个没变", raw.count(b"\r\n") == 3 and raw.count(b"\n") == 3, raw)
    check("别处字节没动", raw.startswith("第一行\r\n".encode("utf-8")))

    # ---- 2. 备份可退 ----
    print("2. 备份与回退")
    baks = sorted(p for p in fs.BACKUP_ROOT.iterdir() if p.is_dir())
    check("产生备份批次", len(baks) == 1, f"{[b.name for b in baks]}")
    saved = baks[0] / "a.txt"
    check("备份是改之前那一版",
          saved.is_file() and saved.read_text(encoding="utf-8") == "第一行\n第二行\n第三行\n")
    r2 = call("restore_file", {"path": "a.txt"})
    check("restore_file 能退回", f.read_bytes().decode("utf-8") == "第一行\r\n第二行\r\n第三行\r\n", r2)

    # ---- 3. 多处命中：不写、报位置 ----
    print("3. 多处命中")
    before = f.read_bytes()
    r3 = call("edit_file", {"path": "a.txt", "old": "行", "new": "X"})
    print("  ", r3)
    check("拒绝并报次数", "3 次" in r3, r3)
    check("报出都在哪几行", "第 1、2、3 行" in r3, r3)
    check("文件一个字节没动", f.read_bytes() == before)

    # ---- 4. replace_all ----
    print("4. 全改")
    r4 = call("edit_file", {"path": "a.txt", "old": "行", "new": "X", "replace_all": True})
    print("  ", r4)
    check("三处全改", f.read_bytes().decode("utf-8") == "第一X\r\n第二X\r\n第三X\r\n", f.read_bytes())
    check("回执说 3 处", "3 处" in r4, r4)

    # ---- 5. expect 对不上就不动手 ----
    print("5. expect 护栏")
    before = f.read_bytes()
    r5 = call("edit_file", {"path": "a.txt", "old": "X", "new": "行", "expect": 5})
    check("命中数与预期不符就拒绝", "对不上" in r5 and f.read_bytes() == before, r5)

    # ---- 6. 找不到：给相近的行 ----
    print("6. 找不到原文")
    r6 = call("edit_file", {"path": "a.txt", "old": "第二 X", "new": "y"})
    print("  ", r6)
    check("说没找到、没动文件", "没找到这段原文" in r6 and f.read_bytes() == before)
    check("给出相近的行", "相近的有" in r6 and "第 2 行" in r6, r6)

    # ---- 7. 拒绝的几种输入 ----
    print("7. 不合理的输入")
    check("old 是空串就拒绝", "不能是空串" in call("edit_file", {"path": "a.txt", "old": "", "new": "x"}))
    check("old==new 就拒绝", "一模一样" in call("edit_file", {"path": "a.txt", "old": "X", "new": "X"}))
    check("文件不存在给出去路",
          "write_file" in call("edit_file", {"path": "nope.txt", "old": "a", "new": "b"}))
    check("越界路径被沙箱挡住",
          "PermissionError" in call("edit_file", {"path": "C:/Windows/evil.txt", "old": "a", "new": "b"}))

    # ---- 8. 二进制不碰 ----
    print("8. 二进制")
    binf = work / "bin.dat"
    binf.write_bytes(b"\xff\xfe\x00\x01abc")
    r8 = call("edit_file", {"path": "bin.dat", "old": "abc", "new": "x"})
    check("非 UTF-8 直接拒绝", "不是 UTF-8" in r8, r8)
    check("二进制原样没动", binf.read_bytes() == b"\xff\xfe\x00\x01abc")

    # ---- 9. new 给空串 = 删掉这段 ----
    print("9. 删除片段")
    g = work / "sub" / "b.txt"
    g.parent.mkdir(parents=True, exist_ok=True)
    g.write_text("保留\n删我\n保留", encoding="utf-8")
    r9 = call("edit_file", {"path": "sub/b.txt", "old": "删我\n", "new": ""})
    check("子目录里也能改", "已改" in r9 and g.read_text(encoding="utf-8") == "保留\n保留", r9)

    # ---- 10. 收尾自检接上了 ----
    print("10. 自检")
    ledger = []
    verify.note(ledger, "edit_file", {"path": "sub/b.txt", "old": "删我\n", "new": ""})
    v = verify.check(ledger, str(work), answer="改好了")
    check("自检核过（新片段在、旧片段没了）", v["ok"] and any("已改" in x for x in v["lines"]), v["lines"])
    ledger = []
    verify.note(ledger, "edit_file", {"path": "sub/b.txt", "old": "不存在", "new": "假的新内容"})
    v2 = verify.check(ledger, str(work), answer="改好了")
    check("没写成也能抓出来", not v2["ok"] and any("没有它说改成" in b for b in v2["bad"]), v2["bad"])

    ok = all(checks)
    print(f"\nedit_file 测试 {sum(checks)}/{len(checks)}:", "通过" if ok else "失败")
    shutil.rmtree(work, ignore_errors=True)
    shutil.rmtree(bak, ignore_errors=True)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
