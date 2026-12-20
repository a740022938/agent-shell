"""备份与回退测试：覆盖写前自动备份，restore_file 能退回上一版。

用独立目录 data/backup-test，不动 D:\\agent-work。
"""
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import config, tools  # noqa: E402
from core.tools import registry  # noqa: E402
from core.tools.builtin import fs  # noqa: E402

checks = []


def check(name, ok, detail=""):
    checks.append(ok)
    print(("  OK  " if ok else "  FAIL") + f" {name}" + (f" — {detail}" if detail else ""))


def main():
    work = ROOT / "data" / "backup-test"
    bak = ROOT / "data" / "backup-test-bak"
    shutil.rmtree(work, ignore_errors=True)
    shutil.rmtree(bak, ignore_errors=True)
    work.mkdir(parents=True)

    # 备份根挪进自己的沙盒，**绝不碰 data/backups 这棵真树**。
    # 第一版这里直接 `rmtree(fs.BACKUP_ROOT)`，等于每次跑回归都把真备份整棵删掉；
    # 卸载护栏导出的 .reg 就住在那棵树里，一次全量回归全抹了（哨兵法抓出来的）。
    fs.BACKUP_ROOT = bak

    cfg = config.load()
    cfg["work_dir"] = str(work)
    tools.configure(cfg)
    tools.load_all()

    target = work / "sub" / "a.txt"

    r1 = registry.call("write_file", {"path": "sub/a.txt", "content": "第一版"})
    print("1)", r1)
    check("首次写是新建，不备份", "已新建" in r1 and not fs.BACKUP_ROOT.exists())

    r2 = registry.call("write_file", {"path": "sub/a.txt", "content": "第二版"})
    print("2)", r2)
    check("覆盖写提示已备份", "原文已备份" in r2, r2)
    check("内容已更新", target.read_text(encoding="utf-8") == "第二版")

    batches = sorted(p for p in fs.BACKUP_ROOT.iterdir() if p.is_dir())
    check("产生了备份批次", len(batches) == 1, f"{[b.name for b in batches]}")
    saved = batches[0] / "sub" / "a.txt"
    check("备份保留了目录层级", saved.is_file())
    check("备份内容是上一版", saved.read_text(encoding="utf-8") == "第一版")

    r3 = registry.call("restore_file", {"path": "sub/a.txt"})
    print("3)", r3)
    check("恢复到上一版", target.read_text(encoding="utf-8") == "第一版")

    r4 = registry.call("restore_file", {"path": "sub/a.txt"})
    print("4)", r4)
    check("恢复本身也可逆（能再前进一版）",
          target.read_text(encoding="utf-8") == "第二版")

    try:
        registry.call("write_file", {"path": "C:/Windows/evil.txt", "content": "x"})
        check("越界写被拒绝", False)
    except PermissionError as e:
        check("越界写被拒绝", True, str(e)[:40])

    ok = all(checks)
    print(f"\n备份测试 {sum(checks)}/{len(checks)}:", "通过" if ok else "失败")

    # 两个沙盒都清掉。以前只删 work、把 bak 留着「供查看」——可没人真去查看，
    # 每跑一次回归就往用户的 data 里多三个时间戳目录，跑几十次就是上百个，
    # 还被 .gitignore 盖着，git status 里根本看不见。要查就跑 -Only backup 再跑一次。
    shutil.rmtree(work, ignore_errors=True)
    shutil.rmtree(bak, ignore_errors=True)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
