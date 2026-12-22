"""磁盘清理插头：扫描、判定、删除的三道关。

不扫真盘（那要几秒，回归里不该有），全是纯逻辑 + 一个自建目录：
  表   —— 3 个工具、名字唯一、clean 的 ids 是必填
  数   —— 字节转人话、编号解析（逗号/空格/井号/all）
  关   —— 系统目录硬拦，临时目录放行；keep / info 点名了也不删
  单   —— 清单写读一致；预演真的什么都没删；真删进的是回收站而不是硬删

跑法：venv\\Scripts\\python.exe tests\\test_disk.py
"""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

_spec = importlib.util.spec_from_file_location("disk_server",
                                               ROOT / "mcp" / "disk_server.py")
dk = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(dk)

PASS = FAIL = 0


def ok(cond, what: str) -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ok   {what}")
    else:
        FAIL += 1
        print(f"  FAIL {what}")


def eq(got, want, what: str) -> None:
    ok(got == want, f"{what}（拿到 {got!r}，应是 {want!r}）" if got != want else what)


def raises(fn, what: str, needle: str = "") -> None:
    try:
        fn()
    except Exception as e:                                   # noqa: BLE001
        ok(needle in str(e) if needle else True,
           f"{what} → {type(e).__name__}: {str(e)[:60]}")
    else:
        ok(False, f"{what}（本该报错，没报）")


# ---------------------------------------------------------------- 表

print("\n== 工具表 ==")
names = [t["name"] for t in dk.TOOLS]
eq(len(names), 3, "三个工具")
eq(len(set(names)), 3, "名字不重复")
ok(set(names) == {"scan", "clean", "open_folder"}, "扫 / 清 / 开目录")
for t in dk.TOOLS:
    ok(bool(t["description"]) and len(t["description"]) > 20, f"{t['name']} 有像样的说明")
    ok(t["parameters"]["type"] == "object", f"{t['name']} schema 是 object")
eq(dk.BY_NAME["clean"]["parameters"]["required"], ["ids"], "clean 必须给编号")
eq(dk.BY_NAME["scan"]["parameters"]["required"], [], "scan 不用参数")
ok("write" not in json.dumps(dk.BY_NAME["scan"]["parameters"]), "scan 参数里没有写动作")

print("\n== 字节转人话 ==")
eq(dk._size(0), "0", "0")
eq(dk._size(512), "512 B", "512 字节")
eq(dk._size(1024), "1.0 KB", "1 KB")
eq(dk._size(1536 * 1024), "1.5 MB", "1.5 MB")
eq(dk._size(3 * 1024 ** 3), "3.0 GB", "3 GB")
ok(dk._size(200 * 1024 ** 4).endswith("TB"), "上 TB 不崩")

print("\n== 编号解析 ==")
eq(dk._parse_ids("1,2,5"), [1, 2, 5], "逗号")
eq(dk._parse_ids("1 3 7"), [1, 3, 7], "空格")
eq(dk._parse_ids("#4,#9"), [4, 9], "带井号")
eq(dk._parse_ids([2, 3]), [2, 3], "数组")
eq(dk._parse_ids(7), [7], "单个数字")
eq(dk._parse_ids("all"), "all", "all")
eq(dk._parse_ids("全部"), "all", "全部")
raises(lambda: dk._parse_ids("abc"), "字母不是编号", "不是编号")
raises(lambda: dk._parse_ids(""), "空串报错")
raises(lambda: dk._parse_ids(None), "不给报错", "要删哪些")

print("\n== 保护关 ==")
_L = os.environ.get("LOCALAPPDATA", "")
for bad in (r"C:\Windows", r"C:\Windows\System32", r"C:\Windows\System32\drivers",
            r"C:\Users", r"C:\Users\user", r"C:\Program Files\Git",
            r"C:\ProgramData\Microsoft", r"c:\windows\temp\..\system32"):
    ok(not dk._guarded(bad), f"拦住 {bad}")
for good in (r"C:\Windows\Temp",
             os.path.join(_L, "Temp"),
             os.path.join(_L, "CrashDumps")):
    ok(dk._guarded(good), f"放行 {good}")

# ---------------------------------------------------------------- 目录算大小

print("\n== 算目录大小 ==")
box = tempfile.mkdtemp(prefix="disk-test-")
try:
    sub = os.path.join(box, "sub")
    os.makedirs(sub)
    for i in range(5):
        with open(os.path.join(sub, f"f{i}.bin"), "wb") as f:
            f.write(b"x" * 1000)
    got, files, errs = dk._dir_size(box)
    eq(got, 5000, "五个 1000 字节文件")
    eq(files, 5, "文件数")
    eq(errs, 0, "没有错误")

    # 空目录也要能给 0，不炸
    empty = os.path.join(box, "empty")
    os.makedirs(empty)
    eq(dk._dir_size(empty)[0], 0, "空目录是 0")
    ok(dk._dir_size(os.path.join(box, "不存在"))[0] == 0, "不存在的路径返回 0 不崩")

    # ------------------------------------------------------------ 清单与删除
    print("\n== 清单写读 ==")
    dk.REPORT_DIR = os.path.join(box, "reports")
    dk.LAST = os.path.join(dk.REPORT_DIR, "last-scan.json")
    os.makedirs(dk.REPORT_DIR, exist_ok=True)

    victim = os.path.join(box, "垃圾目录")
    os.makedirs(victim)
    with open(os.path.join(victim, "a.tmp"), "wb") as f:
        f.write(b"y" * 4096)
    sysdir = os.path.join(box, "别动")

    items = [
        {"id": 1, "path": victim, "kind": "测试垃圾", "judge": "del",
         "note": "", "bytes": 4096, "files": 1, "errors": 0},
        {"id": 2, "path": sysdir, "kind": "组件库", "judge": "keep",
         "note": "", "bytes": 10 ** 9, "files": 0, "errors": 0},
        {"id": 3, "path": os.path.join(box, "大目录"), "kind": "大目录", "judge": "info",
         "note": "", "bytes": 10 ** 10, "files": 0, "errors": 0},
    ]
    with open(dk.LAST, "w", encoding="utf-8") as f:
        json.dump({"when": "2026-12-20 23:00:00", "items": items}, f,
                  ensure_ascii=False, indent=1)

    last = dk._load_last()
    eq(len(last["items"]), 3, "读回三条")
    eq(last["items"][0]["path"], victim, "路径对")

    print("\n== 预演什么都不删 ==")
    text, bad = dk.t_clean({"ids": "1", "dry_run": True})
    ok(os.path.isdir(victim), "预演后目录还在")
    ok("预演" in text and "什么都没删" in text, "回执说清了是预演")
    ok(not bad, "预演不算失败")

    print("\n== keep / info 点名也不删 ==")
    raises(lambda: dk.t_clean({"ids": "2", "dry_run": False}), "keep 被拒", "只报不删")
    raises(lambda: dk.t_clean({"ids": "3", "dry_run": False}), "info 被拒", "只报不删")
    raises(lambda: dk.t_clean({"ids": "1,3", "dry_run": False}), "混着也不给删", "只报不删")
    ok(os.path.isdir(victim), "被拒之后目录还在")

    print("\n== all 只取 del + ask ==")
    text, bad = dk.t_clean({"ids": "all", "dry_run": True})
    ok("1 处" in text or "#1" in text, "all 里包含 del 那条")
    ok("#2" not in text and "#3" not in text, "all 里不含 keep 和 info")

    print("\n== 真删走回收站 ==")
    text, bad = dk.t_clean({"ids": "1", "dry_run": False})
    ok(not os.path.exists(victim), "目录真没了")
    ok("回收站" in text, "回执说进了回收站，没说永久删除")
    ok(not bad, "真删成功")

    print("\n== 删过的从清单里划掉 ==")
    after = dk._load_last()
    ok(all(i["id"] != 1 for i in after["items"]), "清单里不再有 #1")

    print("\n== 报告文件 ==")
    rep = dk._write_report(items, 1.23, "junk")
    ok(os.path.isfile(rep), "报告落盘了")
    body = Path(rep).read_text(encoding="utf-8")
    ok("磁盘扫描" in body and victim in body, "报告里有条目")
    ok("只看不动" in body, "报告里带 info 这一档")

    print("\n== 没扫过就 clean ==")
    os.remove(dk.LAST)
    raises(lambda: dk.t_clean({"ids": "1"}), "先 scand 再 clean", "还没扫过")
finally:
    dk.REPORT_DIR = os.environ.get("CLEAN_REPORT_DIR", r"D:\agent-shell\data\clean")
    dk.LAST = os.path.join(dk.REPORT_DIR, "last-scan.json")
    shutil.rmtree(box, ignore_errors=True)


print(f"\n结果: {PASS} 过 / {FAIL} 挂")
sys.exit(1 if FAIL else 0)
