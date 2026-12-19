"""站点笔记测试：host 归一、增改删、容量淘汰、注入文本、和浏览器工具对接。

笔记要是记串了站点（把 A 站的 #kw 用到 B 站），比不记更糟，所以归一化这块测得细。
"""
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "mcp"))

import sites                                                  # noqa: E402

OK = 0
BAD = 0


def chk(name, cond, detail=""):
    global OK, BAD
    if cond:
        OK += 1
        print(f"  ok  {name}")
    else:
        BAD += 1
        print(f"  FAIL {name}  {detail}")


# 全程用临时目录，不碰 data/sites 里的真笔记
TMP = Path(tempfile.mkdtemp(prefix="sites-test-"))
sites.root = lambda: (TMP.mkdir(parents=True, exist_ok=True), TMP)[1]

print("— host 归一 —")
chk("整条 url 取 host", sites.norm_host("https://www.baidu.com/s?wd=x") == "www.baidu.com")
chk("带端口去掉端口", sites.norm_host("127.0.0.1:9222/x") == "127.0.0.1")
chk("大写转小写", sites.norm_host("WWW.Example.COM") == "www.example.com")
chk("带账号的取 @ 后面", sites.norm_host("https://u:p@a.com/x") == "a.com")
chk("裸 host 原样", sites.norm_host("github.com") == "github.com")
chk("file 页面不记", sites.norm_host("file:///D:/a.html") == "")
chk("浏览器内部页不记", sites.norm_host("chrome-error://chromewebdata/") == "")
chk("空串不记", sites.norm_host("") == "" and sites.norm_host(None) == "")
chk("www 不合并（两套页面不能混）",
    sites.norm_host("www.a.com") != sites.norm_host("a.com"))

print("— 增改查 —")
r = sites.add("a.com", "搜索框", "#kw", "placeholder 是「百度一下」")
chk("记下了", r["key"] == "搜索框" and r["selector"] == "#kw")
chk("一条就够", len(sites.notes_of("a.com")) == 1)
sites.add("a.com", "搜索按钮", "#su")
chk("能再加一条", len(sites.notes_of("a.com")) == 2)
sites.add("a.com", "搜索框", "#search-input", "改过选择器")
ns = sites.notes_of("a.com")
chk("同 key 是改不是加", len(ns) == 2, len(ns))
chk("改到了内容", next(n for n in ns if n["key"] == "搜索框")["selector"] == "#search-input")
chk("另一个站点互不干扰", sites.notes_of("b.com") == [])

print("— 记功与排序 —")
sites.touch_by_selector("a.com", "#search-input")
sites.touch_by_selector("a.com", "#search-input")
txt = sites.render("a.com")
chk("用过的排前面", txt.index("搜索框") < txt.index("搜索按钮"), txt)
chk("没点过的那条也还在", "搜索按钮" in txt and "#su" in txt, txt)
sites.touch_by_selector("a.com", "#不存在的选择器")      # 不该炸
chk("记功按选择器对齐、错的不算", len(sites.notes_of("a.com")) == 2)
chk("hit 只记在命中的那条上",
    next(n for n in sites.notes_of("a.com") if n["key"] == "搜索框")["hits"] == 2
    and next(n for n in sites.notes_of("a.com") if n["key"] == "搜索按钮")["hits"] == 0)

print("— 注入文本 —")
chk("有笔记才有文本", sites.render("a.com") != "" and sites.render("c.com") == "")
txt = sites.render("a.com")
chk("带头说明几条", "记过 2 条" in txt, txt)
chk("带选择器和改后的提示", "#search-input" in txt and "改过选择器" in txt, txt)
chk("提醒以页面为准", "以页面实际为准" in txt)

print("— 容量淘汰 —")
for i in range(sites.MAX_PER_HOST + 5):
    sites.add("big.com", f"项目{i}", f"#x{i}")
kept = sites.notes_of("big.com")
chk(f"最多留 {sites.MAX_PER_HOST} 条", len(kept) == sites.MAX_PER_HOST, len(kept))
chk("新的没被淘汰", any(n["key"] == f"项目{sites.MAX_PER_HOST + 4}" for n in kept))
chk("最老的被淘汰", not any(n["key"] == "项目0" for n in kept))

print("— 参数校验 —")
for bad, why in [("", "缺 key"), ("有key", "没有任何定位信息")]:
    try:
        if bad == "":
            sites.add("a.com", "", "#x")
        else:
            sites.add("a.com", "只有名字")
        chk(f"{why} 会拒绝", False)
    except ValueError:
        chk(f"{why} 会拒绝", True)
try:
    sites.add("", "x", "#y")
    chk("没域名会拒绝", False)
except ValueError:
    chk("没域名会拒绝", True)

print("— 删 —")
chk("删一条", sites.forget("a.com", "搜索按钮") == 1)
chk("剩下的是另一条", [n["key"] for n in sites.notes_of("a.com")] == ["搜索框"])
sites.forget("a.com")
chk("删整站清空", sites.notes_of("a.com") == [])
chk("文件本身留着（不算脏数据）", (TMP / "a.com.json").exists())

print("— 坏文件不炸 —")
(TMP / "broken.com.json").write_text("{这不是 json", encoding="utf-8")
chk("坏文件当没有", sites.load("broken.com") == {} or sites.notes_of("broken.com") == [])
chk("坏文件后还能正常写", sites.add("broken.com", "框", "#a")["key"] == "框")

print(f"\n站点笔记测试 {OK}/{OK + BAD}" + ("" if not BAD else "：有失败"))
sys.exit(0 if not BAD else 1)
