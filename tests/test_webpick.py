# -*- coding: utf-8 -*-
"""网页按问题摘段：别再整篇塞进上下文。

来由：一页两万字，一问一答就吃掉一大截预算，而且大半是导航栏和广告。
`fetch_page` 加 `query` 之后只把相关那几段摘出来——省的是 token，
效果上等于「先读了再问」。

这里验的是打分和切段这两件容易写歪的事：
    1. 关键词够不够准（中文二字切、英文整词）
    2. 长段会不会因为「字多、撞词机会多」而垄断结果（必须除以长度）
    3. 没命中时不能装作命中，要明说「给的是开头」
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.tools.builtin import web as W                     # noqa: E402

PASS = 0
FAIL = 0


def chk(name, cond, extra=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ok  {name}")
    else:
        FAIL += 1
        print(f"  !!  {name}   {extra}")


PAGE = """导航 首页 产品 关于 联系 登录 注册

这款手机的价格是 3999 元，支持 12 期免息。

屏幕 6.7 英寸，芯片是骁龙 8，续航 5000mAh，重量 190 克，支持 IP68 防水。

保修政策：整机一年，电池半年，人为损坏不在内，需要保留购买凭证。

发货：48 小时内发出，偏远地区顺延，支持七天无理由退货。"""

# ---- 1. 拆词 ----
print("— 拆词 —")
t = W._terms("价格和保修")
chk("中文切成二字组", "价格" in t and "保修" in t, t)
chk("不重复收集", len(t) == len(set(t)), t)
t2 = W._terms("iPhone Battery Life")
chk("英文按整词（小写）", "iphone" in t2 and "battery" in t2, t2)
chk("中英混写都拆得出来", "价格" in W._terms("价格 vs price"), W._terms("价格 vs price"))
chk("空问题返回空表", W._terms("") == [] and W._terms("   ") == [])

# ---- 2. 切段 ----
print("— 切段 —")
segs = W._segments(PAGE)
chk("按空行切开", len(segs) == 4, [len(s) for s in segs])
chk("过短的导航段贴到下一段", "导航" in segs[0] and "价格" in segs[0], segs[0][:20])
chk("正常段各自独立", any("保修政策" in s for s in segs))
chk("没有空行时按行切",
    len(W._segments(
        "第一行内容写得足够长足够长足够长足够长足够长足够长足够长足够长\n"
        "第二行也写得足够长足够长足够长足够长足够长足够长足够长足够长")) == 2)
chk("空正文返回空表", W._segments("") == [])

# ---- 3. 打分 ----
print("— 打分 —")
picked, n = W._pick(PAGE, "价格和保修", 400)
chk("挑中了相关段", n == 2, n)
chk("价格段在里面", "3999" in picked, picked[:40])
chk("保修段也在里面", "保修政策" in picked, picked[:40])
chk("不相干的发货段没进来", "48 小时" not in picked, picked[:40])
chk("给出段落编号，模型能说清是从哪摘的", "〔第" in picked, picked[:20])

long_seg = "价格" + "无关的词" * 200
short_seg = "价格 价格 价格，这段很短但反复提到价格。"
hit = W._pick(long_seg + "\n\n" + short_seg, "价格", 100)[0]
chk("预算只够一段时，短而准的赢过长而稀的", "反复提到" in hit, hit[:50])
chk("不会为了填满预算硬塞超长段", len(hit) <= 100, len(hit))

p3, n3 = W._pick(PAGE, "期货原油", 400)
chk("无命中时返回空，不硬凑", n3 == 0 and p3 == "", f"{n3} {p3[:20]}")
chk("超长正文按 limit 截断", len(W._pick(PAGE, "价格保修发货", 60)[0]) <= 60)

# ---- 4. fetch_page 接上 query ----
print("— fetch_page 带问题 —")
_orig = W._fetch
W._fetch = lambda url: ("测试页", PAGE, "", "text/html")
try:
    out = W.fetch_page("http://example.com", query="价格和保修")
    chk("回执说清按什么摘的", "按「价格和保修」挑了" in out, out[:80])
    chk("回了段落而不是整篇", "48 小时" not in out, out[:80])
    chk("标题和链接还在", "《测试页》" in out and "example.com" in out)

    miss = W.fetch_page("http://example.com", query="期货原油")
    chk("没命中就明说，并且照旧给开头", "没找到和「期货原油」相关" in miss, miss[:80])
    chk("没命中时仍给正文，不是空手", "3999" in miss, miss[:80])

    plain = W.fetch_page("http://example.com")
    chk("不带 query 时行为不变（老路子）", "正文共" in plain and "按「" not in plain,
        plain[:60])

    paged = W.fetch_page("http://example.com", offset=20, max_chars=50)
    chk("老参数 offset/max_chars 照旧好使", "这次给 21–" in paged, paged[:80])
finally:
    W._fetch = _orig

# ---- 5. 工具表里得有这个参数 ----
print("— 工具签名 —")
from core.tools import registry as treg                     # noqa: E402
from core.tools.loader import load_builtin                  # noqa: E402

load_builtin()
tool = treg.REGISTRY.get("fetch_page")
props = (tool.parameters or {}).get("properties") or {}
chk("fetch_page 注册了 query 参数", "query" in props, list(props))
chk("query 有中文说明，模型知道什么时候用",
    "关键词" in (props.get("query", {}).get("description") or ""), props.get("query"))
chk("描述里教了「长页面优先用它」", "长页面" in tool.description, tool.description[:40])

print(f"\n网页摘段测试：{PASS} 通过 / {FAIL} 失败")
sys.exit(0 if FAIL == 0 else 1)
