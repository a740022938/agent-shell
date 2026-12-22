# -*- coding: utf-8 -*-
"""K5 模型档位建议：规则式分档，只给倾向不碰配置。"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import route  # noqa: E402

ok = 0
fail = 0


def check(name, cond, extra=""):
    global ok, fail
    if cond:
        ok += 1
        print(f"  OK   {name}")
    else:
        fail += 1
        print(f"  FAIL {name}  {extra}")


print("档位建议测试")

r = route.suggest("你好，谢谢啦")
check("寒暄归快档", r["tier"] == "cheap", str(r))

r = route.suggest("翻译这句话是什么意思")
check("摘抄翻译归快档", r["tier"] == "cheap", str(r))

r = route.suggest("帮我写个 python 脚本，调试这个 bug，跑 pytest 测试")
check("代码调试归强档", r["tier"] == "strong", str(r))
check("强档带命中理由", len(r["hits"]) >= 2, str(r["hits"]))

r = route.suggest("把这个文件里的错别字改一下")
check("单步改动归中间档", r["tier"] == "balanced", str(r))

r = route.suggest("")
check("空串归快档", r["tier"] == "cheap", str(r))

# 纯函数：返回里不携带可改状态的句柄
check("结果带档位标签", r["label"] == route.TIER_LABEL[r["tier"]], str(r))
r2 = route.suggest("分析这个方案，对比两种架构为什么这么设计")
check("分析对比归强档", r2["tier"] == "strong", str(r2))

print(f"\n档位建议测试 {ok}/{ok + fail}: " + ("通过" if not fail else "有失败"))
sys.exit(1 if fail else 0)
