"""访问权限分档测试：只读挡写、标准挡未放行的 shell、完全档不弹确认。

不起网络、不起界面，纯内核。
"""
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import config, tools  # noqa: E402
from core.agent import Agent  # noqa: E402
from core.tools import registry as treg  # noqa: E402


def names(cfg) -> set:
    tools.configure(cfg)
    return {s["function"]["name"] for s in tools.schemas()}


def main():
    tmp = Path(tempfile.mkdtemp(prefix="agent-access-"))
    base = config.load()
    base["work_dir"] = str(tmp)
    base["enable_shell"] = False
    base["confirm_danger"] = True

    tools.load_all()
    checks = []

    # ① 标准档
    cfg = dict(base, access="standard")
    s = names(cfg)
    checks.append(("标准档能读", {"list_dir", "read_file"} <= s))
    checks.append(("标准档能写", {"write_file", "restore_file"} <= s))
    checks.append(("没放行时 shell 不出现", "run_shell" not in s))
    checks.append(("ask_user 默认可用", "ask_user" in s))

    # ② 只读档：写类工具既不在 schema 里，硬调也被拦
    cfg = dict(base, access="read")
    s = names(cfg)
    checks.append(("只读档藏起写工具", not ({"write_file", "restore_file"} & s)))
    checks.append(("只读档保留读工具", "read_file" in s))
    try:
        tools.call("write_file", {"path": "x.txt", "content": "hi"})
        checks.append(("只读档硬调被拒", False))
    except PermissionError as e:
        checks.append(("只读档硬调被拒", "只读" in str(e)))

    # ③ 只读档下真写不进去
    checks.append(("磁盘上没多出文件", not (tmp / "x.txt").exists()))

    # ④ 完全档 + 放行 shell
    cfg = dict(base, access="full", enable_shell=True)
    s = names(cfg)
    checks.append(("完全档放出 shell", "run_shell" in s))

    cfg_std = dict(base, access="standard", enable_shell=True)
    tools.configure(cfg_std)
    a_std = Agent(cfg_std, lambda e: None)
    checks.append(("标准档跑命令要确认", a_std._need_confirm("run_shell") is True))
    checks.append(("标准档写文件不弹窗", a_std._need_confirm("write_file") is False))

    tools.configure(cfg)
    a_full = Agent(cfg, lambda e: None)
    checks.append(("完全档不再确认", a_full._need_confirm("run_shell") is False))
    checks.append(("完全档能写", a_full._need_confirm("write_file") is False))

    # ⑤ 完全档真能落盘
    tools.configure(dict(base, access="full"))
    out = tools.call("write_file", {"path": "ok.txt", "content": "hello"})
    checks.append(("完全档写入成功", (tmp / "ok.txt").read_text(encoding="utf-8") == "hello"
                   and "已新建" in out))

    # ⑥ 非法档位回落
    checks.append(("非法档回落标准", treg.set_access("乱写") == "standard"))
    checks.append(("非法配置回落标准",
                   (tools.configure(dict(base, access="??")) or treg.ACCESS) == "standard"))

    # ⑦ 只读档下也不能跑命令
    tools.configure(dict(base, access="read", enable_shell=True))
    checks.append(("只读档挡 shell", "run_shell" not in {
        s["function"]["name"] for s in tools.schemas()}))

    # ⑧ 例外目录：浏览器下载夹在 work_dir 外面，也得能读，不然模型下完读不了
    dl = Path(tempfile.mkdtemp(prefix="agent-dl-"))
    (dl / "got.csv").write_text("a,b\n", encoding="utf-8")
    tools.configure(dict(base, access="standard", extra_roots=[str(dl)]))
    try:
        checks.append(("例外目录能读",
                       tools.call("read_file", {"path": str(dl / "got.csv")}).startswith("a,b")))
    except Exception as e:                   # noqa: BLE001
        checks.append(("例外目录能读", False))
    # 例外目录之外还是不行
    outside = Path(tempfile.mkdtemp(prefix="agent-out-"))
    (outside / "x.csv").write_text("no", encoding="utf-8")
    try:
        tools.call("read_file", {"path": str(outside / "x.csv")})
        checks.append(("例外之外仍然挡", False))
    except PermissionError as e:
        checks.append(("例外之外仍然挡", "越界" in str(e)))
    # 例外目录的子目录也算在里面
    try:
        checks.append(("例外目录子目录也行",
                       treg.resolve(str(dl / "sub" / "y.txt")).name == "y.txt"))
    except Exception:                        # noqa: BLE001
        checks.append(("例外目录子目录也行", False))

    # 恢复成项目自身配置，别把全局状态留给后面的测试
    tools.configure(config.load())

    bad = [n for n, ok in checks if not ok]
    print(f"权限测试 {len(checks) - len(bad)}/{len(checks)}: "
          + ("通过" if not bad else f"失败 → {bad}"))
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())
