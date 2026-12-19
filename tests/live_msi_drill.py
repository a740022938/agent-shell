"""真机演练：msi 装卸走一遍完整闭环（造样本 → 装 → 验 → 卸 → 验 → 再卸验 1605 → 收摊）。

**不进全量回归**（`regress.ps1` 不包含它）：它会真的装东西、动 HKCU、调 msiexec。
改完 `core/install.py` / `core/uninstall.py` 的 msi 分支之后，手动跑这一趟：

    venv\\Scripts\\python.exe tests\\live_msi_drill.py
    ... --keep        留着造出来的 msi（想自己拿 msiexec 玩）
    ... --msi 路径    用现成的 msi，不再造

为什么要现场造样本：这台机器（以及很多真实环境）账户不在 Administrators 组，
all-users 的 msi 一律装不动。per-user 的包（`ALLUSERS=2` + `MSIINSTALLPERUSER=1`）
才是能真跑的那条路，而这种包市面上不好找——`msilib` 标准库几行就能造一个。

注意 `msilib` 在 Python 3.13 已被移除，所以本脚本会自动找一个还带它的解释器
（优先 `py -3.12`）来造包；跑演练本身用当前解释器。
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core import install as inst          # noqa: E402
from core import uninstall as un          # noqa: E402

PASS = FAIL = 0

# 样本的身份：都用 drill 后缀，绝不和真实软件撞名
REG_KEY = r"HKCU\Software\LocalProbeDrill"
DIR_NAME = "LocalProbeDrill"
PAYLOAD = "probe.txt"

GENERATOR = r'''# -*- coding: utf-8 -*-
"""造一个最小 per-user msi：装进 %LOCALAPPDATA%\<dir>，并在 HKCU 写一条值。"""
import os
import sys

import msilib
from msilib import CAB, Directory, Feature, schema, sequence

out, dir_name, reg_sub, payload = sys.argv[1:5]
src = os.path.join(os.path.dirname(out), "src")
os.makedirs(src, exist_ok=True)
with open(os.path.join(src, payload), "w", encoding="utf-8") as f:
    f.write("msi drill payload\n")

db = msilib.init_database(out, schema, "LocalProbeDrill", msilib.gen_uuid(),
                          "1.0.0", "LocalProbeDrill")
msilib.add_tables(db, sequence)
msilib.add_data(db, "Property", [("ALLUSERS", "2"), ("MSIINSTALLPERUSER", "1")])

cab = CAB("probe.cab")
d1 = Directory(db, cab, None, src, "TARGETDIR", "SourceDir")
d2 = Directory(db, cab, d1, src, "LocalAppDataFolder", "LocalAppData")
d3 = Directory(db, cab, d2, src, dir_name, dir_name)

feat = Feature(db, "Probe", "Probe", "probe files", 1, directory=dir_name)
feat.set_current()
d3.start_component(component="ProbeComp", feature=feat, flags=0, keyfile=payload)
d3.add_file(payload)
msilib.add_data(db, "Registry", [
    ("ProbeReg", 1, reg_sub, "Installed", "yes", "ProbeComp"),
])
cab.commit(db)
print("built", out, os.path.getsize(out))
'''


def ok(cond, what: str) -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ok   {what}")
    else:
        FAIL += 1
        print(f"  FAIL {what}")


def find_msi_builder():
    """找一个还能 import msilib 的解释器（3.13 起被移除了）。"""
    try:
        import msilib  # noqa: F401
        return [sys.executable]
    except Exception:                                   # noqa: BLE001
        pass
    for cand in (["py", "-3.12"], ["py", "-3.11"], ["py", "-3.10"]):
        try:
            r = subprocess.run(cand + ["-c", "import msilib"],
                               capture_output=True, timeout=30)
        except Exception:                               # noqa: BLE001
            continue
        if r.returncode == 0:
            return cand
    return None


def reg_exists(key: str) -> bool:
    r = subprocess.run(f'reg query "{key}"', shell=True, capture_output=True)
    return r.returncode == 0


def reg_delete(key: str) -> None:
    subprocess.run(f'reg delete "{key}" /f', shell=True, capture_output=True)


def clean_leftovers() -> None:
    """把上一次跑崩可能留下的现场清掉，免得演练"假通过"。"""
    target = Path(os.path.expandvars(r"%LOCALAPPDATA%")) / DIR_NAME
    if target.exists():
        shutil.rmtree(target, ignore_errors=True)
    # drill 自己造的键和它父键一起清（父键留了空壳也没风险，这里就是它家）
    reg_delete(REG_KEY)
    reg_delete(r"HKCU\Software\LocalProbeDrill")


def main() -> int:
    args = sys.argv[1:]
    keep = "--keep" in args
    given = ""
    if "--msi" in args:
        given = args[args.index("--msi") + 1]

    print("== 0. 先清上一次的现场 ==")
    clean_leftovers()
    ok(not reg_exists(REG_KEY), "开始前注册表是干净的")
    ok(not (Path(os.path.expandvars(r"%LOCALAPPDATA%")) / DIR_NAME).exists(),
       "开始前安装目录不存在")

    workdir = Path(tempfile.mkdtemp(prefix="msi-drill-"))
    msi = Path(given) if given else workdir / "probe.msi"
    try:
        if not given:
            print("\n== 1. 造一个 per-user 的 msi 样本 ==")
            builder = find_msi_builder()
            if not builder:
                print("  没有能 import msilib 的解释器（3.13 起已移除），"
                      "找不到 py -3.12/-3.11/-3.10，演练跳过。")
                return 2
            gen = workdir / "make_probe_msi.py"
            gen.write_text(GENERATOR, encoding="utf-8")
            r = subprocess.run(
                builder + [str(gen), str(msi), DIR_NAME,
                           r"Software\LocalProbeDrill", PAYLOAD],
                capture_output=True, text=True, encoding="utf-8", errors="replace")
            ok(r.returncode == 0 and msi.exists(),
               f"样本造出来（{msi.stat().st_size if msi.exists() else 0} 字节）"
               + ("" if r.returncode == 0 else f" 失败：{r.stderr[-300:]}"))

        print("\n== 2. 装：install.build 给出的是 msiexec /i ==")
        cmd, note = inst.build(str(msi), msi_log=str(msi) + ".install.log")
        ok(cmd.lower().startswith("msiexec /i"), f"命令行对：{cmd[:60]}…")
        ok("/qn" in cmd and "/norestart" in cmd, "默认带 /qn /norestart（不会弹窗等人点）")
        code, out = un._run(cmd, timeout=300)   # 复用同一套执行器（超时 + 解码）
        ok(code == 0, f"安装退出码 0（实际 {code}）{(' 输出：' + out[:120]) if out else ''}")

        local = Path(os.path.expandvars(r"%LOCALAPPDATA%")) / DIR_NAME
        good, why = inst.check(f"file:{local / PAYLOAD}\nreg:{REG_KEY}")
        ok(good, why[:150])
        ok((local / PAYLOAD).exists(), f"文件真的在：{local / PAYLOAD}")
        ok(reg_exists(REG_KEY), "注册表登记项真的在")

        print("\n== 3. 卸：uninstall.build 给出的是 msiexec /x ==")
        ucmd, _unote = un.build(str(msi))
        ok(ucmd.lower().startswith("msiexec /x"), f"命令行对：{ucmd[:60]}…")
        code, out = un._run(ucmd, timeout=300)
        ok(code == 0, f"卸载退出码 0（实际 {code}）{(' 输出：' + out[:120]) if out else ''}")

        good, why = un.check_gone(f"file:{local / PAYLOAD}\nreg:{REG_KEY}")
        ok(good, why[:150])
        ok(not local.exists(), "安装目录整棵没了")
        ok(not reg_exists(REG_KEY), "注册表键整棵没了")
        ok(un.residue(un.snapshot([f"reg:{REG_KEY}"])) == [],
           "own 范围内没有残留可清（msi 自己卸干净了）")

        print("\n== 4. 再卸一次：该报 1605（本来就没装），而且中文要能看 ==")
        code2, out2 = un._run(ucmd, timeout=120)
        ok(code2 == 1605, f"退出码 1605（实际 {code2}）")
        ok("本来就没装" in un.explain(1605), "1605 翻成人话是「本来就没装」")
        if out2:
            ok("\ufffd" not in out2, f"msiexec 的中文没乱码：{out2.strip()[:80]}")
            ok("此操作只对目前安装的产品有效" in out2,
               "中文提示解出来了（UTF-16LE 解码这条真机验过）")

        print("\n== 5. 收摊 ==")
        clean_leftovers()
        ok(not reg_exists(REG_KEY) and
           not (Path(os.path.expandvars(r"%LOCALAPPDATA%")) / DIR_NAME).exists(),
           "现场清干净了")
    finally:
        if keep:
            print(f"\n样本留在：{msi}")
        else:
            shutil.rmtree(workdir, ignore_errors=True)

    print(f"\nmsi 真机演练：{PASS} 通过 / {FAIL} 失败")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
