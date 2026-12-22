"""项目档案：写卡、字段级合并、按路径命中、注入 system prompt。

重点验五件事：写进去能读回来、没填的字段不被冲掉、同路径合并成一张、
工作目录前缀命中、查不到/多张时有照实提示。
"""
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import projects  # noqa: E402

PASS = 0
FAIL = 0


def chk(name: str, cond: bool, extra: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ok  {name}")
    else:
        FAIL += 1
        print(f"  !!  {name}   {extra}")


def main() -> int:
    with tempfile.TemporaryDirectory() as td:
        projects.PATH = Path(td) / "projects.md"

        print("— 空档案 —")
        chk("没文件时 digest 为空", projects.digest_for("D:\\x") == "")
        chk("没文件时 list 为空", projects.list_rows() == [])
        chk("load 说话不冷场", "还是空的" in projects.load())

        print("— 写一张卡 —")
        out = projects.save(
            name="agent-shell", path="D:\\agent-shell",
            stack="Python 3.13 / PySide6", entry="venv\\Scripts\\python.exe app.py",
            files="core\\agent.py、core\\projects.py", pitfalls="github.com:443 直连不通",
            open_issues="默认分支与 LICENSE 待定", last_change="调度层封板 #133")
        chk("写入成功", "已记入" in out, out)
        chk("文件真的落盘了", projects.PATH.exists())
        rows = projects.list_rows()
        chk("list 出一张", len(rows) == 1, rows)
        chk("list 带一句话概况", "#133" in rows[0]["gist"], rows[0])

        body = projects.PATH.read_text(encoding="utf-8")
        chk("有项目名标题", "## agent-shell" in body, body)
        chk("字段标签落盘", "技术栈：" in body and "已知坑：" in body, body)

        print("— 字段级合并 —")
        projects.save(name="agent-shell", last_change="项目记忆层封板 #134")
        card = projects.match_for("D:\\agent-shell")
        chk("没填的字段保留", card["fields"]["stack"] == "Python 3.13 / PySide6", card)
        chk("填了的字段更新", card["fields"]["last_change"] == "项目记忆层封板 #134", card)
        chk("没堆第二张卡", len(projects.list_rows()) == 1, projects.list_rows())

        print("— 按路径命中 —")
        chk("根目录命中", projects.match_for("D:\\agent-shell") is not None)
        chk("子目录命中", projects.match_for("D:\\agent-shell\\core\\tools") is not None)
        chk("不相干目录不命中", projects.match_for("D:\\other") is None)

        print("— 查卡 —")
        out = projects.load(query="agent-shell")
        chk("按名字查到", "Python 3.13" in out, out)
        out = projects.load(path="D:\\agent-shell\\core")
        chk("按路径前缀查到", "启动方式" in out, out)
        out = projects.load(query="不存在的项目")
        chk("查不到有提示", "没有匹配" in out, out)

        print("— 多张命中列候选 —")
        projects.save(name="工具箱Pro", path="E:\\AI\\工具箱Pro", stack="PySide6")
        projects.save(name="工具箱旧版", path="E:\\AI\\工具箱旧版", stack="WPF")
        out = projects.load(query="工具箱")
        chk("多张不替人猜", "命中 2 个" in out, out)

        print("— 注入 —")
        d = projects.digest_for("D:\\agent-shell\\core")
        chk("digest 带项目标题", "## agent-shell" in d, d[:200])
        chk("digest 带口径提示", "冲突时" in d, d[:200])
        chk("不相干目录 digest 为空", projects.digest_for("D:\\zzz") == "")

        print("— 空内容被挡 —")
        chk("啥都不给被挡", "没写任何内容" in projects.save(), projects.save())

        print(f"\n项目档案：{PASS} 通过 / {FAIL} 失败")
        return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
