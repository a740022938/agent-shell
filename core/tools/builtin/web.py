"""联网：搜索 + 读正文，两件事都只走本机自建的 SearXNG 和直接抓取。

为什么不用现成搜索 API：搜什么、搜了多少次、结果给谁，都在自己手里。
地址配在 config.json 的 `web.searxng_url`，没配就按默认的本机 8888 试。
"""
import json
import re
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser

from .. import registry
from ..registry import tool

DEFAULT_URL = "http://127.0.0.1:8888"
DEFAULT_COUNT = 6
MAX_COUNT = 10
SNIP = 260          # 每条摘要截断，别让一次搜索吃掉几千 token

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) agent-shell/0.1"
FETCH_MAX_BYTES = 3_000_000        # 单页最多读 3MB，超了就是下载不是读网页
FETCH_CHARS = 6000                 # 默认给模型多少字正文
FETCH_CHARS_MAX = 20000
MIN_SEG = 30                       # 短于这个字数的段，并进上一段再打分


def _endpoint() -> str:
    return (registry.SETTINGS.get("searxng_url") or DEFAULT_URL).rstrip("/")


def _max_count() -> int:
    try:
        return max(1, min(MAX_COUNT, int(registry.SETTINGS.get("max_results") or MAX_COUNT)))
    except (TypeError, ValueError):
        return MAX_COUNT


def _get(query: str, lang: str = None, time_range: str = None,
         categories: str = None) -> dict:
    params = {"q": query, "format": "json", "language": lang or "zh-CN"}
    if time_range:
        params["time_range"] = time_range
    if categories:
        params["categories"] = categories
    url = f"{_endpoint()}/search?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"User-Agent": "agent-shell/0.1"})
    from ... import httpopener, proxy
    opener = (httpopener.direct_opener() if httpopener.is_local_url(url)
              else proxy.proxy_opener())
    with opener.open(req, timeout=25) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def _clip(s: str, n: int = SNIP) -> str:
    s = " ".join((s or "").split())
    return s if len(s) <= n else s[: n - 1] + "…"


@tool(
    "web_search",
    "联网搜索。给一个问题或关键词，返回若干条网页结果（标题、网址、摘要）。"
    "能查实时信息、文档、新闻、价格等本地文件里没有的东西。"
    "摘要只是引擎给的一段话，要细节可以换更具体的关键词再搜一次。",
    {
        "type": "object",
        "properties": {
            "query": {"type": "string", "description": "搜索词，越具体越好"},
            "count": {
                "type": "integer",
                "description": f"返回几条，默认 {DEFAULT_COUNT}，最多 {MAX_COUNT}",
            },
            "time_range": {
                "type": "string",
                "enum": ["day", "week", "month", "year"],
                "description": "只要这个时间范围内的结果，查最新动态时用",
            },
            "language": {
                "type": "string",
                "description": "结果语言，默认 zh-CN；查英文资料填 en-US",
            },
        },
        "required": ["query"],
    },
    group="web",
    mode="read",
    par=True,
)
def web_search(query: str, count: int = DEFAULT_COUNT,
               time_range: str = None, language: str = None) -> str:
    query = (query or "").strip()
    if not query:
        return "搜索词是空的。"
    try:
        n = int(count or DEFAULT_COUNT)
    except (TypeError, ValueError):
        n = DEFAULT_COUNT
    n = max(1, min(_max_count(), n))

    try:
        data = _get(query, lang=language, time_range=time_range)
    except urllib.error.HTTPError as e:
        if e.code == 403:
            return ("本地搜索服务拒绝了请求（403）。多半是 settings.yml 里没给 json 格式："
                    "search.formats 要包含 json。")
        return f"搜索失败：HTTP {e.code}"
    except urllib.error.URLError as e:
        return (f"连不上本地搜索服务 {_endpoint()}（{e.reason}）。"
                "它没起来，或者 web.searxng_url 配错了。")
    except (json.JSONDecodeError, ValueError):
        return ("本地搜索返回的不是 JSON。检查 settings.yml 的 search.formats 是否包含 json，"
                "以及 server.method 是否允许这次请求方式。")
    except Exception as e:                                    # noqa: BLE001
        return f"搜索出错：{type(e).__name__}: {e}"

    results = (data.get("results") or [])[:n]
    answers = data.get("answers") or []

    if not results and not answers:
        hint = "加时间限制可能是原因，去掉 time_range 再试一次。"
        return f"「{query}」没搜到结果。{hint}"

    lines = [f"搜索「{query}」：{len(results)} 条结果"
             + (f"（{time_range} 内）" if time_range else "")]
    if answers:
        for a in answers[:2]:
            if isinstance(a, str) and a.strip():
                lines.append(f"直接答案：{_clip(a, 400)}")

    for i, r in enumerate(results, 1):
        title = _clip(r.get("title") or "(无标题)", 120)
        url = r.get("url") or ""
        eng = r.get("engine") or ""
        body = _clip(r.get("content") or "")
        line = f"{i}. {title}\n   {url}"
        if body:
            line += f"\n   {body}"
        if eng and registry.SETTINGS.get("show_engine", True):
            line += f"\n   （来源：{eng}）"
        lines.append(line)

    return "\n".join(lines)


