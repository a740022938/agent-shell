"""旧会话能被翻回来：摘要（gist）、关键词检索、最近索引、两个工具的口径。

重点验五件事：
1. 摘要取的是**最后一句答复**（标题那句「动手吧！」看不出任何东西）；
2. 检索是 AND：多给一个词就得同时出现，不能越搜越多；
3. 回来的是**片段**不是整份会话——整份倒进上下文一次就吃光窗口；
4. 不合规的 id 不许穿出 sessions 目录；
5. 搜不到就说搜不到，不瞎编。
"""
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import config, store  # noqa: E402
from core.session import Session  # noqa: E402
from core.tools.builtin import history as hist  # noqa: E402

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
    tmp = ROOT / "data" / "test-history"
    shutil.rmtree(tmp, ignore_errors=True)
    config.DATA_DIR = tmp
    store._dir()

    print("— 摘要 gist —")
    empty = Session()
    chk("没答复时摘要是空", empty.auto_gist() == "", repr(empty.auto_gist()))

    s = Session()
    s.add_user("动手吧！")
    s.add_assistant("完成 list_tools 元工具：工具 46 内置 / 含 MCP 共 65。已提交 d337581，下一步验界面。")
    chk("摘要取最后一句答复", s.auto_gist().startswith("完成 list_tools"), s.auto_gist())
    chk("摘要只留第一句", "下一步" not in s.auto_gist(), s.auto_gist())

    s.add_assistant("| 落盘 | D:\\x.txt，1200 字 |\n| 核对 | 回读一致 |")
    g = s.auto_gist()
    chk("表格开头的竖线被剥掉", not g.startswith("|"), g)
    chk("摘要跟着最后一条走", "落盘" in g, g)

    long = Session()
    long.add_assistant("很长的答复" * 40)
    chk("超长摘要截断带省略号", long.auto_gist(20).endswith("…"), long.auto_gist(20))
    chk("摘要长度守上限", len(long.auto_gist(20)) <= 21, len(long.auto_gist(20)))

    print("— 落盘带摘要 —")
    p = store.save(s)
    chk("会话文件存下来了", p.is_file())
    meta = [m for m in store.list_meta() if m["id"] == s.id][0]
    chk("list_meta 带 gist", bool(meta.get("gist")), str(meta))
    chk("重新载入摘要还在", store.load(s.id).gist == meta["gist"])

    print("— 关键词检索 —")
    a = Session()
    a.add_user("回归脚本是哪个")
    a.add_assistant("回归是 tests\\regress.ps1，60 个脚本，134 秒全绿。")
    time.sleep(0.01)
    store.save(a)

    b = Session()
    b.add_user("脚本怎么批量改名")
    b.add_assistant("用 fs_batch，正则批量改名。")
    time.sleep(0.01)
    store.save(b)

    rows = store.search("脚本")
    chk("单词命中两个会话", len(rows) == 2, [r["title"] for r in rows])
    chk("最近更新的排前面", rows[0]["id"] == b.id, [r["id"] for r in rows])

    rows = store.search("脚本 regress")
    chk("全中的排最前", bool(rows) and rows[0]["id"] == a.id,
        [r["id"] for r in rows])
    chk("只中一个词的也不丢", any(r["id"] == b.id for r in rows),
        [r["id"] for r in rows])
    chk("记下命中了哪几个词", rows[0]["matched"] == ["脚本", "regress"],
        rows[0]["matched"])

    chk("片段里含它自己的命中词",
        all(h["word"] in h["text"] for h in rows[0]["hits"]), rows[0]["hits"])
    chk("片段带角色", rows[0]["hits"][0]["role"] in ("user", "assistant"),
        rows[0]["hits"][0]["role"])

    print("— 片段不吐整份 —")
    big = Session()
    big.add_user("大文件")
    big.add_assistant("开头" + "废话" * 400 + "目标词" + "废话" * 400)
    store.save(big)
    r = store.search("目标词", limit=1)
    snip = r[0]["hits"][0]["text"] if r else ""
    chk("命中了", "目标词" in snip, snip[:60])
    chk("只回片段，不整条回吐", len(snip) < 300, len(snip))
    chk("片段两头有省略号", snip.startswith("…") and snip.endswith("…"), snip[:20])

    print("— 标题也能命中 —")
    t = Session()
    t.add_user("磁盘清理那件事")
    store.save(t)
    rows = store.search("磁盘清理")
    chk("没答复也能按标题搜到", len(rows) == 1 and rows[0]["id"] == t.id,
        [r["title"] for r in rows])

    print("— 最近索引 —")
    rec = store.recent(3)
    chk("最近 3 个", len(rec) == 3, len(rec))
    chk("按更新倒序", rec[0]["updated"] >= rec[-1]["updated"])
    chk("排除当前会话", all(m["id"] != a.id for m in store.recent(5, exclude=a.id)))

    print("— id 闸门 —")
    chk("正常 id 放行", store.safe_id("20261220-042222-52fe") == "20261220-042222-52fe")
    for bad in ("../config", "a/b", "..", "", "x y", "\\evil"):
        chk(f"挡掉 {bad or '空串'}", store.safe_id(bad) == "", store.safe_id(bad))

    print("— find_sessions —")
    out = hist.find_sessions("regress")
    chk("回会话 id", a.id in out, out[:200])
    chk("回标题", "回归脚本是哪个" in out, out[:200])
    chk("回结果摘要", "结果：" in out, out[:300])
    chk("回命中片段", "regress.ps1" in out, out[:400])
    chk("告诉接下来读哪个", "read_session" in out, out[-200:])
    chk("空关键词不硬搜", "给个关键词" in hist.find_sessions(""))
    out = hist.find_sessions("脚本 绝不存在的词")
    chk("没全中时明说，别让人以为搜到了", "没有同时出现" in out, out[:200])
    chk("没全中时把命中词列出来", "命中词：" in out, out[:400])
    chk("一个都没有的词要点名，让它别再换词硬搜", "都没出现过" in out, out[:400])
    out = hist.find_sessions("绝对不存在的词zzz")
    chk("搜不到就照实说", "没找到" in out, out)
    chk("搜不到也给下一步", "recall" in out, out)

    print("— read_session —")
    out = hist.read_session(a.id, 10)
    chk("回标题与条数", "共 2 条" in out, out[:120])
    chk("回正文", "regress.ps1" in out, out)
    chk("标出谁说的", "用户：" in out and "我：" in out, out[:200])
    out = hist.read_session("../config")
    chk("坏 id 直接拒", "不像会话 id" in out, out)
    out = hist.read_session("20200101-000000-0000")
    chk("没这个会话就说没有", "没有 id" in out, out)
    out = hist.read_session(b.id, 1)
    chk("last 生效只回一条", out.count("[1]") == 1 and "[2]" not in out, out)
    chk("还有更早的要提示", "更早的" in out, out)

    ok = FAIL == 0
    print(f"\n旧会话检索：{PASS} 通过 / {FAIL} 失败")
    shutil.rmtree(tmp, ignore_errors=True)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
