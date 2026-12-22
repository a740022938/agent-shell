"""本地离线备份：一键导出完整 git 仓库 + 工作区快照，防 GitHub 账号丢失。

产物落在备份目录（默认 ~/agent-shell-backups/，项目外，不会打包进自己）：

  agent-shell-<时间戳>.bundle      完整仓库（所有分支、tag、提交历史），可直接 clone
  agent-shell-<时间戳>-files.zip   工作区代码快照（含未提交改动，排除 venv/data/runtime）

用法：
  venv\\Scripts\\python.exe scripts\\backup_local.py
  venv\\Scripts\\python.exe scripts\\backup_local.py --out D:\\备份\\agent-shell

恢复：
  git clone <bundle 文件> <目录>        # 拉回完整历史和分支
  或解压 files.zip 到目录             # 只拿当前文件快照
"""
from __future__ import annotations

import argparse
import subprocess
import sys
import zipfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# 打包工作区快照时排除的目录（大体积 / 运行态 / 本地产物）
EXCLUDE_DIRS = {
    ".git", "venv", "runtime", "data", "__pycache__",
    ".pytest_cache", "dist", "build", "backup", "backups",
}
EXCLUDE_SUFFIX = {".pyc", ".pyo", ".bundle", ".zip"}
# 不进快照的具体文件（密钥配置、调试截图）
EXCLUDE_NAME_PREFIX = ("shot.png", "shot-")


def _git(*args: str) -> str:
    r = subprocess.run(["git", *args], cwd=ROOT, capture_output=True,
                       text=True, check=True)
    return r.stdout.strip()


def create_bundle(out: Path, ts: str) -> Path:
    bundle = out / f"agent-shell-{ts}.bundle"
    # --all：所有分支 + tag；含完整提交历史
    _git("bundle", "create", str(bundle), "--all")
    return bundle


def create_files_zip(out: Path, ts: str) -> Path:
    zpath = out / f"agent-shell-{ts}-files.zip"
    with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as z:
        for f in ROOT.rglob("*"):
            if not f.is_file():
                continue
            rel = f.relative_to(ROOT)
            parts = set(rel.parts)
            if parts & EXCLUDE_DIRS:
                continue
            if f.suffix.lower() in EXCLUDE_SUFFIX:
                continue
            if rel.parts[0] == "config" and f.name != "defaults.json":
                continue
            if f.name.startswith(EXCLUDE_NAME_PREFIX):
                continue
            z.write(f, rel)
    return zpath


def main() -> int:
    ap = argparse.ArgumentParser(description="本地离线备份 agent-shell 仓库与工作区")
    ap.add_argument("--out", default=None,
                    help="备份目录，默认 ~/agent-shell-backups/")
    args = ap.parse_args()

    out = Path(args.out).expanduser() if args.out else Path.home() / "agent-shell-backups"
    out.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d-%H%M%S")

    # 提醒一下有没有未提交的改动（bundle 只记已提交历史）
    status = _git("status", "--short")
    if status:
        print("提醒：有未提交改动（bundle 不含这些，files.zip 会带上）：")
        for line in status.splitlines():
            print("  " + line)
        print()

    print("正在导出 bundle（完整历史）…")
    bundle = create_bundle(out, ts)
    print("正在打包工作区快照…")
    zpath = create_files_zip(out, ts)

    print("\n备份完成：")
    print(f"  仓库 bundle：{bundle}")
    print(f"  文件快照  ：{zpath}")
    print("\n恢复：")
    print(f"  git clone \"{bundle}\" <目录>")
    print(f"  或解压 \"{zpath}\" 到目录")
    return 0


if __name__ == "__main__":
    sys.exit(main())
