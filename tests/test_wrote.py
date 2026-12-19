"""写文件回执 → 文件卡字段。拆错了卡片上的路径就是假的，所以逐条钉住。"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import wrote  # noqa: E402

PASS = 0
FAIL = 0


def chk(name: str, cond: bool, extra="") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ok  {name}")
    else:
        FAIL += 1
        print(f"  !!  {name}   {extra}")


def main() -> int:
    print("— 新建 —")
    r = wrote.parse(r"已新建 D:\agent-work\dl清单.md（133 字符）")
    chk("认得新建", r is not None, r)
    chk("文件名", r["name"] == "dl清单.md", r)
    chk("目录", r["dir"] == r"D:\agent-work", r)
    chk("大小", r["size"] == 133 and r["unit"] == "字符", r)
    chk("动作", r["action"] == "新建", r)
    chk("没有备份字段", r["backup"] == "", r)

    print("— 覆盖 —")
    r = wrote.parse(r"已覆盖 D:\agent-work\自我介绍.md（1757 字符），原文已备份（批次 20261220-012443）")
    chk("认得覆盖", r is not None, r)
    chk("动作", r["action"] == "覆盖", r)
    chk("备份批次", r["backup"] == "20261220-012443", r)

    r = wrote.parse(r"已覆盖 D:\big.bin（9999 字符），原文件超过 50MB 未备份")
    chk("超大文件没备份", r is not None and r["backup"] == "未备份", r)

    print("— 恢复 —")
    r = wrote.parse(r"已恢复 D:\agent-work\自我介绍.md ← 批次 20261220-012443（3298B）")
    chk("认得恢复", r is not None, r)
    chk("动作", r["action"] == "恢复", r)
    chk("单位是字节", r["unit"] == "B" and r["size"] == 3298, r)
    chk("批次", r["backup"] == "20261220-012443", r)

    print("— 不该乱认 —")
    chk("空串", wrote.parse("") is None)
    chk("普通输出", wrote.parse("目录拿到了，就这些。") is None)
    chk("搜索输出", wrote.parse("1. 标题\n   https://a.com") is None)
    chk("失败回执", wrote.parse("批次里都没找到 x.md 的备份，无法恢复") is None)

    print("— 路径细节 —")
    r = wrote.parse(r"已新建 D:\a b\带 空格 的名字.md（12 字符）")
    chk("路径里有空格", r is not None and r["name"] == "带 空格 的名字.md", r)
    r = wrote.parse(r"已新建 D:\agent-work\a.b.c（1000 字符）")
    chk("多点文件名", r["name"] == "a.b.c", r)

    print(f"\n写盘回执拆解：{PASS} 通过 / {FAIL} 失败")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
