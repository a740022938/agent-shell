"""跨会话记忆：把「下次还会用到的事实」存成一份 Markdown，开工时自动带上。

为什么不用向量库：条目量级是几十到几百条，关键词和分节就够定位；
一份人能读、能手改的纯文本，比黑箱索引更容易判断「是哪句记歪了」。

记什么、不记什么由 system prompt 里的规则管，这里只负责存取：
- 一条 = 日期 + 一句话，按 `## 节名` 分组
- 总量有上限，满了会在 remember 时提醒（不自动删，删不删由人定）
- 会腐烂：同一条换句话又记一遍、事实改了老条目还留着。`tidy()` 管这个，
  但只动「几乎一样的重复」，过时与否永远只报不删——那得人来看。
"""
import re
import shutil
import time
from pathlib import Path

from . import config

PATH: Path = config.ROOT / "data" / "memory.md"
BACKUP_DIR: Path = config.ROOT / "data" / "memory.bak"

MAX_ITEMS = 80          # 总条数软上限，超了只提醒、不自动删
MAX_ITEM_CHARS = 200    # 落 L3 单条长度上限（remember 校验用，别动）
DIGEST_CHARS = 4000     # 注入 system prompt 的字数预算
STALE_DAYS = 180        # 超过这个天数没更新的，整理时列出来让人看一眼
KEEP_BACKUPS = 5        # 备份留几份
# 候选 / 项目卡摘要这类「提示性短句」的收紧上限，比落 L3 短：只是摆给模型判断用，
# 不需要把整段结论或表格带进去。
CAND_CHARS = 80         # 普通轮候选结论单条上限
CARD_CHANGE_CHARS = 120  # 项目卡「最近改动」单条上限

HEAD = """# 记忆

这里记的是「下次还会用到的事实」，不是过程。分节写，一条一句话。
由 Agent 自己维护；看着哪条不对，直接改这一行就行。
"""


def _read() -> list[tuple[str, list[tuple[str, str]]]]:
    """[(节名, [(日期, 正文), ...]), ...]。文件不在就当空的。"""
    if not PATH.exists():
        return []
    try:
        text = PATH.read_text(encoding="utf-8")
    except OSError:
        return []
    out: list[tuple[str, list[tuple[str, str]]]] = []
    cur = None
    for raw in text.splitlines():
        line = raw.rstrip()
        if line.startswith("## "):
            cur = (line[3:].strip(), [])
            out.append(cur)
            continue
        if cur is None:
            continue
        s = line.strip()
        if not s.startswith("- "):
            continue
        body = s[2:].strip()
        if not body:
            continue
        # 统一成「日期 · 正文」；老条目没带日期就补个空
        if " · " in body:
            date, _, txt = body.partition(" · ")
            if len(date) == 10 and date[4] == "-" and date[7] == "-":
                cur[1].append((date, txt.strip()))
                continue
        cur[1].append(("", body))
    return out


def _write(sections: list[tuple[str, list[tuple[str, str]]]]) -> None:
    lines = [HEAD.rstrip(), ""]
    for title, items in sections:
        lines.append(f"## {title}")
        lines.append("")
        for date, text in items:
            lines.append(f"- {date} · {text}" if date else f"- {text}")
        lines.append("")
    PATH.parent.mkdir(parents=True, exist_ok=True)
    PATH.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")


def count() -> int:
    return sum(len(items) for _, items in _read())


# 候选 / 摘要收短句的断句符：中文句读、分号、换行，以及英文句点后跟空格
# （版本号 v1.2.3 里句点后无空格，不会被误断）。
_SENT_SPLIT = re.compile(r"[。！？；;\n]|\.\s")


def tighten_summary(text: str, limit: int) -> str:
    """把模型结论收成一句干净短句：切首句、剥 markdown 噪声、按上限截断。

    只做规则化清洗，不替模型判断内容取舍；空串返回空。
    - 切句：在句读 / 分号 / 换行 / 英文句点+空格处断，取第一段；
    - 噪声：含表格管道符时截到第一个 `|` 前；剥行首列表 / 引用符号；
    - 截断：超 limit 裁掉并补省略号（限长内不补）。
    """
    body = (text or "").strip()
    if not body:
        return ""
    parts = _SENT_SPLIT.split(body, maxsplit=1)
    body = (parts[0] if parts else body).strip()
    body = " ".join(body.split())
    if "|" in body:                       # 表格行：管道符视为表格片段，截到它前面
        body = body.split("|", 1)[0].strip()
    body = body.lstrip(">*-–—· ").strip()
    if len(body) > limit:
        body = body[:limit].rstrip() + "…"
    return body


