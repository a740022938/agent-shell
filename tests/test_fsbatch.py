"""文件批处理的回归测试：改名 / 搬移 / 复制 / 退回去。

这是第一组**真改磁盘**的批量操作，所以测试的重点不是「功能对不对」，而是
「它有没有在不该动的时候动了」：

  1. **plan 必须一个字节都不改**——只是看一眼计划，磁盘就变了，那这个工具不能给人用
  2. **目标已存在默认不覆盖**——同名本来是 skip，如果偷偷覆盖了，用户的文件就没了
  3. **undo 要能真退回去**——清单写了却退不回去，比不给清单更坏（让人误以为有保险）
  4. **副本被改过就不许删**——回退不能把用户后来的编辑一起带走

所有测试在自己的临时目录里跑（不碰 D:\\agent-work），跑完清掉。

跑法：venv\\Scripts\\python.exe tests\\test_fsbatch.py
"""
from __future__ import annotations

import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core import fsbatch                              # noqa: E402
from core.tools import registry                       # noqa: E402

PASS = FAIL = 0
OLD_WORK = None


def ok(cond, what: str) -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {what}")
    else:
        FAIL += 1
        print(f"  FAIL  {what}")


def no_raise(fn, *a, **kw) -> str:
    try:
        fn(*a, **kw)
        return ""
    except Exception as e:                            # noqa: BLE001
        return f"{type(e).__name__}: {e}"


def snap(d: Path) -> dict:
    """目录快照：文件名 -> (大小, 修改时间)，用来证明「一个字节都没改」。"""
    out = {}
    for p in sorted(d.rglob("*")):
        if p.is_file():
            st = p.stat()
            out[str(p.relative_to(d))] = (st.st_size, st.st_mtime_ns)
    return out


