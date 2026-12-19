"""web_search 文本 → 结构化条目。界面拿它画卡片，拆错了卡片就是歪的。"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import hits  # noqa: E402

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


STANDARD = """1. 百度一下，你就知道
   https://www.baidu.com
   全球最大的中文搜索引擎。
   （来源：bing）
2. 百度百科
   https://baike.baidu.com
   百度百科是一部内容开放、自由的网络百科全书。
   （来源：bing）"""


def main() -> int:
    print("— 标准输出 —")
    r = hits.parse(STANDARD)
    chk("拆出两条", len(r) == 2, r)
    chk("第一条标题", r[0]["title"] == "百度一下，你就知道", r[0])
    chk("第一条地址", r[0]["url"] == "https://www.baidu.com", r[0])
    chk("第一条摘要", r[0]["snippet"].startswith("全球最大"), r[0])
    chk("第一条来源", r[0]["engine"] == "bing", r[0])
    chk("第二条也对", r[1]["url"] == "https://baike.baidu.com", r[1])

    print("— 残缺形状 —")
    no_src = "1. 只有标题和地址\n   https://a.com"
    r = hits.parse(no_src)
    chk("没来源也能拆", len(r) == 1 and r[0]["engine"] == "", r)

    multi = "1. 标题\n   https://a.com\n   第一行摘要\n   第二行摘要"
    r = hits.parse(multi)
    chk("多行摘要拼起来", "第一行摘要 第二行摘要" in r[0]["snippet"], r[0])

    no_url = "1. 光有标题没地址\n   一段说明"
    r = hits.parse(no_url)
    chk("没地址的条目丢掉", r == [], r)

    print("— 不该乱认 —")
    page = "《某页面标题》\nhttps://a.com/x\n（正文共 500 字，这次给 1–500 字）\n\n正文内容"
    r = hits.parse(page)
    chk("fetch_page 的输出不认成搜索", r == [], r)

    chk("空输入回空", hits.parse("") == [], "")
    chk("纯文本回空", hits.parse("今天天气不错") == [], "")

    print("— 宽松一点 —")
    r = hits.parse("1、中文顿号也认\n   https://a.com")
    chk("顿号能认", len(r) == 1, r)

    r = hits.parse("1. 标题\n   https://a.com\n   （来源：百度）")
    chk("中文来源能认", r[0]["engine"] == "百度", r[0])

    indented = "  1. 缩进的条目\n  https://a.com"
    r = hits.parse(indented)
    chk("缩进的条目头不当条目", r == [], r)

    print(f"\n搜索结果拆解：{PASS} 通过 / {FAIL} 失败")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