# ── 文本比对：判断「这两条是不是在说同一件事」 ──
# 用字符二元组的重叠系数（|A∩B| / min(|A|,|B|)），不用 Jaccard。
# Jaccard 会同时惩罚两边多出来的字，一条是另一条的扩写时也能低到 0.5；
# 重叠系数只看「短的那条是不是被长的包住了」，正合「换个说法又记一遍」这种情形。
_PUNCT = re.compile(r"[\s，。；：、！？（）()\[\]【】「」『』《》·\-—_,.;:!?\"'`~/\\|]+")


def _norm(s: str) -> str:
    return _PUNCT.sub("", (s or "").lower())


def _grams(s: str) -> set[str]:
    s = _norm(s)
    if len(s) < 2:
        return {s} if s else set()
    return {s[i:i + 2] for i in range(len(s) - 1)}


def similarity(a: str, b: str) -> float:
    """两条记忆有多像，0~1。二元组重叠系数，对整体面貌敏感。"""
    A, B = _grams(a), _grams(b)
    if not A or not B:
        return 0.0
    return len(A & B) / min(len(A), len(B))


def _lcs(a: str, b: str) -> int:
    """最长公共子序列长度（字符级）。滚动数组，n·m ≤ 200×200 量级够用。"""
    if not a or not b:
        return 0
    prev = [0] * (len(b) + 1)
    for i in range(1, len(a) + 1):
        cur = [0] * (len(b) + 1)
        ai = a[i - 1]
        for j in range(1, len(b) + 1):
            cur[j] = prev[j - 1] + 1 if ai == b[j - 1] else max(prev[j], cur[j - 1])
        prev = cur
    return prev[len(b)]


def containment(a: str, b: str) -> float:
    """短的那条有多大比例按顺序出现在长的里。

    跟 similarity 分工：二元组一遇到插入就断（「约 2 分钟」中间插个「（134 秒）」，
    插入点附近的二元组全废，句子越短掉得越狠——实测 0.9149 掉到 0.8750，正好卡在
    阈值两侧）。判断「是不是同一件事被补了细节」，得看骨架在不在，得用 LCS。
    """
    A, B = _norm(a), _norm(b)
    if not A or not B:
        return 0.0
    short, long_ = (A, B) if len(A) <= len(B) else (B, A)
    return _lcs(short, long_) / len(short)


# remember 认「同一件事」的线，比 tidy 松：这里是我刚看到的最新一版，
# 覆盖旧的比留下两条矛盾的强。用 containment 不用 similarity——补个细节
# （「约 2 分钟」里塞进「（134 秒）」）不该算另一件事。
# 实测：补括号 0.98、54→60 且补括号 0.93、真正不同的两条 0.20 左右。
REWRITE_THRESHOLD = 0.90
DUP_THRESHOLD = 0.80    # 到了这条线、且数字不打架 → 自动合并
CLASH_THRESHOLD = 0.62  # 到了这条线、但数字打架 → 报出来让人看，不动
# 实测：同一件事换了数字 0.71、端口 8686↔8188 0.89、
# 同主题不同内容 0.27、不相干 0.0。0.62 卡在中间，两头都不会误伤。

# 太短的条目容易「整条被长条包住」而误判：12 字以下一律不比。
DUP_MIN_CHARS = 12

# 「端口 8686」和「端口 8188」字面上九成一样，事实却相反——这种绝不能合并。
# 所以相似只是门票，进门还要核对硬事实：数字对不上就不许并，单列成「疑似改了」。
_NUM = re.compile(r"\d[\d.]*")


def _nums(s: str) -> set[str]:
    """句子里的数字。日期不算——它本来就天天变。"""
    s = re.sub(r"\d{4}-\d{2}-\d{2}", " ", s or "")
    return set(_NUM.findall(s))


