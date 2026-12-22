"""模型档位建议（只给倾向，不自动切）。

按任务难度把活儿分三档：
    cheap    简单问答 / 寒暄 / 摘抄 / 单步整理 → 便宜快档
    balanced  一般多步、常规改文件 → 中间档
    strong   写代码 / 调试 / 架构 / 迁移这类要推理的硬活 → 强推理档

规则式判定，不调模型、不烧额度：命中信号词 + 长度打分。真要自动路由是后面的事，
这里只给一个倾向和命中理由，切不切换由人拍板。
"""

# 硬活信号：命中越多越偏强推理档
STRONG_WORDS = [
    "代码", "程序", "函数", "脚本", "bug", "报错", "异常", "调试", "debug",
    "重构", "编译", "测试", "pytest", "实现", "开发", "架构", "部署", "数据库",
    "sql", "接口", "api", "配置", "迁移", "改造", "批量", "规划", "方案",
    "分析", "对比", "为什么", "设计", "推理", "证明", "重构", "修一下", "改一下",
]

# 轻活信号：命中偏快档
LIGHT_WORDS = [
    "你好", "您好", "谢谢", "翻译", "总结", "列出", "复制", "是什么", "多少",
    "几点", "天气", "笑话", "问候", "在吗",
]

TIER_LABEL = {
    "cheap": "便宜快档",
    "balanced": "中间档",
    "strong": "强推理档",
}

# 阈值：累计分数 ≥STRONG 判强，≥LIGHT 判中间，否则快档
_STRONG_SCORE = 3
_BALANCED_SCORE = 1


def suggest(task: str) -> dict:
    """给一段任务描述打档位建议。

    返回 `{tier, score, hits, label, reason}`；`tier` 是建议档位，
    `hits` 是命中的强信号词（给理由用）。不读配置、不改状态。
    """
    text = task or ""
    score = 0
    hits = []
    for w in STRONG_WORDS:
        if w in text:
            score += 2
            hits.append(w)
    for w in LIGHT_WORDS:
        if w in text:
            score -= 1
    if len(text) >= 200:
        score += 1

    if score >= _STRONG_SCORE:
        tier = "strong"
    elif score >= _BALANCED_SCORE:
        tier = "balanced"
    else:
        tier = "cheap"

    reason = "、".join(hits[:5]) if hits else "无明显硬活信号"
    return {
        "tier": tier,
        "score": score,
        "hits": hits,
        "label": TIER_LABEL[tier],
        "reason": reason,
    }
