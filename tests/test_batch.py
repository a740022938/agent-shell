"""批量执行器的回归测试：参数从哪来、挂一条怎么办、交账对不对。

要钉死的错，全是"批量跑完才发现"的那类：

  1. **来源贪心**——同时给了 items 和 from_dir，它悄悄挑一个跑，跑完你还以为跑的是另一个
  2. **序号对不上**——用户自己在参数里写了 i=99，报告里显示第 1 条，账本彻底废
  3. **一条挂了全批陪葬**——on_fail=continue 却停了，或者 on_fail=stop 却接着跑
  4. **干跑真跑**——说好只列不跑，结果真把 500 个文件动了

真跑的那几条用一个只含 wait 的临时流程（不碰任何窗口），跑完删掉。

跑法：venv\\Scripts\\python.exe tests\\test_batch.py
"""
from __future__ import annotations

import sys
from pathlib import Path
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core import batch, flows                        # noqa: E402
from core import attach                                 # noqa: E402

# 截图 / 存图的测试要改道：不改的话每跑一次就往 data\attachments 落几张哈希命名的孤儿。
attach.DIR = tempfile.mkdtemp(prefix="attach-test-")   # 别往用户附件库里存图

PASS = FAIL = 0


def ok(cond, what: str) -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {what}")
    else:
        FAIL += 1
        print(f"  FAIL  {what}")


def no_raise(fn, *a, **kw) -> str:
    """跑一下，返回异常消息；不抛就返回空串。"""
    try:
        fn(*a, **kw)
        return ""
    except Exception as e:                            # noqa: BLE001
        return f"{type(e).__name__}: {e}"


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="bat-"))
    made: list[str] = []

    # ---------------------------------------------------------- 1. 一条参数
    print("\n[1] _from_items")
    r = batch._from_items([{"a": 1}, "裸字符串", 3])
    ok(len(r) == 3, "三条都收下")
    ok(r[0] == {"a": 1}, "dict 原样保留")
    ok(r[1] == {"value": "裸字符串"}, "字符串包成 value")
    ok(r[2] == {"value": "3"}, "数字也包成 value 字符串")
    ok(batch._from_items(None) == [], "None 当空")

    # ---------------------------------------------------------- 2. 序号
    print("\n[2] _vars_of")
    v = batch._vars_of({"save_path": "D:\\a.txt", "i": "99", "n": "98"}, 3, 10)
    ok(v["i"] == "3", "用户写的 i 被实际序号盖掉")
    ok(v["n"] == "2", "n 从 0 起")
    ok(v["total"] == "10", "total 是总条数")
    ok(v["save_path"] == "D:\\a.txt", "自己的参数不动")
    ok(batch._vars_of({"x": None}, 1, 1)["x"] == "", "None 值变空串不写 'None'")

    # ---------------------------------------------------------- 3. 清单文件
    print("\n[3] _from_file")
    lst = tmp / "list.txt"
    lst.write_text("# 注释行\n\n  D:\\one.txt  \nD:\\two.txt\n   \n# 尾巴\n",
                   encoding="utf-8")
    r = batch._from_file(str(lst))
    ok(len(r) == 2, "空行和 # 行都跳过")
    ok(r[0] == {"value": "D:\\one.txt"}, "首尾空白剪掉")
    ok(no_raise(batch._from_file, str(tmp / "没有这个.txt")) != "", "清单不存在要报错")

    # ---------------------------------------------------------- 4. 目录
    print("\n[4] _from_dir")
    d = tmp / "in"
    (d / "sub").mkdir(parents=True)
    (d / "a.txt").write_text("a", encoding="utf-8")
    (d / "b.md").write_text("b", encoding="utf-8")
    (d / "sub" / "c.txt").write_text("c", encoding="utf-8")

    ok(len(batch._from_dir(str(d), "*", False)) == 2, "不递归只有顶层两个文件")
    ok(len(batch._from_dir(str(d), "*.txt", False)) == 1, "*.txt 只一个")
    ok(len(batch._from_dir(str(d), "*.txt,*.md", False)) == 3 - 1, "逗号分隔多个模式")
    ok(len(batch._from_dir(str(d), "*.txt;*.md", False)) == 2, "分号也认")
    ok(len(batch._from_dir(str(d), "*.txt", True)) == 2, "递归能进子目录")
    ok(len(batch._from_dir(str(d), "*.txt,*.txt", True)) == 2, "重复模式不重复收")

    one = batch._from_dir(str(d), "*.md", False)[0]
    ok(one["name"] == "b.md" and one["stem"] == "b" and one["ext"] == ".md",
       "name/stem/ext 三个都对")
    ok(one["dir"] == str(d), "dir 是所在目录")
    ok(Path(one["file"]) == d / "b.md", "file 是完整路径")
    ok(no_raise(batch._from_dir, str(tmp / "没有这个目录"), "*", False) != "",
       "目录不存在要报错")
    ok(no_raise(batch._from_dir, str(d / "a.txt"), "*", False) != "",
       "给的是文件不是目录也要报错")

    # ---------------------------------------------------------- 5. 合并
    print("\n[5] expand")
    ok(no_raise(batch.expand) != "", "什么都不给要报错")
    ok(no_raise(batch.expand, items=[{"a": 1}], from_dir=str(d)) != "",
       "items 和 from_dir 同时给要报错，不许猜")
    ok(no_raise(batch.expand, items=[{"a": 1}], from_file=str(lst)) != "",
       "items 和 from_file 同时给也要报错")
    ok(no_raise(batch.expand, from_dir=str(d), from_file=str(lst)) != "",
       "from_dir 和 from_file 同时给也要报错")
    ok(len(batch.expand(items=[{"a": 1}, {"a": 2}, {"a": 3}], limit=2)) == 2,
       "limit 截前两条")
    ok(len(batch.expand(items=[{"a": 1}], limit=0)) == 1, "limit=0 表示不截")
    ok(no_raise(batch.expand, items=[{"a": i} for i in range(batch.MAX_ITEMS + 1)]) != "",
       f"超过 {batch.MAX_ITEMS} 条要拦住")
    ok(len(batch.expand(items=[{"a": i} for i in range(batch.MAX_ITEMS)])) == batch.MAX_ITEMS,
       "正好 MAX_ITEMS 条放行")

    # ---------------------------------------------------------- 6. 摘要
    print("\n[6] _short")
    ok("全成" in batch._short("步骤 1 ✓\n步骤 2 ✓\n跑完了，2 步全成，共用 1.0s。", True),
       "成功时取末尾汇总那句")
    ok("✗" in batch._short("步骤 1 ✓\n步骤 2 ✗ 找不到窗口\n共 1 成", False),
       "失败时取带 ✗ 的那句")
    ok(batch._short("", True) == "", "空报告返回空串")

    # ---------------------------------------------------------- 7. 干跑
    print("\n[7] run 干跑")
    name_ok = "__t_batch_ok__"
    name_bad = "__t_batch_bad__"
    flows.save(name_ok, [{"do": "wait", "seconds": 0.01}], note="测试用，跑完删")
    flows.save(name_bad, [{"do": "focus", "window": "这个窗口__根本不存在__"}],
               note="测试用，跑完删")
    made += [name_ok, name_bad]

    r = batch.run(name_ok, items=[{"a": 1}, {"a": 2}, {"a": 3}], dry_run=True)
    ok(r["total"] == 3 and r["skipped"] == 3, "干跑全部记成跳过")
    ok(all(x["ok"] is None for x in r["rows"]), "干跑的每条 ok 是 None，不是 True")
    ok(r["ok"] == 0 and r["fail"] == 0, "干跑不算成也不算败")
    ok(r["log"] == "", "干跑不写账本")
    ok(no_raise(batch.run, "__根本没有这个流程__", items=[{"a": 1}], dry_run=True) != "",
       "干跑也不许拿错流程名糊弄过去")

    # ---------------------------------------------------------- 8. 真跑
    print("\n[8] run 真跑（只含 wait 的临时流程）")

    r = batch.run(name_ok, items=[{"a": 1}, {"a": 2}], gap=0)
    ok(r["ok"] == 2 and r["fail"] == 0, "两条都成")
    ok(len(r["rows"]) == 2 and r["rows"][0]["i"] == 1, "行序号从 1 起")
    ok(r["log"] and Path(r["log"]).exists(), "交账写了账本，路径是真的")
    log_txt = Path(r["log"]).read_text(encoding="utf-8")
    ok("共 2 条" in log_txt and "成 2" in log_txt, "账本头一行写清了成几条")
    clean_logs([r["log"]])

    r = batch.run(name_bad, items=[{"a": 1}, {"a": 2}, {"a": 3}], gap=0)
    ok(r["fail"] == 3 and r["ok"] == 0, "on_fail=continue：三条全败但都跑了")
    ok(r["stopped"] is False, "continue 不置 stopped")
    ok(all(x["say"] for x in r["rows"]), "每条都留了一句失败原因，不是空白")
    clean_logs([r["log"]])

    r = batch.run(name_bad, items=[{"a": 1}, {"a": 2}, {"a": 3}], on_fail="stop", gap=0)
    ok(r["fail"] == 1 and len(r["rows"]) == 1, "on_fail=stop：第一条败就停")
    ok(r["stopped"] is True, "stop 时 stopped=True")
    ok(r["skipped"] == 2, "剩下两条记成跳过")
    clean_logs([r["log"]])

    # 名字打错、流程是空的：必须一条都不跑。以前这里会跑出「3 成 0 败」的假账
    # （flows.run 返回「没有叫…的流程」，里面没有 ✗，旧判成规则把它当成功）
    ok(no_raise(batch.run, "__根本没有这个流程__", items=[{"a": 1}], gap=0) != "",
       "流程不存在时整批不跑，直接报错")
    name_empty = "__t_batch_empty__"
    flows.save(name_empty, [], note="测试用，跑完删")
    made.append(name_empty)
    ok(no_raise(batch.run, name_empty, items=[{"a": 1}], gap=0) != "",
       "空流程也拦下来，不产出假账")

    # ---------------------------------------------------------- 收尾
    print("\n[9] 收尾")
    for nm in made:
        ok(flows.delete(nm) is True, f"删掉临时流程 {nm}")
    ok(True, f"临时目录留在 {tmp}（系统重启自清）")

    print(f"\n{'=' * 46}\n  PASS {PASS}   FAIL {FAIL}\n{'=' * 46}")
    return 0 if FAIL == 0 else 1


def clean_logs(paths) -> None:
    for p in paths:
        try:
            Path(p).unlink(missing_ok=True)
        except Exception:                             # noqa: BLE001
            pass


if __name__ == "__main__":
    sys.exit(main())