def remember(section: str, text: str) -> str:
    """记一条。同一节里正文完全一样的不重写，只把日期推到今天。"""
    body = " ".join((text or "").split())
    if not body:
        return "没写内容。要说清记的是什么，一句话，比如「回归脚本用 tests\\regress.ps1，54 个」。"
    if len(body) > MAX_ITEM_CHARS:
        return (f"这条太长了（{len(body)} 字，上限 {MAX_ITEM_CHARS}）。"
                "记忆只放结论，把推导和过程留在对话里。")

    title = (section or "其它").strip() or "其它"
    today = time.strftime("%Y-%m-%d")
    sections = _read()

    for name, items in sections:
        if name != title:
            continue
        for i, (_, old) in enumerate(items):
            if old == body:                      # 已经记过，只更新日期
                items[i] = (today, body)
                _write(sections)
                return f"这条已经在「{title}」里了，日期更新到今天。"
        # 换了说法说同一件事：不是新增，是把旧的修正过来。
        # 阈值卡在 0.92，只有几乎逐字相同才会命中，正常改写不会误伤。
        # 这里**不核数字**，跟 tidy 故意反着：remember 是「我刚看到的最新情况」，
        # 「54 个脚本」后面记「59 个脚本」就是要覆盖；tidy 面对的是两条并存的
        # 历史条目，谁新谁旧不知道，才不敢碰。
        for i, (_, old) in enumerate(items):
            if (len(old) >= DUP_MIN_CHARS and len(body) >= DUP_MIN_CHARS
                    and containment(old, body) >= REWRITE_THRESHOLD):
                items[i] = (today, body)
                _write(sections)
                return f"「{title}」里本来就有这条，已按新说法改写并更新日期。"
        items.append((today, body))
        _write(sections)
        n = count()
        tip = ("" if n <= MAX_ITEMS else
               f"\n注意：记忆已 {n} 条（软上限 {MAX_ITEMS}），哪天觉得啰嗦了该清一清。")
        return f"已记入「{title}」：{body}{tip}"

    sections.append((title, [(today, body)]))
    _write(sections)
    return f"已记入「{title}」：{body}"


def forget(text: str = "", section: str = "", confirm: bool = False) -> str:
    """删掉一条记错的。text 是原文里的一段，必须**只命中一条**。

    为什么不支持批量：条目之间本来就长得像——「端口 8686」和「端口 8188」
    字面上九成一样，事实却相反。模型手上只有一个模糊印象，一次删一串
    等于拿记忆去赌；宁可让它多问一轮，也别删错。
    命中的条数不是 1 就把候选列出来，让它挑更长的原文。
    """
    body = " ".join((text or "").split())
    if len(body) < 4:
        return ("要说清删哪条：给一段能认出来的原文（至少 4 个字）。"
                "不记得原文就先 recall 看一眼。")
    want = (section or "").strip()

    sections = _read()
    hits = []                                    # [(节序号, 条序号, 节名, 日期, 正文)]
    for si, (name, items) in enumerate(sections):
        if want and want not in name:
            continue
        for ii, (date, txt) in enumerate(items):
            if body in txt:
                hits.append((si, ii, name, date, txt))

    if not hits:
        return f"记忆里没有包含「{body}」的条目。先用 recall 看看原文是怎么写的。"

    if len(hits) > 1:
        lines = [f"「{body}」命中 {len(hits)} 条，不敢替你猜是哪一条。"
                 "换一段更长、只属于那条的原文再删："]
        for i, (_, _, name, date, txt) in enumerate(hits[:8], 1):
            lines.append(f"  {i}. [{name}] {date or '无日期'} · {txt[:56]}")
        if len(hits) > 8:
            lines.append(f"  …还有 {len(hits) - 8} 条")
        return "\n".join(lines)

    si, ii, name, date, txt = hits[0]
    if not confirm:
        return (f"要删的是这一条（{name} · {date or '无日期'}）：\n  {txt}\n"
                "确认就再调一次，带 confirm=true。")

    bak = _backup()
    sections[si][1].pop(ii)
    kept = [(n, rows) for n, rows in sections if rows]    # 空掉的节一起撤
    _write(kept)
    left = count()
    msg = f"已删掉一条（{name} · {date or '无日期'}）：{txt[:60]}"
    msg += f"\n记忆现在 {left} 条。" + (f"删之前的原样留在 {bak}" if bak else "")
    return msg


def _backup() -> str:
    """写之前留一份。返回备份路径（没写成返回空串）。"""
    try:
        BACKUP_DIR.mkdir(parents=True, exist_ok=True)
        name = "memory-" + time.strftime("%Y%m%d-%H%M%S") + ".md"
        dst = BACKUP_DIR / name
        shutil.copy2(PATH, dst)
        # 只留最近几份，别让备份自己长成一摊
        olds = sorted(BACKUP_DIR.glob("memory-*.md"))
        for f in olds[:-KEEP_BACKUPS]:
            f.unlink(missing_ok=True)
        return str(dst)
    except OSError:
        return ""


