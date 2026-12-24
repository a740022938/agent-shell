"""上下文预算：估算 token，超了就从最老的开始丢。

为什么要自己估：接口只在流结束时给一次真实 usage，可每次请求前就得决定
"这次带多少历史"，等不了。估算偏了也不致命——每拿到一次真实值就校正一次
比例，几次之后就很准了（比例存在会话里，下次打开还能接着用）。

丢的只是"这次请求带什么"，会话文件一个字都不动，所以想翻旧账随时能翻。
"""
import json

DEFAULTS = {
    "max_tokens": 60000,     # 模型窗口大小（DeepSeek 是 64K）
    "reserve": 8000,         # 留给模型自己写回复，别全喂进去
    "min_keep": 2,           # 至少留最近这么多条，宁可挤也别只剩个系统提示
}

RATIO_MIN, RATIO_MAX = 0.4, 4.0

IMAGE_TOKENS = 1024      # 一张图按这个数估：太低会算漏，太高会把图当怪物赶出上下文


def settings(cfg: dict) -> dict:
    c = dict(DEFAULTS)
    for k, v in (cfg.get("context") or {}).items():
        if v is not None and k in c:
            c[k] = v
    c["budget"] = max(1000, int(c["max_tokens"]) - int(c["reserve"]))
    c["min_keep"] = max(1, int(c["min_keep"]))
    return c


def chars_to_tokens(s: str) -> int:
    """中文字按 1 token/字，其余按 4 字符/token，末尾 +1 兜底。"""
    if not s:
        return 0
    wide = 0
    for ch in s:
        o = ord(ch)
        if (0x3400 <= o <= 0x9FFF or 0xF900 <= o <= 0xFAFF
                or 0x3000 <= o <= 0x303F or 0xFF00 <= o <= 0xFFEF):
            wide += 1
    return int(wide * 1.05 + (len(s) - wide) / 3.4) + 1


def _part_tokens(p) -> int:
    """多模态的一段。图片按固定值算，绝不按 base64 字符数算——
    那是几万个字符，按它估的话一张图就能把整个上下文预算吃光。"""
    if not isinstance(p, dict):
        return 0
    if p.get("type") == "image_url":
        return IMAGE_TOKENS
    if p.get("type") == "text":
        return chars_to_tokens(p.get("text") or "")
    return chars_to_tokens(json.dumps(p, ensure_ascii=False))


def _msg_tokens(m: dict) -> int:
    total = 4                                    # 每条消息的角色/分隔开销
    content = m.get("content")
    if isinstance(content, str):
        total += chars_to_tokens(content)
    elif isinstance(content, list):
        total += sum(_part_tokens(p) for p in content)
    elif content:
        total += chars_to_tokens(json.dumps(content, ensure_ascii=False))
    if m.get("tool_calls"):
        total += chars_to_tokens(json.dumps(m["tool_calls"], ensure_ascii=False))
    return total


def estimate(messages: list, extra_chars: int = 0, ratio: float = 1.0) -> int:
    total = sum(_msg_tokens(m) for m in messages)
    if extra_chars:
        total += chars_to_tokens("x" * extra_chars)   # 工具定义也占额度
    return max(1, int(total * ratio))


