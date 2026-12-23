"""读文件与找文件：格式分流、快捷方式解析、Python 执行、中文名。

不碰用户真实文件——样本都在临时目录里现造现删。
"""
import sys
import zipfile
from pathlib import Path
import tempfile

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import config, readers, shortcut, toolnames, tools  # noqa: E402
from core import attach                                 # noqa: E402

# 截图 / 存图的测试要改道：不改的话每跑一次就往 data\attachments 落几张哈希命名的孤儿。
attach.DIR = tempfile.mkdtemp(prefix="attach-test-")   # 别往用户附件库里存图

ok = fail = 0


def chk(name, cond, detail=""):
    global ok, fail
    if cond:
        ok += 1
        print(f"  ok  {name}" + (f"   [{detail}]" if detail else ""))
    else:
        fail += 1
        print(f"  NG  {name}" + (f"   [{detail}]" if detail else ""))


def setup(tmp: Path):
    cfg = config.load()
    tools.configure(dict(cfg, access="full",
                         work_dir=str(tmp),
                         extra_roots=[str(tmp)]))
    tools.load_builtin()


def test_dispatch(tmp: Path):
    print("— 格式分流 —")
    # 普通文本：不归 readers 管，应该是 None（交回 fs 直读）
    p = tmp / "a.txt"
    p.write_text("纯文本", encoding="utf-8")
    chk("文本 inline 不拦", readers.dispatch(p, 100, 0) is None)

    # 二进制：给说明，不给乱码
    b = tmp / "x.bin"
    b.write_bytes(b"\x00\x00MZ\x00\x01")
    out = readers.dispatch(b, 100, 0) or ""
    chk("二进制不硬读", "二进制" in out and "\x00" not in out, out.splitlines()[0][:40])

    # 图片：走附件回灌
    try:
        from PIL import Image
        img = tmp / "p.png"
        Image.new("RGB", (20, 10), "white").save(img)
        out = readers.dispatch(img, 100, 0) or ""
        chk("图片回灌成附件", "att://" in out and "20×10" in out, out.splitlines()[0][:44])
    except ImportError:
        print("  --  没有 Pillow，跳过图片")

    # 压缩包：只列内容
    z = tmp / "a.zip"
    with zipfile.ZipFile(z, "w") as f:
        f.writestr("一.txt", "x")
        f.writestr("b/c.csv", "y")
    out = readers.dispatch(z, 200, 0) or ""
    chk("压缩包只列名字", "共 2 项" in out and "一.txt" in out, out.splitlines()[1][:30])

    # Word / Excel：真解析
    try:
        import docx
        d = docx.Document()
        d.add_heading("标题一", level=1)
        d.add_paragraph("正文段落")
        d.save(tmp / "d.docx")
        out = readers.dispatch(tmp / "d.docx", 2000, 0) or ""
        chk("Word 出标题和正文", "# 标题一" in out and "正文段落" in out, out.splitlines()[1])
    except ImportError:
        print("  --  没有 python-docx，跳过")

    try:
        import openpyxl
        wb = openpyxl.Workbook()
        wb.active.append(["甲", "乙"])
        wb.active.append([1, 2])
        wb.save(tmp / "s.xlsx")
        out = readers.dispatch(tmp / "s.xlsx", 2000, 0) or ""
        chk("Excel 出行", "甲 | 乙" in out and "1 | 2" in out, out.splitlines()[1])
    except ImportError:
        print("  --  没有 openpyxl，跳过")

    # 老格式：明确说读不了，并给出路
    out = readers.dispatch(tmp / "old.doc", 100, 0) if (tmp / "old.doc").exists() else ""
    (tmp / "old.doc").write_bytes(b"\xd0\xcf\x11\xe0")
    out = readers.dispatch(tmp / "old.doc", 100, 0) or ""
    chk("老 .doc 说清读不了", "另存为" in out and "docx" in out)

    # 超大文件：拒绝而不是读爆
    big = tmp / "big.txt"
    big.write_bytes(b"a" * 100)
    old = readers.MAX_FILE_MB
    readers.MAX_FILE_MB = 0
    try:
        out = readers.dispatch(big, 100, 0) or ""
        chk("超大就拒绝", "上限" in out)
    finally:
        readers.MAX_FILE_MB = old