def _age_days(date: str) -> int:
    """条目距今多少天。没日期的算很老。"""
    if len(date) != 10:
        return 99999
    try:
        t = time.mktime(time.strptime(date, "%Y-%m-%d"))
    except ValueError:
        return 99999
    return int((time.time() - t) / 86400)


def tidy(section: str = "", apply: bool = False) -> str:
    """整理记忆：合并换个说法记重的，超量按新旧淘汰，过时的只报不删。

    只动两类：**几乎一样的重复**（保留最新那条）、**超出上限的最旧几条**。
    「这条还准不准」判断不了，所以老条目只列出来，删由人定——
    记忆里一条错的旧事实，比没有这条更坏。
    """
    sections = _read()
    if not sections:
        return "记忆还是空的，没什么好整的。"

    want = (section or "").strip()
    out_head = "记忆整理（预览，文件没动）" if not apply else "记忆整理"
    lines = [out_head]

    total_before = sum(len(it) for _, it in sections)
    dup_groups: list[tuple[str, str, list[tuple[str, str]]]] = []   # (节, 保留的那条, 被合并的)
    stale: list[tuple[str, str, str]] = []                          # (节, 日期, 正文)
    drop: set[tuple[int, int]] = set()                              # {(节序号, 条序号)} 要删的
    clashes: list[tuple[str, str, str]] = []                        # (节, 旧, 新) 相似但数字打架

    for si, (name, items) in enumerate(sections):
        if want and want not in name:
            continue

        # ① 重复：按顺序，每条跟已认定的「代表」比，像就并进那一组。
        #    数字对不上（{8686} 对 {8188}）的不是重复，是「事实变了」，单列出来。
        reps: list[int] = []                    # 每组代表在当前节里的下标
        groups: list[list[int]] = []
        for ii, (_, text) in enumerate(items):
            hit = -1
            if len(text) >= DUP_MIN_CHARS:
                for gi, ri in enumerate(reps):
                    rep = items[ri][1]
                    if len(rep) < DUP_MIN_CHARS:
                        continue
                    sim = similarity(rep, text)
                    if sim < CLASH_THRESHOLD:
                        continue
                    a, b = _nums(rep), _nums(text)
                    if a <= b or b <= a:        # 一方是另一方的扩写，并
                        if sim >= DUP_THRESHOLD:
                            hit = gi
                            break
                    elif a and b:               # 说话很像但数字对不上：事实改了
                        clashes.append((name, rep, text))
            if hit >= 0:
                groups[hit].append(ii)
                # 新的比代表还新就顶替它（同日期留字数多的，信息全）
                cur = items[reps[hit]]
                if (items[ii][0], len(text)) > (cur[0], len(cur[1])):
                    reps[hit] = ii
            else:
                reps.append(ii)
                groups.append([ii])

        for gi, g in enumerate(groups):
            if len(g) < 2:
                continue
            keeper = reps[gi]
            others = [ii for ii in g if ii != keeper]
            drop.update((si, ii) for ii in others)
            dup_groups.append((name, items[keeper][1],
                               [items[ii] for ii in others]))

        # ② 过时：只报
        for date, text in items:
            if _age_days(date) > STALE_DAYS:
                stale.append((name, date, text))

    # ③ 超量：合并重复之后仍超上限，按日期淘汰最旧的
    over = 0
    if not want:
        rest = total_before - len(drop)
        if rest > MAX_ITEMS:
            over = rest - MAX_ITEMS
            lines.append(f"超出上限 {MAX_ITEMS} 条，要淘汰最旧的 {over} 条。")

    # ── 报告 ──
    if dup_groups:
        n_dup = len(drop)
        lines.append(f"\n【重复】{len(dup_groups)} 组，可合并掉 {n_dup} 条")
        for name, keeper, others in dup_groups[:8]:
            lines.append(f"  {name}")
            lines.append(f"    留：{keeper[:46]}")
            for d, t in others:
                lines.append(f"    并：{t[:46]}（{d or '无日期'}）")
        if len(dup_groups) > 8:
            lines.append(f"  …还有 {len(dup_groups) - 8} 组")
    else:
        lines.append("\n【重复】没有")

    if stale:
        lines.append(f"\n【{STALE_DAYS} 天没动过】{len(stale)} 条——只列不删，你看着还准就留着")
        for name, d, t in stale[:6]:
            lines.append(f"  {d or '无日期'}  {t[:50]}")
        if len(stale) > 6:
            lines.append(f"  …还有 {len(stale) - 6} 条")

    if clashes:
        lines.append(f"\n【像是改了的事实】{len(clashes)} 对——说话几乎一样但数字不同，"
                     "没动，你确认哪条新")
        for name, old_t, new_t in clashes[:6]:
            lines.append(f"  {name}")
            lines.append(f"    旧：{old_t[:50]}")
            lines.append(f"    新：{new_t[:50]}")
        if len(clashes) > 6:
            lines.append(f"  …还有 {len(clashes) - 6} 对")

    total_after = total_before - len(drop) - over
    lines.append(f"\n现在 {total_before} 条" +
                 (f"，整理后 {total_after} 条" if total_before != total_after else ""))

    if not drop and not over:
        lines.append("自动能动的没有。" if clashes else "没有要动的。")
        if clashes:
            lines.append("上面那几对得你拍板——确认哪条新，就把旧的删掉。")
        return "\n".join(lines)

    if not apply:
        lines.append("\n要真动，加 apply=true 再来一次。")
        return "\n".join(lines)

    # ── 落盘：按位置删（不用正文去匹配——两节里恰好有同一句话时会被连坐） ──
    kept = [(name, [(d, t) for ii, (d, t) in enumerate(items) if (si, ii) not in drop])
            for si, (name, items) in enumerate(sections)]
    kept = [(n, rows) for n, rows in kept if rows]

    if over:
        # 按日期升序，砍最旧的 over 条
        flat = [(si2, ii2, d) for si2, (_, rows) in enumerate(kept)
                for ii2, (d, _t) in enumerate(rows)]
        flat.sort(key=lambda x: x[2] or "")
        cut = {(si2, ii2) for si2, ii2, _ in flat[:over]}
        kept = [(n, [(d, t) for ii, (d, t) in enumerate(rows) if (si2, ii) not in cut])
                for si2, (n, rows) in enumerate(kept)]
        kept = [(n, rows) for n, rows in kept if rows]

    bak = _backup()
    _write(kept)
    lines.append(f"\n已写入：删了 {len(drop) + over} 条，现在 {count()} 条。")
    if bak:
        lines.append(f"改之前的原样留在 {bak}")
    return "\n".join(lines)