def main() -> int:
    global OLD_WORK
    tmp = Path(tempfile.mkdtemp(prefix="fsb-"))
    OLD_WORK = registry.WORK_DIR
    registry.configure({"work_dir": str(tmp), "extra_roots": [], "access": "full"})

    src = tmp / "src"
    src.mkdir()
    for nm in ("IMG_001.jpg", "IMG_002.jpg", "note.txt"):
        (src / nm).write_text("x", encoding="utf-8")
    # 固定修改时间，模板 {mtime:%Y-%m} 才有得测
    old = time.mktime((2026, 3, 15, 10, 0, 0, 0, 0, -1))
    for p in src.iterdir():
        os.utime(p, (old, old))

    # ---------------------------------------------------------- 1. 模板
    print("\n[1] 模板渲染")
    v = fsbatch._vars_of(src / "IMG_001.jpg", 7, 30, src)
    ok(fsbatch.render("{stem}_新{ext}", v) == "IMG_001_新.jpg", "{stem} {ext} 能套")
    ok(fsbatch.render("图_{i:03}{ext}", v) == "图_007.jpg", "{i:03} 补零")
    ok(fsbatch.render("{i}_{n}_{total}", v) == "7_6_30", "i 从 1 起、n 从 0 起、total")
    ok(fsbatch.render("{mtime:%Y-%m}", v) == "2026-03", "mtime 能按月格式化")
    ok(fsbatch.render("{parent}", v) == "src", "{parent} 是上级目录名")
    ok(fsbatch.render("{size}", v) == "1", "{size} 是字节数")
    ok(fsbatch.render("原名不动.txt", v) == "原名不动.txt", "没有占位符就原样返回")
    ok(fsbatch.render("{stem}含{{花括号}}.txt", v) == "IMG_001含{花括号}.txt",
       "字面花括号按规矩双写，能出真花括号")
    msg = no_raise(fsbatch.render, "{stemm}.jpg", v)
    ok(msg != "" and "不认识" in msg, "写错占位符要报错并说明")
    ok("{stem}" in msg, "报错里把能用的占位符列出来")

    # ---------------------------------------------------------- 2. 挑文件
    print("\n[2] collect")
    root, files = fsbatch.collect(str(src), "*")
    ok(len(files) == 3, "默认挑出全部三个")
    ok(fsbatch.collect(str(src), "*.jpg")[1].__len__() == 2, "*.jpg 只两个")
    ok(len(fsbatch.collect(str(src), "*.jpg,*.txt")[1]) == 3, "逗号分隔多个模式")
    ok(len(fsbatch.collect(str(src), "*.jpg", limit=1)[1]) == 1, "limit 只挑一个")
    ok(no_raise(fsbatch.collect, str(tmp / "没有这个"), "*") != "", "目录不存在要报错")
    ok(no_raise(fsbatch.collect, str(src / "note.txt"), "*") != "", "给文件当目录要报错")
    (src / "deep").mkdir()
    (src / "deep" / "d.jpg").write_text("y", encoding="utf-8")
    ok(len(fsbatch.collect(str(src), "*.jpg", recursive=False)[1]) == 2, "不递归看不到子目录")
    ok(len(fsbatch.collect(str(src), "*.jpg", recursive=True)[1]) == 3, "递归能进子目录")
    (src / "deep" / "d.jpg").unlink()
    (src / "deep").rmdir()

    # ---------------------------------------------------------- 3. 参数把关
    print("\n[3] plan 的参数把关")
    ok(no_raise(fsbatch.plan, "delete", str(src)) != "", "不认识的 op 要报错")
    ok(no_raise(fsbatch.plan, "rename", str(src)) != "", "rename 不给 to 要报错")
    ok(no_raise(fsbatch.plan, "rename", str(src), to="{stem}{ext}", to_dir=str(tmp)) != "",
       "rename 给了 to_dir 要报错（要换目录用 move）")
    ok(no_raise(fsbatch.plan, "move", str(src)) != "", "move 不给 to_dir 要报错")
    ok(no_raise(fsbatch.plan, "copy", str(src), to_dir=str(tmp), on_exists="瞎写") != "",
       "不认识的 on_exists 要报错")

    # ---------------------------------------------------------- 4. 计划不动磁盘
    print("\n[4] plan 一个字节都不改")
    before = snap(tmp)
    p = fsbatch.plan("rename", str(src), pattern="*.jpg", to="照片_{i:03}{ext}")
    after = snap(tmp)
    ok(before == after, "出完计划，磁盘快照完全一样")
    ok(p["total"] == 2 and len(p["rows"]) == 2, "两条都在计划里")
    ok(all(r["state"] == "ok" for r in p["rows"]), "两条都是可执行状态")
    ok(Path(p["rows"][0]["dst"]).name == "照片_001.jpg", "第一条目标名对")
    ok(Path(p["rows"][1]["dst"]).name == "照片_002.jpg", "第二条目标名对")

    # ---------------------------------------------------------- 5. 冲突
    print("\n[5] 目标已存在怎么办")
    (src / "照片_001.jpg").write_text("占位", encoding="utf-8")
    p = fsbatch.plan("rename", str(src), pattern="IMG_001.jpg", to="照片_001{ext}")
    ok(p["rows"][0]["state"] == "conflict", "默认 skip：撞车记成 conflict")
    p = fsbatch.plan("rename", str(src), pattern="IMG_001.jpg", to="照片_001{ext}",
                     on_exists="rename")
    ok(p["rows"][0]["state"] == "ok", "on_exists=rename：改成别的名字继续")
    ok(Path(p["rows"][0]["dst"]).name == "照片_001(2).jpg", "改成 xxx(2).jpg")
    p = fsbatch.plan("rename", str(src), pattern="IMG_001.jpg", to="照片_001{ext}",
                     on_exists="overwrite")
    ok(p["rows"][0]["state"] == "ok" and "覆盖" in p["rows"][0]["note"],
       "on_exists=overwrite：允许覆盖，并在计划里说清")
    (src / "照片_001.jpg").unlink()

    # 改了等于没改
    p = fsbatch.plan("rename", str(src), pattern="note.txt", to="{name}")
    ok(p["rows"][0]["state"] == "same", "新名字和原名一样，标成 same")
    # 非法字符 / 空名
    p = fsbatch.plan("rename", str(src), pattern="note.txt", to="a:b{ext}")
    ok(p["rows"][0]["state"] == "bad", "名字里有冒号（Windows 不许），标成 bad")
    ok(no_raise(fsbatch.plan, "rename", str(src), pattern="note.txt", to="  ") != "",
       "模板是空白要报错")

    # 同一批两条撞到同一个目标
    p = fsbatch.plan("rename", str(src), pattern="*.jpg", to="同一个名字{ext}",
                     on_exists="rename")
    names = [Path(r["dst"]).name for r in p["rows"] if r["state"] == "ok"]
    ok(len(set(names)) == len(names), "批内也不许两个文件落到同一个名字")

    # 模板里带子目录：按年月归档靠的就是这一条
    p = fsbatch.plan("move", str(src), pattern="note.txt", to_dir=str(tmp / "归档2"),
                     to="{mtime:%Y-%m}/{name}")
    ok(p["rows"][0]["state"] == "ok", "模板里能带子目录（按年月归档）")
    ok(Path(p["rows"][0]["dst"]).parent.name == "2026-03", "子目录名套出了年月")
    ok(Path(p["rows"][0]["dst"]).name == "note.txt", "文件名没被路径带走")
    # 但不许往回跳
    p = fsbatch.plan("move", str(src), pattern="note.txt", to_dir=str(tmp / "归档3"),
                     to="../逃出去{ext}")
    ok(p["rows"][0]["state"] == "bad", "名字里用 .. 往回跳，直接判 bad")

    # ---------------------------------------------------------- 6. 真动
    print("\n[6] 真动 rename")
    p = fsbatch.plan("rename", str(src), pattern="*.jpg", to="照片_{i:03}{ext}")
    res = fsbatch.run(p)
    ok(len(res["done"]) == 2 and not res["failed"], "两条都动了")
    ok((src / "照片_001.jpg").exists() and (src / "照片_002.jpg").exists(),
       "磁盘上真是新名字")
    ok(not (src / "IMG_001.jpg").exists(), "老名字没了")
    ok(res["undo"] and Path(res["undo"]).exists(), "留下了退回清单")
    undo_json = Path(res["undo"]).read_text(encoding="utf-8")
    ok("IMG_001.jpg" in undo_json and "照片_001.jpg" in undo_json, "清单里记了原路")

    # ---------------------------------------------------------- 7. 退回去
    print("\n[7] undo")
    u = fsbatch.undo(res["undo"])
    ok(len(u["restored"]) == 2 and not u["failed"], "两条都退回去了")
    ok((src / "IMG_001.jpg").exists() and not (src / "照片_001.jpg").exists(),
       "改名的真退回了原名")
    Path(res["undo"]).unlink()

    # ---------------------------------------------------------- 8. move
    print("\n[8] move 保留目录结构")
    dst_root = tmp / "归档"
    (src / "a").mkdir()
    (src / "a" / "x.jpg").write_text("1", encoding="utf-8")
    (src / "b").mkdir()
    (src / "b" / "y.jpg").write_text("2", encoding="utf-8")
    p = fsbatch.plan("move", str(src), pattern="*.jpg", recursive=True,
                     to_dir=str(dst_root), to="{rel_parent}_{stem}{ext}")
    res = fsbatch.run(p)
    ok(len(res["done"]) >= 2, "子目录里的也搬了")
    ok((dst_root / "a" / "a_x.jpg").exists(), "递归搬移保留了原来的子目录")
    ok((dst_root / "b" / "b_y.jpg").exists(), "第二个子目录也在")
    u = fsbatch.undo(res["undo"])
    ok((src / "a" / "x.jpg").exists() and not (dst_root / "a" / "a_x.jpg").exists(),
       "搬移能原路退回")
    Path(res["undo"]).unlink()

    # ---------------------------------------------------------- 9. copy
    print("\n[9] copy 与「被改过就不删」")
    out_dir = tmp / "副本"
    p = fsbatch.plan("copy", str(src), pattern="note.txt", to_dir=str(out_dir))
    res = fsbatch.run(p)
    ok((out_dir / "note.txt").exists(), "复制出来了")
    ok((src / "note.txt").exists(), "原文件还在")
    # 改一下副本，再回退，应该保住它
    time.sleep(0.01)
    (out_dir / "note.txt").write_text("改过了", encoding="utf-8")
    new_t = time.time() + 5
    os.utime(out_dir / "note.txt", (new_t, new_t))
    u = fsbatch.undo(res["undo"])
    ok((out_dir / "note.txt").exists(), "副本被改过，回退时没删它")
    ok(any("改过" in k["why"] for k in u["kept"]), "并且说明了为什么没删")
    Path(res["undo"]).unlink()

    # ---------------------------------------------------------- 10. 越界
    print("\n[10] 沙箱")
    outside = Path(tempfile.mkdtemp(prefix="fsb-out-"))
    msg = no_raise(fsbatch.plan, "copy", str(src), to_dir=str(outside))
    ok(msg != "" and "越界" in msg, "往工作目录外搬，直接拒绝")
    ok(no_raise(fsbatch.undo, str(tmp / "没有这份清单.json")) != "", "回退清单不存在要报错")

    # ---------------------------------------------------------- 11. 说人话
    print("\n[11] 工具层报告能看清「去了哪个子目录」")
    from core.tools.builtin import fsbatch as fs_tool
    txt = fs_tool.fs_batch(op="move", from_dir=str(src), pattern="note.txt",
                           to_dir=str(tmp / "说人话"), to="{mtime:%Y-%m}/{name}")
    ok("2026-03" in txt, "计划里能看见年月子目录，不会被写成原地改名")
    ok("一个文件都没动" in txt, "计划末尾明说没动文件")
    ok(str(tmp / "说人话") in txt, "目标目录单独写一行")
    ok(not (tmp / "说人话").exists(), "说好的不动就真没建目录")

    txt = fs_tool.fs_batch(op="copy", from_dir=str(src), pattern="note.txt",
                           to_dir=str(tmp / "说人话"), to="{mtime:%Y-%m}/{name}", apply=True)
    ok("退回清单" in txt and "2026-03\\note.txt" in txt, "真动的报告里带上相对路径")
    undo_line = [ln for ln in txt.splitlines() if ln.startswith("退回清单")]
    if undo_line:
        up = undo_line[0].split("：", 1)[-1].strip()
        t2 = fs_tool.fs_batch(undo=up)
        ok("退回去" in t2 and "副本" not in t2.splitlines()[0], "退回报告说清退了几条")
        Path(up).unlink(missing_ok=True)
        ok(not (tmp / "说人话" / "2026-03" / "note.txt").exists(), "副本真删掉了")
    else:
        ok(False, "报告里应该有退回清单那一行")

    # ---------------------------------------------------------- 12. 产物目录图片补标记
    print("\n[12] 拷进产物目录的图片登记成产物卡")
    from core import config as cfg_mod
    from core import artifacts as art_mod
    old_data_dir = cfg_mod.DATA_DIR
    cfg_mod.DATA_DIR = tmp
    try:
        art_dir = tmp / "artifacts" / "sess-demo"
        (src / "pic.png").write_bytes(b"\x89PNG\r\n\x1a\n")
        t_img = fs_tool.fs_batch(op="copy", from_dir=str(src), pattern="pic.png",
                                 to_dir=str(art_dir), apply=True)
        marked = [ln[len(art_mod.MARK):].strip()
                  for ln in t_img.splitlines() if ln.startswith(art_mod.MARK.strip())]
        ok(len(marked) == 1 and Path(marked[0]).name == "pic.png"
           and Path(marked[0]).parent == art_dir,
           "产物目录里的图片补一行 __ART__ 标记")

        t_txt = fs_tool.fs_batch(op="copy", from_dir=str(src), pattern="note.txt",
                                 to_dir=str(art_dir), apply=True)
        ok(not any(ln.startswith(art_mod.MARK.strip()) for ln in t_txt.splitlines()),
           "非图片产物不补标记")
    finally:
        cfg_mod.DATA_DIR = old_data_dir

    print(f"\n{'=' * 46}\n  PASS {PASS}   FAIL {FAIL}\n{'=' * 46}")
    registry.configure({"work_dir": str(OLD_WORK)})
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
