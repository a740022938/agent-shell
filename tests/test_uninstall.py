"""卸载器的回归测试：不真卸任何软件，只钉「清点」这件事的每一处判断。

要钉死的错（每一条都能把人坑到）：

  1. **反向验收写反了**——验「命令跑得起来」等于把「装成功」当「卸成功」
  2. **把「有东西的键」当空壳删了**——一条值都不剩才算壳，有一条就不许动
  3. **只报最底层**——3.11 空了、3.11\\InstallPath 也空了，该报的是 3.11 那个父键
  4. **动 HKLM**——那不是当前用户的，删错一个键能影响开机
  5. **把有文件的目录清了**——只清「一个文件都没有」的树
  6. **卸载器认不出来还瞎猜参数**——猜不到就老实说「会弹窗等人点」

跑法：venv\\Scripts\\python.exe tests\\test_uninstall.py
"""
from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core import uninstall as un                       # noqa: E402

PASS = FAIL = 0


def ok(cond, what: str) -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {what}")
    else:
        FAIL += 1
        print(f"  FAIL  {what}")


# 一份「真的 reg query /s 输出」，尽量照原样抄（值名带空格那行是重点）
REG_SAMPLE = """
HKEY_CURRENT_USER\\Software\\Python\\PythonCore\\3.11
    (Default)    REG_SZ
    DisplayName    REG_SZ    Python 3.11.9 (64-bit)
    InstallPath    REG_SZ    D:\\agent-work\\dl\\pytest-py\\

HKEY_CURRENT_USER\\Software\\Python\\PythonCore\\3.11\\InstalledFeatures
    (Default)    REG_SZ

HKEY_CURRENT_USER\\Software\\Python\\PythonCore\\3.11\\PythonPath
    (Default)    REG_SZ    D:\\agent-work\\dl\\pytest-py
    PythonPath    REG_SZ    D:\\agent-work\\dl\\pytest-py\\Lib;D:\\agent-work\\dl\\pytest-py\\DLLs

End of search: 3 match(es) found.
"""

# 卸载之后的样子：值全被清了，键还挂着两个空子键（真机就是这样）
REG_AFTER = """
HKEY_CURRENT_USER\\Software\\Python\\PythonCore\\3.11

HKEY_CURRENT_USER\\Software\\Python\\PythonCore\\3.11\\InstalledFeatures

HKEY_CURRENT_USER\\Software\\Python\\PythonCore\\3.11\\PythonPath

End of search: 3 match(es) found.
"""