def fit(messages: list, budget: int, extra_chars: int = 0,
        ratio: float = 1.0, min_keep: int = 2):
    """按预算裁剪，分层保优先级。返回 (消息列表, 丢掉条数)。

    三层优先级（高的先保，低的先裁）：
      1. system（messages[0]，含跨会话记忆 / 项目卡 / 接续前情）——永远保留；
      2. 最近消息——尾部至少留 min_keep 条，宁可挤也别只剩系统提示；
      3. 早期消息——超预算时最先从头部丢掉。

    工具说明书走独立 extra 预算，不在本函数里被普通消息挤掉。
    messages[0] 必须是 system。
    """
    if len(messages) <= 1:
        return messages, 0
    if estimate(messages, extra_chars, ratio) <= budget:
        return messages, 0

    system, rest = messages[:1], messages[1:]
    used = estimate(system, extra_chars, ratio)
    start = len(rest)
    for i in range(len(rest) - 1, -1, -1):
        cost = _msg_tokens(rest[i])
        if used + cost > budget:
            break
        used += cost
        start = i

    # 最近消息保底：超预算也至少留 min_keep 条，系统提示之外不空手。
    if len(rest) - start < min_keep:
        start = max(0, len(rest) - min_keep)

    # 起点落在 tool 上说明它对应的 assistant 请求被丢了，接口会不认：
    # 能把它补回来就补，补不回来就一起丢掉。
    if start < len(rest) and rest[start].get("role") == "tool":
        j = start - 1
        if j >= 0 and rest[j].get("role") == "assistant":
            if estimate(system + rest[j:], extra_chars, ratio) <= budget:
                start = j
        while start < len(rest) and rest[start].get("role") == "tool":
            start += 1

    if start >= len(rest):                  # 兜底：别返回空历史
        start = max(0, len(rest) - min_keep)

    # 配对净化：裁剪后可能残留「孤儿 tool」（带对应 tool_calls 的 assistant 已被裁，
    # tool 回传却留下），或工具回传全丢的 assistant 调用。带着这些发请求，OpenAI
    # 兼容口会判消息配对非法、直接 400 把整轮断掉。这里按 id 重新配对，剔掉失配的。
    kept = rest[start:]
    assistant_ids = {
        c.get("id") for m in kept if m.get("role") == "assistant"
        for c in (m.get("tool_calls") or [])
    }
    clean = []
    for m in kept:
        if m.get("role") == "tool":
            if m.get("tool_call_id") not in assistant_ids:
                continue                    # 孤儿 tool：配对的 assistant 已被裁，剔
        if m.get("role") == "assistant" and m.get("tool_calls"):
            tcs = [c for c in m["tool_calls"] if c.get("id") in assistant_ids]
            if not tcs:
                if not (m.get("content") or "").strip():
                    continue                # 工具回传全丢、又没正文：整条剔
                m = {k: v for k, v in m.items() if k != "tool_calls"}
            else:
                m = dict(m)
                m["tool_calls"] = tcs
        clean.append(m)
    if not clean:
        # 兜底别返回空历史：只回退非 tool 的尾部消息，不能为保底把孤儿 tool 又放回来。
        clean = [m for m in kept[-min_keep:] if m.get("role") != "tool"]

    return system + clean, len(rest) - len(clean)


def calibrate(ratio: float, real: int, est: int) -> float:
    """拿真实用量校正估算比例，指数平滑，别被单次异常带跑。"""
    if real <= 0 or est <= 0:
        return ratio
    raw = max(RATIO_MIN, min(RATIO_MAX, real / est))
    return round(ratio * 0.7 + raw * 0.3, 3)


# ---------- 比例落地：按「服务商/模型」各记一份 ----------
# 不同模型的 tokenizer 差别很大（DeepSeek 中文约 0.7 token/字，Qwen 更碎），
# 同一家的不同模型也不能混用，所以键是 "deepseek/deepseek-chat" 这种形状。
# 学过一次就存下来，下次开新会话直接站在正确答案上。

def _ratio_path():
    from . import config
    return config.data_dir() / "ctx-ratio.json"


def load_ratio(name: str, fallback: str = None) -> float:
    """按 "服务商/模型" 取比例。老数据只按服务商记，取不到就退回去用 fallback。"""
    try:
        data = json.loads(_ratio_path().read_text(encoding="utf-8"))
        r = data.get(name)
        if r is None and fallback:
            r = data.get(fallback)
        return max(RATIO_MIN, min(RATIO_MAX, float(r or 1.0)))
    except Exception:
        return 1.0


def save_ratio(name: str, ratio: float) -> None:
    p = _ratio_path()
    try:
        data = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
        if abs(float(data.get(name) or 0) - ratio) < 0.02:   # 没实质变化就不写盘
            return
        data[name] = round(float(ratio), 3)
        p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass
