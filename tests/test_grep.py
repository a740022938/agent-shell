"""grep：按内容找文件里的字。

find_files 是按名字找，这个是按里面写了什么找——改代码找调用点靠它。
重点验三件事：命中格式带文件名和行号、噪音目录和二进制不进结果、上限能截住。
"""
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.tools import registry  # noqa: E402
from core.tools.builtin.search import grep, _parse_globs  # noqa: E402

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


def build(tmp: Path) -> None:
    (tmp / "a.py").write_text(
        "def foo():\n    return 1\n\nBAR = 2\n", encoding="utf-8")
    (tmp / "b.md").write_text(
        "# 标题\n\nfoo 在这里也出现一次\n", encoding="utf-8")
    (tmp / "binary.txt").write_bytes(b"\x00\x01\x02foo\x00")
    (tmp / "notes.txt").write_text("没什么关系的内容\n", encoding="utf-8")

    (tmp / ".git").mkdir()
    (tmp / ".git" / "secret.py").write_text("foo inside git\n", encoding="utf-8")
    (tmp / "node_modules").mkdir()
    (tmp / "node_modules" / "x.js").write_text("foo inside node\n", encoding="utf-8")
    (tmp / "sub").mkdir()
    (tmp / "sub" / "c.py").write_text("x = 1\n# FOO 大写也算\n", encoding="utf-8")


def main() -> int:
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        build(tmp)
        registry.configure({"work_dir": str(tmp), "access": "full",
                            "enable_shell": False})

        print("— 基本命中 —")
        out = grep("foo", path=".")
        chk("带文件名和行号", "a.py:1:" in out, out)
        chk("有汇总头", "处命中" in out, out)
        chk("md 文件也搜到", "b.md:3:" in out, out)
        chk("不区分大小写也算", "c.py:2:" in out, out)

        print("— case —")
        out = grep("FOO", path=".", case=True)
        chk("区分大小写后只剩大写那处", "c.py:2:" in out and "a.py" not in out, out)

        print("— regex —")
        out = grep(r"def\s+\w+\(", path=".", regex=True)
        chk("正则能命中函数定义", "a.py:1:" in out, out)
        out = grep("def (", path=".", regex=True)
        chk("正则写错时好好说话", "正则写错了" in out, out)

        print("— glob —")
        out = grep("foo", path=".", glob="*.py")
        chk("只要 py 时不出现 md", "b.md" not in out, out)
        out = grep("foo", path=".", glob=".md")
        chk("写 .md 也能补成 *.md", "b.md" in out, out)
        chk("解析 glob", _parse_globs("*.py, .md") == ["*.py", "*.md"], _parse_globs("*.py, .md"))

        print("— 噪音与二进制 —")
        out = grep("foo", path=".")
        chk("不进 .git", "secret.py" not in out, out)
        chk("不进 node_modules", "x.js" not in out, out)
        chk("不读二进制", "binary.txt" not in out, out)

        print("— 上下文 —")
        out = grep("return 1", path=".", context=1)
        chk("上文带出来了", "def foo():" in out, out)
        chk("命中行有 > 标记", "a.py:2:" in out and "> " in out, out)

        print("— 上限 —")
        out = grep("foo", path=".", max=1)
        chk("最多只回 1 条", "已达上限 1 条" in out, out)

        print("— 每文件限流 —")
        (tmp / "many.py").write_text(
            "\n".join(f"foo {i}" for i in range(10)), encoding="utf-8")
        out = grep("foo", path=".", glob="*.py", per_file=2, max=100)
        chk("同一个文件最多回 2 条", out.count("many.py:") == 2, out)
        chk("被截断时说明还有几处", "many.py 里还有 8 处没列" in out, out)
        out = grep("foo", path=".", glob="*.py", per_file=20, max=100)
        chk("放宽后能全列出来", out.count("many.py:") == 10, out)

        print("— 边界 —")
        chk("空 pattern 有提示", "空的" in grep("   ", path="."))
        chk("路径不存在有提示", "不存在" in grep("foo", path="不存在的目录"))

        print(f"\ngrep 内容检索：{PASS} 通过 / {FAIL} 失败")
        return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