# ---------------------------------------------------------------- 读正文

class _Text(HTMLParser):
    """把 HTML 压成文字：丢掉脚本样式，块级元素换行，其余拼起来。"""

    SKIP = {"script", "style", "noscript", "template", "svg", "iframe",
            "head", "canvas", "form", "nav", "aside"}
    BLOCK = {"p", "div", "br", "li", "tr", "td", "th", "h1", "h2", "h3", "h4",
             "h5", "h6", "section", "article", "header", "footer", "table",
             "ul", "ol", "pre", "blockquote", "figure", "figcaption", "main",
             "hr", "dd", "dt"}
    PRE = "\x02"        # pre 区块边界：里面的换行和空格要原样留着

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.title = ""
        self._skip = 0
        self._in_title = False
        self._in_pre = 0

    def handle_starttag(self, tag, attrs):
        if tag == "title":
            self._in_title = True
        if tag in self.SKIP:
            self._skip += 1
            return
        if self._skip:
            return
        if tag == "pre":
            self._in_pre += 1
            self.parts.append(self.PRE)
        if tag in self.BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag == "title":
            self._in_title = False
        if tag in self.SKIP:
            self._skip = max(0, self._skip - 1)
            return
        if self._skip:
            return
        if tag == "pre" and self._in_pre:
            self._in_pre -= 1
            self.parts.append(self.PRE)
        if tag in self.BLOCK:
            self.parts.append("\n")

    def handle_data(self, data):
        if self._in_title:
            self.title += data
            return
        if self._skip:
            return
        if self._in_pre:
            self.parts.append(data.replace("\r", ""))
        else:
            self.parts.append(data.replace("\r", " ").replace("\n", " "))

    def text(self) -> str:
        raw = "".join(self.parts)
        out = []
        for i, seg in enumerate(raw.split(self.PRE)):
            if i % 2 == 1:                                  # pre 段：原样
                if seg.strip():
                    out.append(seg.strip("\n"))
                continue
            for line in seg.splitlines():
                s = " ".join(line.split())
                if s:
                    out.append(s)
        return "\n".join(out)


def _decode(raw: bytes, ctype_charset: str = None) -> str:
    cands = []
    if ctype_charset:
        cands.append(ctype_charset)
    m = re.search(rb'charset=["\']?([\w.:-]+)', raw[:4096], re.I)
    if m:
        cands.append(m.group(1).decode("ascii", "ignore"))
    cands += ["utf-8", "gb18030", "latin-1"]
    for enc in cands:
        try:
            return raw.decode(enc, errors="strict")
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", errors="replace")