def recall(query: str = "", section: str = "") -> str:
    sections = _read()
    if not sections:
        return "记忆还是空的。值得记的事随时可以让我存一条。"

    q = (query or "").strip().lower()
    want = (section or "").strip()
    lines = []
    for name, items in sections:
        if want and want not in name:
            continue
        rows = [(d, t) for d, t in items if not q or q in t.lower() or q in name.lower()]
        if not rows:
            continue
        lines.append(f"## {name}")
        for date, text in rows:
            lines.append(f"- {date} · {text}" if date else f"- {text}")
        lines.append("")

    if not lines:
        return (f"记忆里没有匹配「{query or section}」的条目。"
                "要么换个词，要么这条还没记过。")
    return "\n".join(lines).rstrip()


def digest(budget: int = DIGEST_CHARS) -> str:
    """给 system prompt 用的摘要。超预算时保最近的，旧的先丢。"""
    sections = _read()
    if not sections:
        return ""

    flat: list[tuple[str, str, str]] = []
    for name, items in sections:
        for date, text in items:
            flat.append((name, date, text))
    if not flat:
        return ""

    used, keep = 0, []
    for name, date, text in reversed(flat):          # 从新往旧拿
        cost = len(text) + len(name) + 24
        if used + cost > budget and keep:
            break
        keep.append((name, date, text))
        used += cost
    keep.reverse()

    grouped: dict[str, list[tuple[str, str]]] = {}
    for name, date, text in keep:
        grouped.setdefault(name, []).append((date, text))

    blocks = ["以下是跨会话记忆——之前几轮攒下的事实，用来省掉重新交代背景。",
              "它可能过时：和当前实际观察冲突时，以当前看到的为准。",
              ""]
    for name, items in grouped.items():
        blocks.append(f"### {name}")
        for date, text in items:
            blocks.append(f"- {date} · {text}" if date else f"- {text}")
        blocks.append("")

    if len(keep) < len(flat):
        blocks.append(f"（还有 {len(flat) - len(keep)} 条较早的没带上，需要时用 recall 查）")
    return "\n".join(blocks).rstrip()