def main() -> int:
    # ---------------------------------------------------- 1. 静默参数按名字认
    print("\n[1] 卸载器类型 → 静默参数")
    ok(un.guess_silent(r"C:\App\unins000.exe") == "/VERYSILENT /NORESTART",
       "Inno 的 unins000.exe 用 /VERYSILENT /NORESTART")
    ok(un.guess_silent(r"C:\App\unins002.exe") == "/VERYSILENT /NORESTART",
       "unins002.exe 也算 Inno（编号会变）")
    ok(un.guess_silent(r"C:\App\uninstall.exe") == "/S", "NSIS 的 uninstall.exe 用 /S")
    ok(un.guess_silent(r"C:\App\setup.exe") == "",
       "认不出来的不给参数（猜错了只会弹个窗等人点，比瞎给更糟）")

    # ---------------------------------------------------- 2. 命令拼装
    print("\n[2] 命令拼装")
    tmp = Path(tempfile.mkdtemp(prefix="un-"))
    msi = tmp / "app.msi"
    msi.write_bytes(b"x")
    cmd, note = un.build(str(msi))
    ok(cmd.startswith("msiexec /x ") and "/qn" in cmd, "msi 走 msiexec /x 且默认 /qn")
    ok("卸载" in note, "说明里写清是卸载")

    exe = tmp / "unins000.exe"
    exe.write_bytes(b"x")
    cmd, note = un.build(str(exe))
    ok('"VERYSILENT' not in cmd and "/VERYSILENT" in cmd, "exe 卸载器自动带 Inno 参数")
    ok("猜的" in note, "猜的要说明白（卡住了人好换）")

    unknown = tmp / "setup.exe"
    unknown.write_bytes(b"x")
    cmd, note = un.build(str(unknown))
    ok("弹" in note, "认不出来就老实说会弹窗")

    ok(un.build(str(exe), silent="/S")[0].endswith("/S"),
       "给了 silent 就照给的来，不去猜")

    for bad, why in ((str(tmp / "nope.exe"), "卸载器不在这里"),
                     (str(tmp), "这是个文件夹")):
        try:
            un.build(bad)
            ok(False, f"该拦住：{why}")
        except un.UninstallError as e:
            ok(why in str(e), f"该拦住：{why}")
    try:
        un.build("")
        ok(False, "空路径该拦住")
    except un.UninstallError as e:
        ok("没给卸载器路径" in str(e), "空路径该拦住")

    # ---------------------------------------------------- 3. reg 输出解析
    print("\n[3] 解析 reg query /s")
    d = un.parse_reg(REG_SAMPLE)
    base = "hkey_current_user\\software\\python\\pythoncore\\3.11"
    ok(len(d) == 3, "三个键都解析出来了")
    ok(d[base]["values"] == ["(Default)", "DisplayName", "InstallPath"],
       "值名取对了（含 (Default)）")
    ok(d[base + "\\pythonpath"]["values"] == ["(Default)", "PythonPath"],
       "值名带空格也不切错")
    ok(all(v["name"].startswith("HKEY_") for v in d.values()), "键名保留原样大小写")

    ok(un.parse_reg("") == {}, "空输入不炸")
    ok(un.parse_reg("错误: 系统找不到指定的注册表项。") == {}, "报错文本不会被当成键")

    # ---------------------------------------------------- 4. 空壳判定（核心）
    print("\n[4] 空壳判定：什么样才算壳")
    da = un.parse_reg(REG_AFTER)
    before = {base: {"kind": "reg", "exists": True, "values": 6, "keys": d}}
    after = {base: {"kind": "reg", "exists": True, "values": 0, "keys": da}}
    sh = un.hollow(before, after)
    ok(len(sh) == 1, "三个空键只报一条（别报三条让人以为有三堆垃圾）")
    ok(sh and sh[0]["path"].lower() == base, "报的是最上层那个父键")
    ok(sh and sh[0]["before_values"] == 6, "记着卸之前它有 6 条值")

    # 还有值，而且值指向一个真的还在的东西 → 不是壳，别碰
    live_dir = tmp / "still_here"
    live_dir.mkdir()
    d_live = {base: {"name": base, "values": ["InstallPath"],
                     "data": {"InstallPath": str(live_dir)}}}
    after2 = {base: {"kind": "reg", "exists": True, "values": 1, "keys": d_live}}
    ok(un.hollow(before, after2) == [], "还有值且指向现存目录 → 不算壳，一律不动")

    # 真机第二种残留：值还在，可全是从前那个目录的旧路径（Python 3.11 卸完就这样）
    d_dangle = {base: {"name": base, "values": ["(Default)"],
                       "data": {"(Default)": "D:\\no\\such\\dir\\Lib\\;D:\\no\\such\\dir\\DLLs\\"}}}
    sh_d = un.hollow(before, {base: {"kind": "reg", "exists": True, "values": 1,
                                    "keys": d_dangle}})
    ok(len(sh_d) == 1 and sh_d[0]["shell"] == "dangling",
       "值还在但全指向已删的目录 → 判「悬空壳」")

    after3 = {base: {"kind": "reg", "exists": False, "values": 0, "keys": {}}}
    ok(un.hollow(before, after3) == [], "整个键都没了 → 干净，不用报")

    # 只有子键空、父键还挂着值：报子键（父键不能删）
    sub = base + "\\installedfeatures"
    d4 = {
        base: {"name": base, "values": ["DisplayName"],
               "data": {"DisplayName": str(live_dir)}},
        sub: {"name": sub, "values": []},
    }
    d4_before = {
        base: {"name": base, "values": ["DisplayName"],
               "data": {"DisplayName": str(live_dir)}},
        sub: {"name": sub, "values": ["(Default)"], "data": {"(Default)": str(live_dir)}},
    }
    sh4 = un.hollow({base: {"kind": "reg", "exists": True, "values": 2, "keys": d4_before}},
                    {base: {"kind": "reg", "exists": True, "values": 1, "keys": d4}})
    ok(len(sh4) == 1 and sh4[0]["path"].lower() == sub,
       "父键还有值 → 只报空的那个子键，不连父键一起删")

    # ---------------------------------------------------- 5. 目录空壳
    print("\n[5] 目录空壳")
    empty = tmp / "emptied" / "deep"
    empty.mkdir(parents=True)
    (empty.parent / "sub").mkdir()
    snap_b = {f"file:{tmp / 'emptied'}": {"files": 1139}}
    snap_a = {f"file:{tmp / 'emptied'}": {"kind": "file", "exists": True, "is_dir": True,
                                          "files": 0, "bytes": 0, "what": str(tmp / "emptied")}}
    sh5 = un.hollow(snap_b, snap_a)
    ok(len(sh5) == 1 and sh5[0]["kind"] == "dir", "目录还在但没文件 → 算壳")

    done, why = un.rmdir_tree(str(tmp / "emptied"))
    ok(done and not (tmp / "emptied").exists(), "空目录树真删掉了")

    keep = tmp / "keep"
    keep.mkdir()
    (keep / "a.dll").write_bytes(b"123")
    snap_a2 = {f"file:{keep}": {"kind": "file", "exists": True, "is_dir": True,
                                "files": 1, "bytes": 3, "what": str(keep)}}
    ok(un.hollow({}, snap_a2) == [], "还有文件的目录 → 不算壳")
    done, why = un.rmdir_tree(str(keep))
    ok(not done and "还有文件" in why, "有文件的目录拒删（宁可留一点垃圾）")
    ok((keep / "a.dll").exists(), "拒删之后文件还在")

    # ---------------------------------------------------- 6. 只动 HKCU
    print("\n[6] 清理范围：只动当前用户")
    ok(un.is_user_scope("HKCU\\Software\\Python"), "HKCU\\… 放行")
    ok(un.is_user_scope("HKEY_CURRENT_USER\\Software\\Python"), "HKEY_CURRENT_USER\\… 放行")
    ok(not un.is_user_scope("HKLM\\SOFTWARE\\Python"), "HKLM 拒绝")
    ok(not un.is_user_scope("HKEY_LOCAL_MACHINE\\SOFTWARE\\Python"), "HKEY_LOCAL_MACHINE 拒绝")
    done, why = un.delete_reg("HKLM\\SOFTWARE\\DefinitelyNotOurs")
    ok(not done and "拒绝" in why, "delete_reg 对 HKLM 直接拒，连命令都不发")

    # ---------------------------------------------------- 7. 反向验收
    print("\n[7] 反向验收：该没的真没了")
    gone_file = tmp / "gone.dll"
    live_file = tmp / "live.dll"
    live_file.write_bytes(b"x")
    ok(un.check_gone(f"file:{gone_file}")[0], "文件不在 → 通过")
    ok(not un.check_gone(f"file:{live_file}")[0], "文件还在 → 不通过")

    nokey = "HKCU\\Software\\__agent_shell_no_such_key__"
    ok(un.check_gone(f"reg:{nokey}")[0], "注册表键没有 → 通过")

    ok(un.check_gone("cmd:definitely_not_a_command_xyz --version")[0],
       "命令跑不起来 → 通过（这才是卸干净）")
    ok(not un.check_gone("cmd:cmd /c exit 0")[0], "命令还跑得起来 → 不通过")

    ok(un.check_gone("")[0], "没给 verify 不拦（但会说清只看退出码）")
    ok("只看卸载器" in un.check_gone("")[1], "没给 verify 时要说明白")
    bad_ok, bad_msg = un.check_gone("D:\\某个路径")
    ok(not bad_ok and "前缀" in bad_msg, "没写前缀的行要指出来怎么改")
    ok("还有东西在" in un.check_gone(f"file:{live_file}")[1], "不通过时的措辞是「还有东西在」")

    # ---------------------------------------------------- 8. 退出码
    print("\n[8] 退出码翻人话")
    ok("卸掉了" in un.explain(0), "0 = 卸掉了")
    ok("本来就没装" in un.explain(1605), "1605 = 本来就没装（等于已经干净）")
    ok("已经卸过了" in un.explain(1614), "1614 = 已经卸过了")
    ok("占用" in un.explain(1603), "1603 要提到文件被占用")
    ok("没有对照表" in un.explain(4242), "不认识的码不许编")

    # ---------------------------------------------------- 9. watch 的写法
    print("\n[9] watch 的写法")
    items = un.split_items("reg:HKCU\\Software\\A;file:D:\\B\n\nreg:HKCU\\Software\\C；file:D:\\E")
    ok(items == ["reg:HKCU\\Software\\A", "file:D:\\B",
                 "reg:HKCU\\Software\\C", "file:D:\\E"],
       "分号、中文分号、换行、空行都能切")

    # ---------------------------------------------------- 9b. own 的范围（真机血案）
    print("\n[9b] 清理范围只能由 own 决定")
    own = [r"reg:HKCU\Software\Python\PythonCore\3.11"]
    ok(un.in_scope(r"HKCU\Software\Python\PythonCore\3.11", "reg", own),
       "own 指定的那个键本身 → 在范围内")
    ok(un.in_scope(r"HKCU\Software\Python\PythonCore\3.11\PythonPath", "reg", own),
       "own 下面的子键 → 在范围内")
    ok(not un.in_scope(r"HKCU\Software\Python\PythonCore\3.12", "reg", own),
       "兄弟键 3.12 → 不在范围内（真机就是这里把活着的 3.12 删了）")
    ok(not un.in_scope(r"HKCU\Software\Python\PythonCore\3.110", "reg", own),
       "3.110 不是 3.11 的子键（前缀要卡在反斜杠上）")
    ok(not un.in_scope(r"HKCU\Software\Python\PythonCore", "reg", own),
       "父键不在 own 里面（范围只往下去）")
    ok(not un.in_scope(r"HKCU\Software\Python\PythonCore\3.11", "reg", []),
       "没给 own → 一律不在范围（所以一个都不清）")
    ok(un.in_scope(r"HKEY_CURRENT_USER\Software\Python\PythonCore\3.11", "reg",
                   [r"reg:HKCU\Software\Python\PythonCore\3.11"]),
       "HKCU 和 HKEY_CURRENT_USER 是同一个根（真机就栽在这一条上）")
    ok(un.is_user_scope("hkcu\\Software\\X"), "is_user_scope 认缩写")
    ok(un.is_user_scope("HKEY_CURRENT_USER\\Software\\X"), "is_user_scope 认全名")

    d1 = tmp / "own_dir"
    d2 = tmp / "other_dir"
    d1.mkdir()
    d2.mkdir()
    ok(un.in_scope(str(d1 / "sub"), "dir", [f"file:{d1}"]), "own 目录里的子目录 → 在范围")
    ok(not un.in_scope(str(d2), "dir", [f"file:{d1}"]), "别的目录 → 不在范围")

    # ---------------------------------------------------- 10. 快照不炸
    print("\n[10] 快照")
    snap = un.snapshot([f"file:{live_file}", f"file:{tmp}", f"reg:{nokey}", "junk:x"])
    ok(snap[f"file:{live_file}"]["files"] == 1, "单文件快照数出 1 个文件")
    ok(snap[f"file:{tmp}"]["files"] >= 1, "目录快照会往下数")
    ok(snap[f"reg:{nokey}"]["exists"] is False, "不存在的键 exists=False")
    ok(snap["junk:x"]["exists"] is None, "不认识的类型不炸（exists=None）")

    # ---------------------------------------------------- 11. 删之前必须备份
    print("\n[11] 删之前先备份（备份不成就别删）")
    TESTKEY = r"HKCU\Software\__agent_shell_un_test__"
    bak_dir = tmp / "bak"
    subprocess.run(f'reg add "{TESTKEY}\\sub" /v a /t REG_SZ /d 1 /f', shell=True,
                   capture_output=True)
    subprocess.run(f'reg add "{TESTKEY}" /v b /t REG_SZ /d 2 /f', shell=True,
                   capture_output=True)
    try:
        existed = subprocess.run(f'reg query "{TESTKEY}"', shell=True,
                                 capture_output=True).returncode == 0
        ok(existed, "测试键建起来了")

        bak, why = un.backup_reg(TESTKEY, bak_dir)
        ok(bak is not None and bak.exists() and bak.stat().st_size > 0,
           "备份文件真写出来了（有内容就算数）")
        text = bak.read_bytes().decode("utf-16", "replace") if bak else ""
        ok("HKEY_CURRENT_USER" in text.upper(), "备份里是真正的 .reg 内容（含键路径）")
        ok("agent_shell_un_test" in (bak.name if bak else ""),
           "文件名带着键名（事后翻得到是哪个键）")

        good, why = un.delete_reg(TESTKEY, bak_dir)
        ok(good, f"备份成功后允许删：{why[:40]}")
        gone = subprocess.run(f'reg query "{TESTKEY}"', shell=True,
                              capture_output=True).returncode != 0
        ok(gone, "键真没了")
        ok(bak.exists(), "备份还在（后悔能 import 回来）")

        # 备份失败 → 不许删
        bad_key = r"HKCU\Software\__agent_shell_no_such_key__"
        bak2, why2 = un.backup_reg(bad_key, bak_dir)
        ok(bak2 is None, "键不存在 → 导不出备份")
        ok("不动它" in why2, "备份失败时说明白「不动它」")
        no, why3 = un.delete_reg(bad_key, bak_dir)
        ok(not no and "不动它" in why3, "备份失败就不删（返回 false + 原因）")

        # 目录清理留账
        log_note = un.note_removed_dirs([str(tmp / "空目录A"), str(tmp / "空目录B")], bak_dir)
        log = bak_dir / "removed-dirs.log"
        ok(log.exists() and "空目录A" in log.read_text(encoding="utf-8"),
           "删过的空目录记了一笔账")
        ok("removed-dirs.log" in log_note, "账本路径会告诉人")
    finally:
        subprocess.run(f'reg delete "{TESTKEY}" /f', shell=True, capture_output=True)

    # ------------------------------------------------ 12. 没有卸载器时只清残留
    print("\n[12] 没卸载器：只按 own 认残留")
    RKEY = r"HKCU\Software\__agent_shell_res_test__"
    subprocess.run(f'reg delete "{RKEY}" /f', shell=True, capture_output=True)
    subprocess.run(f'reg add "{RKEY}\\sub" /f', shell=True, capture_output=True)
    subprocess.run(f'reg add "{RKEY}" /v dead /t REG_SZ /d "D:\\__no_such_dir__\\x.dll" /f',
                   shell=True, capture_output=True)
    try:
        hits = un.residue(un.snapshot([f"reg:{RKEY}"]))
        ok(len(hits) == 1 and hits[0]["path"].upper().endswith("__AGENT_SHELL_RES_TEST__"),
           f"父子都空只报父：判出一处 {[h['path'] for h in hits]}")
        ok(hits and hits[0]["shell"] == "dangling",
           "值全指向不存在的路径 → 悬空壳")

        # 有一条值指向真实存在的文件 → 父键就不是壳，不能动
        # （它里面那个空的子键还会被单独报出来——那是真残留，删它不伤父键）
        subprocess.run(f'reg add "{RKEY}" /v live /t REG_SZ /d '
                       f'"C:\\Windows\\notepad.exe" /f', shell=True, capture_output=True)
        hits2 = un.residue(un.snapshot([f"reg:{RKEY}"]))
        parent_gone = not any(h["path"].upper().endswith("__AGENT_SHELL_RES_TEST__")
                              for h in hits2)
        ok(parent_gone, f"有一条值指向现存文件 → 父键不算壳（不动），"
                        f"只剩空子键 {[h['path'] for h in hits2]}")

        # 整个键不存在 → 什么都不报（干净最理想）
        ok(un.residue(un.snapshot([r"reg:HKCU\Software\__agent_shell_no_such_at_all__"])) == [],
           "键压根不存在 → 不报残留")
    finally:
        subprocess.run(f'reg delete "{RKEY}" /f', shell=True, capture_output=True)

    # ===== 13. 控制台输出解码：三种编码都要认 =====
    print("\n== 13. 控制台输出解码（msiexec 是 UTF-16LE，reg 是 GBK）==")
    txt = "此操作只对目前安装的产品有效。"
    ok(un._decode(txt.encode("utf-16-le")) == txt,
       "UTF-16LE（无 BOM，msiexec 的真实格式）解回原文")
    ok(un._decode(b"\xff\xfe" + txt.encode("utf-16-le")) == txt, "带 BOM 的 UTF-16LE 也能解")
    ok(un._decode(txt.encode("utf-8")) == txt, "UTF-8 中文原样")
    ok(un._decode(txt.encode("gbk")) == txt, "GBK 中文原样")
    ok(un._decode(b"All done\n") == "All done\n", "纯 ASCII 原样")
    raw = bytes.fromhex("646bcd645c4fea53f95bee764d52895bc5888476a74ec1540967486502300a000d00")
    got = un._decode(raw)
    ok(got.startswith("此操作只对目前安装的产品有效"), f"真机抓到的原始字节 → {got!r}")
    ok(un._decode(b"") == "", "空输出 → 空串（不是 None）")
    ok(isinstance(un._decode(bytes(range(256))), str), "一串随便的二进制不会崩，只返回字符串")

    # ---------------------------------------------------- 8. 工具层：HKLM 要当面点破
    # 真机验过（data\tmp\probe_hklm.py）：护栏本身没问题（delete_reg 对 HKLM 直接拒、
    # 连备份都不做），但工具层原来闷着往下走，最后给一个「压根不存在」的 HKLM 键
    # 贴 ✅「注册表清了」——等于替用户认领了一件没干的事。
    print("\n[8] 工具层：HKLM 目标要当面说清，验收里要摘掉")
    from core import config as cfgmod
    from core import tools as tools_mod
    from core.tools.loader import load_builtin
    load_builtin()
    tools_mod.configure({"work_dir": str(tmp), "provider": "local",
                         "access": "full"})
    f = tools_mod.REGISTRY["uninstall_app"].func

    bak_dir = Path(cfgmod.data_dir("regbackups"))
    n_bak = len(list(bak_dir.glob("*.reg")))

    out = f(own="reg:HKLM\\SOFTWARE\\__probe_hklm__", clean=True,
            verify="reg:HKLM\\SOFTWARE\\__probe_hklm__")
    ok("一条都不动" in out, "HKLM 开头就点名「一条都不动」")
    ok("__probe_hklm__" in out, "HKLM 的键在报告里列出来了")
    ok("✅" not in out, "不给 HKLM 贴绿勾")
    ok("当成「已清理」" in out, "明说验不了、不许当成已清理")
    ok(len(list(bak_dir.glob("*.reg"))) == n_bak, "没为 HKLM 做备份")

    out2 = f(own="reg:HKCU\\Software\\__none__;reg:HKLM\\SOFTWARE\\__probe_x__",
             clean=True,
             verify="reg:HKCU\\Software\\__none__;reg:HKLM\\SOFTWARE\\__probe_x__")
    ok("✅" in out2, "混合时 HKCU 那份照样验收")
    ok("未处理" in out2 and "__probe_x__" in out2, "混合时 HKLM 那份标成未处理")

    out3 = f(own="reg:HKCU\\Software\\__none__", clean=True,
             verify="reg:HKCU\\Software\\__none__")
    ok("✅" in out3 and "一条都不动" not in out3, "纯 HKCU 的老路没被改坏")

    print(f"\n卸载器测试：{PASS} 通过 / {FAIL} 失败")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