def _fetch(url: str) -> tuple:
    """返回 (标题, 正文, 说明, 内容类型)。说明里放「截断」「非网页」这类实情。"""
    if not re.match(r"^https?://", url, re.I):
        raise ValueError("只支持 http/https 链接")
    req = urllib.request.Request(url, headers={
        "User-Agent": UA,
        "Accept": "text/html,application/xhtml+xml,text/plain;q=0.8,*/*;q=0.5",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.7",
    })
    from ... import proxy
    with proxy.proxy_opener().open(req, timeout=20) as r:
        ctype = (r.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        charset = r.headers.get_content_charset()
        raw = r.read(FETCH_MAX_BYTES + 1)
        final = r.geturl()

    note = []
    if len(raw) > FETCH_MAX_BYTES:
        raw = raw[:FETCH_MAX_BYTES]
        note.append(f"页面超过 {FETCH_MAX_BYTES // 1_000_000}MB，只读了前一段")

    if ctype in ("text/plain", "application/json"):
        return "", _decode(raw, charset), "；".join(note + [f"按纯文本读（{ctype}）"]), ctype
    if ctype and not ctype.startswith("text/") and "html" not in ctype and "xml" not in ctype:
        raise ValueError(f"这个链接不是网页（Content-Type: {ctype}），可能是文件或图片")

    p = _Text()
    p.feed(_decode(raw, charset))
    body = p.text()
    title = " ".join((p.title or "").split())
    if final and final != url:
        note.append(f"被重定向到 {final}")
    return title, body, "；".join(note), ctype


def _terms(q: str) -> list:
    """把问题拆成要找的词：英文/数字按整词，中文按二字切。

    不引分词库：中文二字组对「价格」「续航」「保修」这类关键词足够，
    多切一点只会多几个 0 分项，不会把路走歪。
    """
    q = (q or "").lower()
    words = re.findall(r"[a-z0-9_]+", q)
    zh = "".join(re.findall(r"[\u4e00-\u9fff]", q))
    grams = [zh[i:i + 2] for i in range(len(zh) - 1)]
    seen, out = set(), []
    for t in words + grams:
        if t and t not in seen:
            seen.add(t)
            out.append(t)
    return out


def _segments(body: str) -> list:
    """切段：优先按空行，没有空行就按行。

    只有**过短的段**才贴到上一段（网页正文常被 <p> 切得稀碎，一段三五个字，
    单独拎出来读不懂也打不准分）。正常长度的段必须各自独立——合并得越狠，
    一段里混进的不相干内容越多，摘出来就越像根本没筛过。
    """
    raw = re.split(r"\n\s*\n", body) if "\n\n" in body else body.splitlines()
    segs, buf = [], ""
    for s in (x.strip() for x in raw):
        if not s:
            continue
        if len(s) < MIN_SEG:
            buf = (buf + "\n" + s) if buf else s
            continue
        if buf:
            segs.append(buf)
            buf = ""
        segs.append(s)
    if buf:
        segs.append(buf)
    return segs


def _pick(body: str, query: str, limit: int) -> tuple:
    """按问题挑相关段落，返回 (拼好的文本, 段数)。

    打分故意做得土：命中次数 ÷ 段长平方根。除以长度是必须的——
    不除的话最长的那个段落几乎总赢，因为它字多、撞词的机会也多，
    最后摘出来还是一大坨不相干的东西，等于没筛。
    """
    terms = _terms(query)
    segs = _segments(body)
    if not terms or not segs:
        return "", 0
    scored = []
    for i, s in enumerate(segs):
        low = s.lower()
        hit = sum(low.count(t) for t in terms)
        if not hit:
            continue
        score = hit / (len(s) ** 0.5)
        if i < len(segs) * 0.3:
            score *= 1.15                 # 靠前的段落通常更切题
        scored.append((score, i))
    if not scored:
        return "", 0
    scored.sort(reverse=True)

    keep, used = set(), 0
    for _, i in scored:
        # 装不下就停：宁可少给一段，也别为了「填满预算」硬塞一个八倍长的段，
        # 那一段里九成是不相干的话，等于把刚筛掉的东西又请回来
        if keep and used + len(segs[i]) > limit:
            break
        keep.add(i)
        used += len(segs[i])
    parts = [f"〔第 {i + 1} 段〕\n{segs[i]}" for i in sorted(keep)]
    return "\n\n".join(parts)[:limit], len(keep)


@tool(
    "fetch_page",
    "打开一个网页，把正文读成纯文本。搜索只给摘要，需要细节、原文、数据、"
    "代码或完整段落时用它。一个链接一次，读完再决定要不要读下一页。"
    "长页面别整篇读：把你要找的东西写进 query，它只把相关那几段摘给你。",
    {
        "type": "object",
        "properties": {
            "url": {"type": "string", "description": "http/https 链接，一般来自 web_search 的结果"},
            "query": {
                "type": "string",
                "description": "要找什么（几个关键词就行，如「价格和保修」）。"
                               "给了就按相关度摘段、不再从头截；长页面优先用它",
            },
            "max_chars": {
                "type": "integer",
                "description": f"最多返回多少字，默认 {FETCH_CHARS}，上限 {FETCH_CHARS_MAX}",
            },
            "offset": {
                "type": "integer",
                "description": "从第几个字开始读，用来接着看下一段（默认 0；用了 query 就不看它）",
            },
        },
        "required": ["url"],
    },
    group="web",
    mode="read",
    par=True,
)
def fetch_page(url: str, max_chars: int = FETCH_CHARS, offset: int = 0,
               query: str = "") -> str:
    url = (url or "").strip()
    if not url:
        return "链接是空的。"
    try:
        limit = max(500, min(FETCH_CHARS_MAX, int(max_chars or FETCH_CHARS)))
    except (TypeError, ValueError):
        limit = FETCH_CHARS
    try:
        start = max(0, int(offset or 0))
    except (TypeError, ValueError):
        start = 0

    try:
        title, body, note, ctype = _fetch(url)
    except ValueError as e:
        return str(e)
    except urllib.error.HTTPError as e:
        hint = {403: "站点拒绝抓取（可能需要登录或有反爬）",
                404: "页面不存在",
                429: "被限流了，过会儿再试"}.get(e.code, "")
        return f"打不开 {url}：HTTP {e.code}{('，' + hint) if hint else ''}"
    except urllib.error.URLError as e:
        return f"连不上 {url}：{e.reason}"
    except Exception as e:                                    # noqa: BLE001
        return f"抓取失败：{type(e).__name__}: {e}"

    total = len(body)
    # 纯文本/JSON 短就是短，不存在「被脚本挡住」这回事
    if total < 80 and ctype not in ("text/plain", "application/json"):
        return (f"《{title or '(无标题)'}》抓到的正文只有 {total} 字。"
                "这类页面通常是 JS 渲染出来的（前端框架画的），或者要登录才给内容。"
                "换个来源，或者用搜索摘要先顶上。")

    head = f"《{title}》\n{url}"
    if note:
        head += f"\n（{note}）"

    # 按问题摘段：给了 query 就不从头截，只挑相关的那几段。
    # 一页两万字整篇塞进去，一问一答就把上下文吃掉一大截，而且大半是导航和广告。
    q = (query or "").strip()
    if q:
        picked, n = _pick(body, q, limit)
        if n:
            return (f"{head}\n（全文 {total} 字；按「{q}」挑了 {n} 段，{len(picked)} 字）"
                    f"\n\n{picked}")
        miss = (f"\n（全文 {total} 字；没找到和「{q}」相关的段落，给的是开头——"
                f"换个说法再摘，或者用 offset 往后翻）")
    else:
        miss = ""

    chunk = body[start:start + limit]
    more = total - (start + len(chunk))
    head += f"\n（正文共 {total} 字，这次给 {start + 1}–{start + len(chunk)} 字）" + miss

    # 很多站点的菜单不在 <nav> 里，而是几个 div。特征：开头一堆特别短的行
    first = body[start:start + 600].splitlines()[:15]
    if start == 0 and len(first) >= 6 and sum(1 for s in first if len(s) < 12) >= 6:
        head += "\n（开头几行可能是网站菜单/导航，不是正文，往后看）"

    tail = f"\n\n—— 后面还有 {more} 字，要接着读就把 offset 设成 {start + len(chunk)}" if more > 0 else ""
    return f"{head}\n\n{chunk}{tail}"

