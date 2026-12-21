"""把密钥从回执和会话里抹掉。

为什么要有这一层：壳会读文件、跑命令、上网，工具回执原样回给模型——而模型在云上。
本机 `config\\config.json` 里躺着 API key，一句「看看我的配置」就能把它整段发出去；
会话还要落盘，泄漏一次就收不回来，也没有"撤销"这回事。

所以设两道闸：
  1. 工具回执出去之前 —— 不让它上云（`agent._run_group`）；
  2. 会话落盘之前 —— 不让它留在盘上（`store.save`）。

只认「长得像密钥」的东西，不做通用脱敏：宁可漏掉一些冷门格式，也别把正常文本糊成一片。
打码后保留前 6 个字符，够人认出「这是哪个 key」，不够拿去用。
"""
from __future__ import annotations

import re

# 一眼能认出来的密钥本体（不依赖上下文）
KEY_RULES = [
    ("sk 密钥", re.compile(r"\bsk-[A-Za-z0-9_\-]{24,}")),
    ("GitHub 令牌", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}")),
    ("AWS 访问键", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("Google 密钥", re.compile(r"\bAIza[0-9A-Za-z_\-]{30,}")),
]

# 带字段名的：抓的是字段值，不是整行；引号可有可无
FIELD_RE = re.compile(
    r"""(?ix)\b (api[_-]?key | access[_-]?key | secret[_-]?key | token | secret | password | passwd) \b
        ( \s* [:=] \s* ) ( ["']? ) ( [^\s"',]{12,} ) \3""")

# HTTP 头里的 Bearer：整行里只有 token 是要藏的
BEARER_RE = re.compile(r"(?i)\b(bearer\s+)([A-Za-z0-9._\-]{12,})")

SECRET_MIN = 12         # 短于这个长度的一律不当密钥
_PLACEHOLDER = re.compile(r"(?i)^(sk-)?(local|test|dummy|none|null|changeme|x{4,}|\*{4,}|\u2026)$")


def _mask(s: str) -> str:
    """打码：留前 6 个字符 + 长度。留 6 位是为了人能认出是哪一把，不够拿去用。"""
    head = s[:6]
    return f"{head}…（{len(s)} 位，已打码）"


def known(cfg: dict) -> list:
    """把配置里所有真的在用的密钥收出来。

    为什么要单独收：格式怪一点的自建服务（`sk-strat...`）不一定命中上面的规则，
    但这几个字符串是**确定**要藏的——按原样整串替换，比猜格式靠谱。
    """
    out = []

    def add(v):
        if not isinstance(v, str):
            return
        v = v.strip()
        # `sk-local` / `sk-test` 这类占位符不是密钥，抹了反而让人以为配错了
        if len(v) < SECRET_MIN or _PLACEHOLDER.match(v) or v in out:
            return
        out.append(v)

    if isinstance(cfg, dict):
        add(cfg.get("api_key"))
        for p in (cfg.get("providers") or {}).values():
            if isinstance(p, dict):
                add(p.get("api_key"))
                add((p.get("headers") or {}).get("Authorization"))
    # 长的先替换，否则短的可能是长的子串，替换完长的就认不出了
    return sorted(out, key=len, reverse=True)


def scrub(text: str, extra=()) -> tuple:
    """把文本里像密钥的部分打码。返回 (新文本, 打了几处)。"""
    if not text or not isinstance(text, str):
        return text, 0
    n = 0

    for k in extra or ():
        if k and len(k) >= SECRET_MIN and k in text:
            n += text.count(k)
            text = text.replace(k, _mask(k))

    for _name, rx in KEY_RULES:
        def repl(m, _rx=rx):
            nonlocal n
            n += 1
            return _mask(m.group(0))
        text = rx.sub(repl, text)

    def field_repl(m):
        nonlocal n
        n += 1
        return m.group(1) + m.group(2) + m.group(3) + _mask(m.group(4)) + m.group(3)

    text = FIELD_RE.sub(field_repl, text)

    def bearer_repl(m):
        nonlocal n
        n += 1
        return m.group(1) + _mask(m.group(2))

    text = BEARER_RE.sub(bearer_repl, text)
    return text, n


def scrub_deep(obj, extra=()):
    """把 dict / list / str 里的每一段字符串都过一遍。会话落盘用这个。"""
    if isinstance(obj, str):
        return scrub(obj, extra)[0]
    if isinstance(obj, list):
        return [scrub_deep(x, extra) for x in obj]
    if isinstance(obj, dict):
        return {k: scrub_deep(v, extra) for k, v in obj.items()}
    return obj
