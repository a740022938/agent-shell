"""chart_make：柱状 / 折线 / 饼图 PNG，含多系列、缺省命名与错误分支。

每类图都真落盘再用 PIL 打开核尺寸；数据个数对不上、坏类型等走回执分支。
最后过一遍产物台账。
"""
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PIL import Image  # noqa: E402

from core import config, tools, verify  # noqa: E402
from core.tools import registry  # noqa: E402
from core.tools.builtin import fs  # noqa: E402

checks = []


def check(name, ok, detail=""):
    checks.append(ok)
    print(("  OK  " if ok else "  FAIL") + f" {name}" + (f" — {detail}" if detail else ""))


def call(name, args):
    try:
        return registry.call(name, args)
    except Exception as e:                    # noqa: BLE001
        return f"{type(e).__name__}: {e}"


def main():
    work = ROOT / "data" / "chart-test"
    bak = ROOT / "data" / "chart-test-bak"
    shutil.rmtree(work, ignore_errors=True)
    shutil.rmtree(bak, ignore_errors=True)
    work.mkdir(parents=True)
    fs.BACKUP_ROOT = bak

    cfg = config.load()
    cfg["work_dir"] = str(work)
    cfg["access"] = "full"
    tools.configure(cfg)
    tools.load_all()

    labels = ["一月", "二月", "三月", "四月"]

    # ---- 1. 柱状单系列 ----
    print("1. 柱状单系列")
    r = call("chart_make", {"chart_type": "bar", "title": "月销量", "labels": labels,
                            "values": [12, 25, 18, 30], "y_label": "销量", "out": "bar.png"})
    ib = Image.open(work / "bar.png")
    check("柱状落盘", ib.size[0] > 100 and ib.size[1] > 100, ib.size)
    check("回执报类别与系列", "4 个类别、1 个系列" in r, r)

    # ---- 2. 折线 ----
    print("2. 折线")
    r2 = call("chart_make", {"chart_type": "line", "labels": labels, "values": [3, 7, 5, 9],
                             "out": "line.png"})
    il = Image.open(work / "line.png")
    check("折线落盘", il.size[0] > 100, il.size)

    # ---- 3. 饼图 ----
    print("3. 饼图")
    r3 = call("chart_make", {"chart_type": "pie", "title": "占比", "labels": labels,
                              "values": [30, 25, 25, 20], "out": "pie.png"})
    ip = Image.open(work / "pie.png")
    check("饼图落盘", ip.size[0] > 100, ip.size)

    # ---- 4. 多系列分组柱状 ----
    print("4. 多系列")
    r4 = call("chart_make", {"chart_type": "bar", "labels": ["甲", "乙", "丙"],
                             "series": [{"name": "上半年", "values": [10, 20, 15]},
                                       {"name": "下半年", "values": [8, 18, 22]}],
                             "out": "multi.png"})
    im = Image.open(work / "multi.png")
    check("多系列落盘", im.size[0] > 100, im.size)
    check("回执报两系列", "2 个系列" in r4, r4)

    # ---- 5. 缺省 out：按标题命名 ----
    print("5. 缺省命名")
    call("chart_make", {"chart_type": "line", "title": "季度趋势", "labels": labels,
                        "values": [1, 2, 3, 4]})
    check("按标题落盘", (work / "季度趋势.png").exists(), list(work.iterdir()))

    # ---- 6. 错误分支 ----
    print("6. 错误分支")
    check("坏类型", "取值须是" in call("chart_make", {"chart_type": "雷达", "labels": labels}))
    check("空 labels", "labels" in call("chart_make", {"chart_type": "bar", "labels": []}))
    check("缺数据", "series" in call("chart_make", {"chart_type": "bar", "labels": labels}))
    check("个数对不上", "对不上" in call("chart_make",
          {"chart_type": "bar", "labels": labels, "values": [1, 2, 3]}))

    # ---- 7. 台账 ----
    print("7. 台账")
    ledger = []
    verify.note(ledger, "chart_make", {"chart_type": "bar", "out": "bar.png"})
    v = verify.check(ledger, str(work), answer="画好了")
    check("产物记进账", any("bar.png" in x for x in v["lines"]), v["lines"])

    ok = all(checks)
    print(f"\nchart_make 测试 {sum(checks)}/{len(checks)}:", "通过" if ok else "失败")
    shutil.rmtree(work, ignore_errors=True)
    shutil.rmtree(bak, ignore_errors=True)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
