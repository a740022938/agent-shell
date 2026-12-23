"""zip_pack / zip_extract：打包与解包，含 zip-slip 与编码的几道暗门。

真造假包来打：越界条目、GBK 名字、同名冲突，一条不落。
"""
import shutil
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import config, tools, verify  # noqa: E402
from core.tools import registry  # noqa: E402
from core.tools.builtin import fs, pack  # noqa: E402

checks = []


def check(name, ok, detail=""):
    checks.append(ok)
    print(("  OK  " if ok else "  FAIL") + f" {name}" + (f" — {detail}" if detail else ""))


def call(name, args):
    try:
        return registry.call(name, args)
    except Exception as e:                    # noqa: BLE001
        return f"{type(e).__name__}: {e}"


def main():
    work = ROOT / "data" / "zip-test"
    bak = ROOT / "data" / "zip-test-bak"
    shutil.rmtree(work, ignore_errors=True)
    shutil.rmtree(bak, ignore_errors=True)
    work.mkdir(parents=True)
    fs.BACKUP_ROOT = bak

    cfg = config.load()
    cfg["work_dir"] = str(work)
    cfg["access"] = "full"
    tools.configure(cfg)
    tools.load_all()

    (work / "a.txt").write_text("A", encoding="utf-8")
    (work / "sub").mkdir()
    (work / "sub" / "b.txt").write_text("B", encoding="utf-8")

    # ---- 1. 打包：文件 + 目录 ----
    print("1. 打包")
    r = call("zip_pack", {"path": "out.zip", "items": ["a.txt", "sub"]})
    print("  ", r)
    z = work / "out.zip"
    check("包生成了", z.is_file() and zipfile.is_zipfile(z), r)
    with zipfile.ZipFile(z) as zf:
        names = sorted(zf.namelist())
    check("包内路径保留目录结构", names == ["a.txt", "sub/b.txt"], names)
    check("回执报条数", "2 个文件" in r, r)
    check("回执列了前几条", "前几条" in r, r)

    # ---- 2. 只给一个目录：目录名要留下 ----
    print("2. 只打一个目录")
    r2 = call("zip_pack", {"path": "仅目录.zip", "items": ["sub"]})
    with zipfile.ZipFile(work / "仅目录.zip") as zf:
        names2 = zf.namelist()
    check("目录名留在包里", names2 == ["sub/b.txt"], names2)

    # ---- 3. root 指定基准 ----
    print("3. root")
    r3 = call("zip_pack", {"path": "根.zip", "items": ["sub"], "root": "sub"})
    with zipfile.ZipFile(work / "根.zip") as zf:
        names3 = zf.namelist()
    check("按 root 剥掉外层", names3 == ["b.txt"], names3)

    # ---- 4. 找不到的条目：照样打其余的，回执明说 ----
    print("4. 缺条目")
    r4 = call("zip_pack", {"path": "部分.zip", "items": ["a.txt", "没这个.txt"]})
    check("其余照打", "1 个文件" in r4, r4)
    check("没找到的列出来", "没找到" in r4 and "没这个.txt" in r4, r4)

    # ---- 5. 一个有效路径都没有 ----
    print("5. 空清单")
    r5 = call("zip_pack", {"path": "空.zip", "items": ["都没有.txt"]})
    check("老实说没得打", "没有可打包的文件" in r5, r5)
    check("不落空包", not (work / "空.zip").exists())

    # ---- 6. 覆盖开关与备份 ----
    print("6. 覆盖")
    r6 = call("zip_pack", {"path": "out.zip", "items": ["a.txt"], "overwrite": False})
    check("overwrite=false 不覆盖", "没覆盖" in r6, r6)
    r6b = call("zip_pack", {"path": "out.zip", "items": ["a.txt"]})
    check("覆盖时先备份原包", "原包已备份" in r6b, r6b)

    # ---- 7. 解包：默认在旁边建同名文件夹 ----
    print("7. 解包")
    call("zip_pack", {"path": "放.zip", "items": ["a.txt", "sub"]})
    r7 = call("zip_extract", {"path": "放.zip"})
    print("  ", r7)
    d = work / "放"
    check("默认目录是 zip 同名", d.is_dir() and (d / "a.txt").is_file(), r7)
    check("内容原样", (d / "a.txt").read_text(encoding="utf-8") == "A"
          and (d / "sub" / "b.txt").read_text(encoding="utf-8") == "B")
    check("回执报解出几个", "2 个文件" in r7, r7)

    # ---- 8. zip-slip：越界条目一条都不许写 ----
    print("8. 越界条目")
    evil = work / "evil.zip"
    with zipfile.ZipFile(evil, "w") as zf:
        zf.writestr("好.txt", "ok")
        zf.writestr("../逃出去.txt", "bad")
        zf.writestr("sub/../../../更远.txt", "bad")
        zf.writestr("/绝对路径.txt", "bad")
        zf.writestr("C:/盘符.txt", "bad")
    r8 = call("zip_extract", {"path": "evil.zip", "dest": "safe"})
    print("  ", r8)
    out = work / "safe"
    check("正常的照解", (out / "好.txt").is_file(), r8)
    check("越界的一个没写", not (work / "逃出去.txt").exists()
          and not (work / "更远.txt").exists()
          and not (work / "绝对路径.txt").exists()
          and not Path("C:/盘符.txt").exists())
    check("回执报挡下几个", "可疑条目" in r8 and "4" in r8, r8)

    # ---- 9. 同名：默认跳过，overwrite 才覆盖 ----
    print("9. 同名冲突")
    (out / "好.txt").write_text("旧内容", encoding="utf-8")
    r9 = call("zip_extract", {"path": "evil.zip", "dest": "safe"})
    check("默认跳过同名", (out / "好.txt").read_text(encoding="utf-8") == "旧内容" and "跳过" in r9, r9)
    r9b = call("zip_extract", {"path": "evil.zip", "dest": "safe", "overwrite": True})
    check("overwrite=true 才覆盖", (out / "好.txt").read_text(encoding="utf-8") == "ok", r9b)

    # ---- 10. limit：防十万个条目 ----
    print("10. 条目上限")
    many = work / "many.zip"
    with zipfile.ZipFile(many, "w") as zf:
        for i in range(5):
            zf.writestr(f"f{i}.txt", str(i))
    r10 = call("zip_extract", {"path": "many.zip", "dest": "限", "limit": 2})
    got = sorted(p.name for p in (work / "限").glob("*"))
    check("只解到上限为止", len(got) == 2, got)
    check("回执说跳过了", "跳过" in r10, r10)

    # ---- 11. 不支持的格式 ----
    print("11. 不支持的格式")
    r11 = call("zip_extract", {"path": "a.txt"})
    check("老实说格式不认", "支持的压缩格式" in r11, r11)

    # ---- 11b. 真 7z 解包（py7zr 开源纯 Python）----
    print("11b. 7z 解包")
    import py7zr

    seven = work / "seven-src"
    seven.mkdir()
    (seven / "甲.txt").write_text("甲内容", encoding="utf-8")
    (seven / "sub").mkdir()
    (seven / "sub" / "乙.txt").write_text("乙内容", encoding="utf-8")
    arc7 = work / "demo.7z"
    with py7zr.SevenZipFile(str(arc7), "w") as z:
        z.writeall(str(seven), "包内")
    r7 = call("zip_extract", {"path": "demo.7z", "dest": "seven-out"})
    o7 = work / "seven-out"
    check("7z 解出两个文件",
          (o7 / "包内" / "甲.txt").is_file() and (o7 / "包内" / "sub" / "乙.txt").is_file(), r7)
    check("7z 内容原样",
          (o7 / "包内" / "甲.txt").read_text(encoding="utf-8") == "甲内容"
          and (o7 / "包内" / "sub" / "乙.txt").read_text(encoding="utf-8") == "乙内容")
    check("7z 回执报条数", "2 个文件" in r7, r7)

    # 同名：默认跳过，overwrite 才覆盖
    r7b = call("zip_extract", {"path": "demo.7z", "dest": "seven-out"})
    check("7z 同名默认跳过", "跳过" in r7b, r7b)
    r7c = call("zip_extract", {"path": "demo.7z", "dest": "seven-out", "overwrite": True})
    check("7z overwrite 覆盖", "跳过" not in r7c, r7c)

    # 越界条目：7z 里塞 ../，一个都不许写出去
    evil7 = work / "evil.7z"
    with py7zr.SevenZipFile(str(evil7), "w") as z:
        z.write(str(seven / "甲.txt"), "ok.txt")
        z.write(str(seven / "甲.txt"), "../逃.txt")
    r7e = call("zip_extract", {"path": "evil.7z", "dest": "safe7"})
    check("7z 正常条目照解", (work / "safe7" / "ok.txt").is_file(), r7e)
    check("7z 越界没写出去", not (work / "逃.txt").exists(), r7e)
    check("7z 回执报挡下", "可疑条目" in r7e or "越界" in r7e, r7e)

    # 损坏 / 不是 7z 的假头
    (work / "bad.7z").write_bytes(b"7z\xbc\xaf\x27\x1c-not-real")
    r7d = call("zip_extract", {"path": "bad.7z"})
    check("损坏 7z 人话回执", "打不开" in r7d or "损坏" in r7d, r7d)

    # ---- 11c. rar 无开源后端 ----
    print("11c. rar")
    (work / "x.rar").write_bytes(b"Rar!\x1a\x07")
    r11c = call("zip_extract", {"path": "x.rar"})
    check("rar 说明无开源后端", "rar" in r11c and "7-Zip" in r11c, r11c)

    # ---- 12. 两个内部函数的暗门 ----
    print("12. 名称与编码")
    check("正常相对路径放行", pack._safe_name("a/b.txt"))
    for bad in ("../x.txt", "a/../../x.txt", "/abs.txt", "C:/x.txt", "", "a/", "a\0b.txt"):
        check(f"拦下 {bad!r}", not pack._safe_name(bad))
    zi = zipfile.ZipInfo("x")
    zi.flag_bits = 0
    zi.filename = "中文.txt".encode("gbk").decode("cp437")
    check("GBK 名字能还原", pack._real_name(zi) == "中文.txt", pack._real_name(zi))

    # ---- 13. 自检：包可核，解包标"没核" ----
    print("13. 自检")
    ledger = []
    verify.note(ledger, "zip_pack", {"path": "out.zip"})
    verify.note(ledger, "zip_extract", {"path": "放.zip"})
    v = verify.check(ledger, str(work), answer="打好了")
    check("包记进产物账", any("out.zip" in x for x in v["lines"]), v["lines"])
    check("解包算「效果没法机核」不假装核过", v["opaque"] == 1, v["opaque"])

    ok = all(checks)
    print(f"\nzip 测试 {sum(checks)}/{len(checks)}:", "通过" if ok else "失败")
    shutil.rmtree(work, ignore_errors=True)
    shutil.rmtree(bak, ignore_errors=True)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
