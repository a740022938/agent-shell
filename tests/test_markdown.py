"""Markdown → HTML：行内语法、裸网址可点、代码块不被误伤。

裸网址这一条是新增的：模型经常直接甩一条 URL 不写 [文字](url)，
以前渲染出来是一串死文本，点不了。
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import markdown as md  # noqa: E402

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
    c = md.LIGHT

    print("— 裸网址 —")
    h = md._inline("看这个 https://example.com/a 挺好", c)
    chk("裸网址变成链接", '<a href="https://example.com/a"' in h, h)
    chk("网址文字还看得见", ">https://example.com/a</a>" in h, h)

    h = md._inline("见 https://example.com，后面还有话", c)
    chk("中文逗号不进链接", 'href="https://example.com"' in h and "，" in h, h)

    h = md._inline("参考 https://example.com/page. 结束", c)
    chk("句尾句号留在链接外", 'href="https://example.com/page"' in h, h)
    chk("句号还在", "</a>. 结束" in h, h)

    long = "https://example.com/" + "x" * 80
    h = md._inline(f"地址 {long}", c)
    chk("超长网址显示成省略号", "…</a>" in h, h)
    chk("完整地址进了 title", long in h, h)

    h = md._inline("两个 https://a.com 和 https://b.com", c)
    chk("一行两个都能点", h.count("<a href=") == 2, h)

    print("— 不误伤 —")
    h = md._inline("已有 [百度](https://baidu.com) 这样的", c)
    chk("标准链接不变形", '<a href="https://baidu.com"' in h, h)
    chk("没有被包两层", h.count("<a ") == 1, h)

    h = md._inline("行内 `https://code.com` 不该变", c)
    chk("行内代码里的网址不动", "<a href=" not in h, h)

    h = md.render("```\nhttps://in.code\n```", c)
    chk("代码块里的网址不动", "<a href=" not in h, h)

    print("— 转义只做一次 —")
    h = md.render("跑 `python demo.py <目录>` 就行", c)
    chk("行内码含尖括号只转义一次", "&amp;lt;" not in h and "&lt;目录&gt;" in h, h)
    h = md.render("命令 `a & b` 这样", c)
    chk("行内码含 & 只转义一次", "&amp;amp;" not in h, h)
    h = md.render("比较 a < b 和 c > d", c)
    chk("正文里的尖括号照样转义", "&lt;" in h and "&gt;" in h, h)

    print("— 加粗包网址 —")
    h = md._inline("**https://www.google.com** 打开即可", c)
    chk("粗体包网址能正常加粗", "<b>" in h and "</b>" in h, h)
    chk("网址尾部的星号没被吃进 href", 'href="https://www.google.com"' in h, h)
    chk("加粗标记没漏在外面", "**" not in h, h)

    print("— 原有语法没退化 —")
    h = md.render("**粗** 和 `code` 和 ~~删~~", c)
    chk("粗体还在", "<b>粗</b>" in h, h)
    chk("行内代码还在", "code" in h and "font-family" in h, h)
    chk("删除线还在", "<s>删</s>" in h, h)

    h = md.render("| a | b |\n|---|---|\n| 1 | 2 |", c)
    chk("表格还认", "<table" in h and ">a</" in h, h)

    h = md.render("# 标题\n\n正文一段", c)
    chk("标题还认", "标题" in h and "font-size" in h, h)

    print(f"\n{len([]) or ''}Markdown 渲染：{PASS} 通过 / {FAIL} 失败")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
