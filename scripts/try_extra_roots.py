"""真机验证「额外目录」：不写盘、只改内存里的配置，看桌面到底能不能读。

跑完什么都不留——不碰 config.json。
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import config, tools  # noqa: E402

checks = []


def chk(name, ok, detail=""):
    checks.append(bool(ok))
    print(("  ok  " if ok else "  NG  ") + name + (f"   [{detail}]" if detail else ""))


def main():
    tools.load_builtin()
    cfg = config.load()
    desk = Path.home() / "Desktop"
    print(f"工作目录 {cfg.get('work_dir')}")
    print(f"桌面     {desk}（存在：{desk.exists()}）")
    if not desk.exists():
        print("这台没有桌面目录，跳过")
        return 0

    print("\n— 现在的配置：不点名 —")
    mine = [x for x in (cfg.get("extra_roots") or [])
            if "downloads" not in str(x).lower()]
    c1 = dict(cfg, extra_roots=mine)
    tools.configure(c1)
    try:
        tools.call("list_dir", {"path": str(desk)})
        chk("没点名时桌面被拦", False, "竟然读到了")
    except PermissionError as e:
        chk("没点名时桌面被拦", True, str(e)[:48] + "…")

    print("\n— 加上桌面：真读得到 —")
    c2 = dict(cfg, extra_roots=mine + [str(desk)])
    tools.configure(c2)
    out = tools.call("list_dir", {"path": str(desk)})
    lines = [ln for ln in out.splitlines() if ln.strip()]
    chk("列得出桌面条目", len(lines) >= 1, f"{len(lines)} 行")
    print("    前 5 条：" + " / ".join(lines[:5]))

    lnk = [ln for ln in lines if ".lnk" in ln.lower()]
    if lnk:
        chk("看得到桌面快捷方式（.lnk）", True, lnk[0])
        # 快捷方式本身是二进制，读它会得到乱码——模型该改用解析路径的办法
        try:
            tools.call("read_file", {"path": str(lnk[0].split("\t")[-1].strip())})
            print("    （读 .lnk 没报错，内容是二进制，属正常）")
        except Exception as e:                        # noqa: BLE001
            print(f"    读 .lnk 报错（正常）：{type(e).__name__}")

    print("\n— 完全档 + 没点名：仍然拦 —")
    c3 = dict(c1, access="full")
    tools.configure(c3)
    try:
        tools.call("list_dir", {"path": str(desk)})
        chk("完全档也不放开路径", False, "竟然读到了")
    except PermissionError:
        chk("完全档也不放开路径", True)

    # 内存里改的，不写盘；但为了保险，把全局状态恢复成真实配置
    tools.configure(config.load())
    print(f"\n额外目录验证 {sum(checks)}/{len(checks)}:",
          "通过" if all(checks) else "失败")
    return 0 if all(checks) else 1


if __name__ == "__main__":
    sys.exit(main())