def test_shortcut(tmp: Path):
    print("— 快捷方式 —")
    # .url 是 INI，好造
    u = tmp / "s.url"
    u.write_text("[InternetShortcut]\nURL=https://example.com/a\n", encoding="mbcs")
    info = shortcut.parse_url(u)
    chk(".url 认出地址", info.get("target") == "https://example.com/a", info.get("target"))

    # 假 .lnk：给出可读的失败原因，不抛栈
    fake = tmp / "f.lnk"
    fake.write_bytes(b"not a lnk at all")
    out = shortcut.describe(fake)
    chk("坏 .lnk 不炸", "解析" in out and "失败" in out, out[:40])

    # 真 .lnk：从桌面拿一个（有就用，没有就跳过）
    desk = Path.home() / "Desktop"
    real = sorted(desk.glob("*.lnk"))[:1]
    if real:
        out = shortcut.describe(real[0])
        chk("真 .lnk 解出指向", "指向：" in out, out.splitlines()[1][:50])


def test_tools(tmp: Path):
    print("— 工具级 —")
    (tmp / "src").mkdir(exist_ok=True)
    (tmp / "src" / "报告2026.txt").write_text("x", encoding="utf-8")
    (tmp / "src" / "合同.pdf").write_bytes(b"%PDF-1.4")
    (tmp / "src" / "别的.md").write_text("y", encoding="utf-8")

    out = tools.call("find_files", {"path": str(tmp), "pattern": "报告"})
    chk("find_files 按关键词命中", "报告2026.txt" in out, out.splitlines()[0])
    out = tools.call("find_files", {"path": str(tmp), "ext": "pdf"})
    chk("find_files 按后缀过滤", "合同.pdf" in out and "别的.md" not in out)
    out = tools.call("find_files", {"path": str(tmp), "pattern": "绝无此名"})
    chk("找不到时给出路", "没找到" in out and "可访问目录" in out)

    out = tools.call("run_python", {"code": "print(2+3)"})
    chk("run_python 跑得通", "exit=0" in out and "5" in out, out.splitlines()[-1])
    out = tools.call("run_python", {"code": "raise SystemExit(3)"})
    chk("run_python 带退出码", "exit=3" in out, out.splitlines()[0])
    out = tools.call("run_python", {"code": "import sys;print(sys.executable)"})
    chk("跑的是项目 venv", "agent-shell" in out and "venv" in out, out.splitlines()[-1][:60])
    out = tools.call("run_python", {})
    chk("两个参数都空要报错", "没法跑" in out)
    # 临时脚本不留垃圾
    leftover = list((config.DATA_DIR / "tmp").glob("py-*.py"))
    chk("临时脚本跑完就删", not leftover, f"{len(leftover)} 个残留")

    # 子进程环境对齐项目 venv：PATH 前置 venv Scripts、VIRTUAL_ENV 对齐
    out = tools.call("run_python",
                     {"code": "import os;print('VE='+os.environ.get('VIRTUAL_ENV',''));"
                              "print('HEAD='+os.environ.get('PATH','').split(os.pathsep)[0])"})
    chk("子进程 VIRTUAL_ENV 对齐 venv", "VE=" in out and "venv" in out, out)
    chk("子进程 PATH 前置 venv Scripts", "Scripts" in out, out)

    # 密钥不下放：主进程挂的测试密钥，子进程环境读不到
    import os as _os  # noqa: E402
    _os.environ["AGENT_SHELL_TEST_SECRET"] = "sk-leak-123"
    try:
        out = tools.call("run_python",
                         {"code": "import os;print('SECRET='+os.environ.get('AGENT_SHELL_TEST_SECRET',''))"})
        chk("测试密钥不下放子进程", "SECRET=" in out and "sk-leak-123" not in out, out)
    finally:
        _os.environ.pop("AGENT_SHELL_TEST_SECRET", None)

    # file 路径不存在 / 非 .py 被拒
    out = tools.call("run_python", {"file": str(tmp / "没有这个文件.py")})
    chk("file 不存在被拒", "不存在" in out, out)
    fake = tmp / "src" / "合同.pdf"
    out = tools.call("run_python", {"file": str(fake)})
    chk("非 .py 被拒", ".py" in out, out)


def test_names():
    print("— 中文名 —")
    chk("本地工具", toolnames.zh("find_files") == "找文件")
    chk("MCP 工具剥前缀", toolnames.zh("mcp__browser__click") == "点一下")
    chk("分组带中文", toolnames.group("code") == "code  代码")
    chk("MCP 分组带 server", "浏览器" in toolnames.group("mcp:browser"))
    chk("不认识的回落描述首句",
        toolnames.zh("whatever", "干某件事。后面还有话") == "干某件事")
    chk("没描述就留空", toolnames.zh("whatever", "") == "")


def main():
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d)
        setup(tmp)
        test_dispatch(tmp)
        test_shortcut(tmp)
        test_tools(tmp)
    test_names()
    print(f"\n读文件与找文件 {ok}/{ok + fail}:", "通过" if not fail else "失败")
    return 0 if not fail else 1


if __name__ == "__main__":
    sys.exit(main())
