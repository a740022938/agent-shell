"""FreeDL 的转接器 —— 一个 MCP 插头，把本地下载器摆给 Agent 用。

为什么不改 FreeDL：
    它本身就是一个标准的本地 HTTP 服务（`app/api.py`，18 个端点，默认 8765）。
    「接进来」只需要照它的 API 发请求，FreeDL 一个字节都不用改。
    这一点和多媒体工具箱不同——那个是命令行脚本，得拼 argv、抓日志；
    这个天生就是接口，转接器只做翻译。

为什么不用 agent-shell 的 venv 另起服务：
    本文件是纯标准库的薄转发层，干活的是 FreeDL 自己的进程，
    依赖（yt-dlp / ffmpeg）都在它那边，各管各的。

为什么能直连（不用带 Origin）：
    FreeDL 的 `_request_ok = 本机 Host + (Origin 为空或同源)`。
    urllib 默认不发 Origin，正好落在「为空」这一支，直接放行。

为什么砍掉 quit 和 update：
    `/api/quit` 会关掉服务（连自己在做的事一起断），`/api/update` 会升级
    yt-dlp（升级期间正在跑的任务全废）。这两个是给人用的，不给模型。

产物卡：任务完成时把文件路径按 `__ART__ <路径>` 报一行（同 core/artifacts.py 的
MARK）。下了视频/音频/图片，对话里就直接出缩略图或播放条，不用再找文件。

协议：stdio，每行一个 JSON-RPC 2.0。stdout 只放协议消息，日志走 stderr。

启动（agent-shell 的 config.json → mcp.servers.freedl）：
    <项目venv>/Scripts/python.exe mcp/freedl_server.py
"""
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

FREEDL = os.environ.get("FREEDL_HOME") or os.path.expanduser("~/FreeDL")


def _port_of(home):
    """端口跟在 FreeDL 自己身上，别在这边再存一份。

    以前这里写死 8765，FreeDL 一改端口两边就静默错位——探活打到别的服务头上，
    看着像「下载器没起」，其实是打错了门（2026-12-26 就是卡在这）。
    顺序：FREEDL_PORT 环境变量 > FreeDL 的 app/config.json 里的 port > 8765。
    """
    env = (os.environ.get("FREEDL_PORT") or "").strip()
    if env.isdigit():
        return int(env)
    try:
        with open(os.path.join(home, "app", "config.json"),
                  encoding="utf-8-sig") as f:
            p = json.load(f).get("port")
        if isinstance(p, int) and 0 < p < 65536:
            return p
        if isinstance(p, str) and p.strip().isdigit():
            return int(p.strip())
    except Exception:                        # noqa: BLE001 读不到就走兜底
        pass
    return 8765


PORT = _port_of(FREEDL)
BASE = "http://127.0.0.1:%d" % PORT
LOG = os.path.join(tempfile.gettempdir(), "freedl-插头.log")

ST = {"queued": "排队", "running": "跑着", "paused": "暂停",
      "done": "完成", "error": "失败", "canceled": "取消"}
FINAL = ("done", "error", "canceled")


def log(*a):
    print(*a, file=sys.stderr, flush=True)


# ---------------------------------------------------------------- 传输

def _req(path, query=None, body=None, timeout=30):
    """打 FreeDL 一个端点，返回它给的 dict。4xx 也是 JSON，要读出来才算说清楚。"""
    url = BASE + path
    if query:
        url += "?" + urllib.parse.urlencode({k: v for k, v in query.items()
                                             if v is not None})
    data, headers = None, {}
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers,
                                 method="POST" if body is not None else "GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "replace")
        try:
            return json.loads(raw or "{}")
        except ValueError:
            raise RuntimeError(f"HTTP {e.code}：{raw[:200] or e.reason}")
    except urllib.error.URLError as e:
        raise RuntimeError(f"连不上 FreeDL（{BASE}）：{e.reason}")
    try:
        return json.loads(raw or "{}")
    except ValueError:
        raise RuntimeError(f"回的不是 JSON：{raw[:200]}")


def ping(timeout=1.5):
    try:
        return _req("/api/ping", timeout=timeout)
    except Exception:                        # noqa: BLE001 探活失败不算错
        return None


def ensure(timeout=40.0):
    """探活；没起就拉起来。返回 (ok, 一句说明)。

    为什么懒拉起而不是让插头一装就常驻：FreeDL 是个网页服务，
    没人用它就不该占着 8765。第一次真要用的时候再起，和 MCP 进程懒启动一个道理。
    """
    if ping():
        return True, ""
    exe = os.path.join(FREEDL, "tools", "python", "python.exe")
    app_dir = os.path.join(FREEDL, "app")
    if not os.path.isfile(exe):
        return False, (f"找不到 FreeDL 的便携 Python：{exe}\n"
                       f"如果 FreeDL 装在别处，设环境变量 FREEDL_HOME 指过去")
    if not os.path.isfile(os.path.join(app_dir, "server.py")):
        return False, f"找不到 {app_dir}\\server.py"
    kw = {}
    if os.name == "nt":
        kw["creationflags"] = 0x08000000      # CREATE_NO_WINDOW，别弹黑框
    try:
        fh = open(LOG, "ab")
        subprocess.Popen([exe, "server.py"], cwd=app_dir,
                         stdout=fh, stderr=fh, stdin=subprocess.DEVNULL, **kw)
    except Exception as e:                   # noqa: BLE001
        return False, f"拉不起来：{type(e).__name__}: {e}"
    t0 = time.time()
    while time.time() - t0 < timeout:
        time.sleep(0.35)
        if ping():
            log(f"FreeDL 已拉起（{time.time() - t0:.1f}s）")
            return True, f"服务本来是停的，已顺手拉起（{time.time() - t0:.1f} 秒）"
    return False, (f"拉起后 {timeout:.0f} 秒没探通。端口 {PORT} 可能被别的程序占了，"
                   f"或者它自己报错——看日志：{LOG}")


def _guard():
    """每个真正干活的工具先过这一关：服务不在就拉，拉不起来说清楚。"""
    ok, why = ensure()
    if not ok:
        raise RuntimeError(why)
    return why


# ---------------------------------------------------------------- 小工具

def _size(v) -> str:
    """FreeDL 的字段一半是数字、一半自己格式化好了（`speed` 拿出来就是 "1.2 MB/s"）。
    两种都吃：数字转人话，字符串原样返回，空了就返空——绝不把 "1.2 MB/s"
    当数字再算一遍算出个空串。"""
    if v is None or v == "" or v == 0:
        return ""
    if not isinstance(v, (int, float)):
        return str(v).strip()
    n = float(v)
    if n <= 0:
        return ""
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return (f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}")
        n /= 1024
    return ""


def _mmss(sec) -> str:
    try:
        s = max(0, int(float(sec or 0)))
    except (TypeError, ValueError):
        return ""
    if s >= 3600:
        return f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}"
    return f"{s // 60}:{s % 60:02d}"


def _one_line(j) -> str:
    """一个任务压成一行。模型看这个就知道该不该催、该不该停。"""
    st = ST.get(j.get("status") or "", j.get("status") or "?")
    bits = [f"[{st}]", j.get("id") or ""]
    pct = j.get("percent")
    if j.get("status") in ("running", "paused") and pct is not None:
        bits.append(f"{pct}%")
    sp = _size(j.get("speed"))
    if sp:
        bits.append(sp if "/s" in sp else sp + "/s")
    if j.get("eta") and j.get("status") == "running":
        # eta 可能是秒数，也可能已经是 "00:30" / "2m30s" 这种 —— 秒数才转，
        # 别拿 _size 加工（它会把 30 秒说成 "30 B"）
        eta = j.get("eta")
        if isinstance(eta, (int, float)) or str(eta).strip().isdigit():
            bits.append(f"剩 {_mmss(eta)}")
        else:
            bits.append(f"剩 {str(eta).strip()}")
    sz = _size(j.get("size"))
    if sz:
        bits.append(f"共 {sz}")
    name = (j.get("title") or j.get("file") or j.get("url") or "").strip()
    if name:
        bits.append(name if len(name) <= 60 else name[:57] + "…")
    if j.get("error"):
        bits.append(f"（{str(j['error'])[:120]}）")
    return "  ".join(b for b in bits if b)


def _arts(jobs) -> list:
    """完成的任务里，文件真在盘上的，报成产物卡。"""
    out = []
    for j in jobs:
        if j.get("status") != "done":
            continue
        f = (j.get("file") or "").strip()
        if f and os.path.isfile(f) and f not in out:
            out.append(f)
    return out


# ---------------------------------------------------------------- 工具

def t_search_models(a):
    hub = (a.get("hub") or "huggingface").strip()
    gguf = bool(a.get("gguf_only", True))
    why = _guard()
    r = _req("/api/models/search", query={
        "hub": hub, "q": a.get("query") or "",
        "gguf": "1" if gguf else "0",
        "page": int(a.get("page") or 1),
        "page_size": int(a.get("limit") or 20)}, timeout=45)
    if r.get("error"):
        return f"搜索没成：{r['error']}", True
    items = r.get("items") or []
    if not items:
        return f"在 {hub} 上没搜到「{a.get('query')}」。换个关键词，或者把只看 GGUF 关掉再试。", False
    lines = [f"{hub} 上搜到 {len(items)} 条（只看 GGUF：{'是' if gguf else '否'}）："]
    for m in items[:30]:
        bits = [m.get("repo") or ""]
        if m.get("downloads"):
            bits.append(f"下载 {m['downloads']}")
        if m.get("likes"):
            bits.append(f"赞 {m['likes']}")
        if m.get("updated"):
            bits.append(f"更新 {str(m['updated'])[:10]}")
        lines.append("  " + "  ·  ".join(str(b) for b in bits if b))
    lines.append("要看某个仓库里有哪些文件（多大的量化、分几片），用 list_model_files。")
    return "\n".join(lines), False


def t_list_model_files(a):
    repo = (a.get("repo") or "").strip()
    if not repo:
        raise ValueError("要给仓库名，形如 unsloth/Qwen4-35B-A3B-GGUF")
    why = _guard()
    r = _req("/api/models/files", query={
        "hub": (a.get("hub") or "huggingface"),
        "repo": repo,
        "revision": a.get("revision") or "",
        "fmt": "all" if a.get("all_files") else "gguf"}, timeout=60)
    if r.get("error"):
        return f"读仓库没成：{r['error']}", True
    files = r.get("files") or []
    if not files:
        return (f"「{repo}」里没找到 GGUF 文件。"
                f"如果这是个普通仓库（只有 safetensors），把 all_files 打开再看。"), False
    lines = [f"{repo}（{r.get('hub') or ''}）共 {r.get('count') or len(files)} 个文件："]
    for f in files[:60]:
        bits = [_size(f.get("size")) or "大小未知", f.get("path") or f.get("name") or ""]
        if f.get("quant"):
            bits.insert(0, str(f["quant"]))
        if f.get("shards") and int(f["shards"]) > 1:
            bits.append(f"分 {f['shards']} 片")
        if f.get("have"):
            bits.append("本地已有")
        lines.append("  " + "  ".join(b for b in bits if b))
    if len(files) > 60:
        lines.append(f"  ……还有 {len(files) - 60} 个没列")
    lines.append("直接下：把这些文件的直链（或仓库里单个文件的页面链接）交给 add_download。")
    return "\n".join(lines), False


def t_analyze_link(a):
    url = (a.get("url") or "").strip()
    if not url:
        raise ValueError("要给一个链接")
    why = _guard()
    r = _req("/api/analyze", body={"url": url,
                                   "playlist": bool(a.get("playlist"))}, timeout=90)
    if r.get("error"):
        return f"解析没成：{r['error']}", True
    out = [f"标题：{r.get('title') or '（没有标题）'}"]
    src = " · ".join(x for x in (r.get("uploader"), r.get("extractor")) if x)
    if src:
        out.append(f"来源：{src}")
    if r.get("duration"):
        out.append(f"时长：{_mmss(r.get('duration'))}")
    if r.get("is_playlist"):
        out.append(f"这是个播放列表，共 {r.get('count') or '?'} 个。"
                   f"要整串下就 add_download 时把 playlist 打开。")

    files = r.get("hf_files") or []
    if files:
        out.append(f"模型仓库，{r.get('hf_count') or len(files)} 个文件，前 40 个：")
        for f in files[:40]:
            out.append(f"  {_size(f.get('size')) or '大小未知'}  {f.get('path')}")
        if r.get("hf_error"):
            out.append(f"（列仓库时出错：{r['hf_error']}）")
    elif r.get("hf_path"):
        out.append(f"单个文件：{_size(r.get('filesize')) or '大小未知'}  {r['hf_path']}")
        if r.get("hf_sha256"):
            out.append(f"sha256：{r['hf_sha256']}")
    else:
        hs = r.get("heights") or []
        if hs:
            out.append("可选清晰度：" + "、".join(f"{h}p" for h in hs))
        fmts = r.get("formats") or []
        if fmt_rows := [f for f in fmts if f.get("format_id")]:
            out.append(f"{len(fmt_rows)} 种格式，前 12 个：")
            for f in fmt_rows[:12]:
                bits = [str(f.get("format_id")), str(f.get("ext") or "")]
                if f.get("resolution") or f.get("height"):
                    bits.append(str(f.get("resolution") or f"{f['height']}p"))
                sz = _size(f.get("filesize") or f.get("filesize_approx"))
                if sz:
                    bits.append(sz)
                out.append("  " + "  ".join(b for b in bits if b))
        if not hs and not fmt_rows:
            sz = _size(r.get("filesize"))
            out.append(f"没给格式清单，按直链文件处理" + (f"，大小 {sz}" if sz else ""))
    out.append("确认没问题就 add_download，把这个链接丢进去。")
    return "\n".join(out), False


def _wait(ids, seconds):
    """等这些任务跑完，最多等 seconds 秒。边等边攒最后一个现场。"""
    t0 = time.time()
    gone = 0.0
    last = []
    while True:
        try:
            r = _req("/api/jobs", timeout=15)
            last = [j for j in (r.get("jobs") or []) if j.get("id") in ids]
        except Exception as e:               # noqa: BLE001 轮询断了不算任务失败
            log(f"轮询失败：{e}")
        if last and all(j.get("status") in FINAL for j in last):
            return last, time.time() - t0
        if not last:
            # 任务可能刚被清掉（clear），再等两轮还不出现就当没了
            gone += 0.8
            if gone > 4:
                return last, time.time() - t0
        if time.time() - t0 >= seconds:
            return last, time.time() - t0
        time.sleep(0.8)


def t_add_download(a):
    raw = a.get("urls") or ""
    if isinstance(raw, list):
        urls = [str(u).strip() for u in raw if str(u).strip()]
    else:
        urls = [u.strip() for u in re.split(r"[\r\n]+", str(raw)) if u.strip()]
    if not urls:
        raise ValueError("没给链接")

    opts = {}
    if a.get("playlist"):
        opts["playlist"] = True
    if a.get("audio_only"):
        opts["audio_only"] = True
    if a.get("format_id"):
        opts["format_id"] = str(a["format_id"])
    if a.get("pan_file_id"):
        opts["pan_file_id"] = a["pan_file_id"]
    if a.get("skip_done") is not None:
        opts["skip_done"] = bool(a["skip_done"])

    why = _guard()
    r = _req("/api/download", body={"urls": urls, "opts": opts}, timeout=60)
    ids = r.get("ids") or []
    skipped = r.get("skipped") or []
    invalid = r.get("invalid") or []

    head = []
    if why:
        head.append(why)
    head.append(f"交出去 {len(ids)} 个任务" +
                (f"，跳过 {len(skipped)} 个（以前下过）" if skipped else "") +
                (f"，{len(invalid)} 个链接不认识" if invalid else ""))
    for s in skipped[:6]:
        head.append(f"  跳过：{s.get('file') or s.get('title') or s.get('url')}")
    for u in invalid[:6]:
        head.append(f"  不认识：{u}")

    if not ids:
        return "\n".join(head) + "\n（没有任何新任务。要重下以前下过的，把 skip_done 关掉）", False

    wait = a.get("wait") or 0
    try:
        wait = max(0.0, float(wait))
    except (TypeError, ValueError):
        wait = 0.0

    if wait <= 0:
        head.append("任务在后台跑，不用守着。要看进度用 list_jobs（不带 id 列全部）。")
        return "\n".join(head), False

    jobs, spent = _wait(ids, wait)
    if not jobs:
        return "\n".join(head) + f"\n等了 {spent:.0f} 秒，任务列表里没见到它们（可能被清了）。", False

    done = [j for j in jobs if j.get("status") == "done"]
    hung = [j for j in jobs if j.get("status") not in FINAL]
    tail = [f"等了 {spent:.0f} 秒：{len(done)} 个完成"
            + (f"，{len(hung)} 个还在跑" if hung else "")
            + (f"，{len([j for j in jobs if j.get('status') == 'error'])} 个失败"
               if any(j.get("status") == "error" for j in jobs) else "")]
    lines = head + tail + ["  " + _one_line(j) for j in jobs]
    arts = _arts(jobs)
    for f in arts:
        lines.append(f"__ART__ {f}")
    if hung:
        lines.append("没等完的继续在后台跑，过一会儿 list_jobs 再看。")
    return "\n".join(lines), False


def t_list_jobs(a):
    _guard()
    jid = (a.get("id") or "").strip()
    r = _req("/api/jobs", timeout=20)
    jobs = r.get("jobs") or []
    if jid:
        jobs = [j for j in jobs if j.get("id") == jid]
        if not jobs:
            return f"没有 id 为 {jid} 的任务（可能已经完成被清掉，或者 id 记错了）。", True
        out = [_one_line(j) for j in jobs]
        arts = _arts(jobs)
        for f in arts:
            out.append(f"__ART__ {f}")
        return "\n".join(out), False
    if not jobs:
        return "队列是空的。", False
    order = {"running": 0, "queued": 1, "paused": 2, "error": 3, "done": 4,
             "canceled": 5}
    jobs = sorted(jobs, key=lambda j: order.get(j.get("status"), 9))
    cnt = {}
    for j in jobs:
        k = ST.get(j.get("status") or "", "其它")
        cnt[k] = cnt.get(k, 0) + 1
    out = ["%d 个任务（%s）：" % (len(jobs),
                                " / ".join(f"{k} {v}" for k, v in cnt.items()))]
    out += ["  " + _one_line(j) for j in jobs[:40]]
    if len(jobs) > 40:
        out.append(f"  ……还有 {len(jobs) - 40} 个")
    arts = _arts(jobs)
    for f in arts:
        out.append(f"__ART__ {f}")
    return "\n".join(out), False


def t_job_action(a):
    jid = (a.get("id") or "").strip()
    act = (a.get("action") or "").strip().lower()
    if not jid:
        raise ValueError("要给任务 id（list_jobs 里那串）")
    if act not in ("pause", "resume", "cancel"):
        raise ValueError("action 只能是 pause（暂停）/ resume（继续）/ cancel（取消）")
    _guard()
    r = _req("/api/" + act, body={"id": jid}, timeout=30)
    if r.get("error"):
        return f"没成：{r['error']}", True
    word = {"pause": "暂停", "resume": "继续", "cancel": "取消"}[act]
    return f"已经{word} {jid}。", False


def t_history(a):
    _guard()
    r = _req("/api/history", query={"q": a.get("query") or ""}, timeout=25)
    rows = r.get("history") or []
    if not rows:
        q = a.get("query")
        return (f"没有匹配「{q}」的下载记录。" if q else "下载历史是空的。"), False
    out = [f"最近 {len(rows)} 条下载记录："]
    for h in rows[:30]:
        bits = [_size(h.get("size")) or "", (h.get("title") or h.get("file") or "")[:70]]
        if h.get("at") or h.get("time"):
            bits.insert(0, str(h.get("at") or h.get("time"))[:16])
        out.append("  " + "  ".join(b for b in bits if b))
    out.append("要重新下一份，把链接给 add_download 并把 skip_done 关掉。")
    return "\n".join(out), False


def t_open_folder(a):
    _guard()
    r = _req("/api/open", body={"path": a.get("path") or ""}, timeout=20)
    if not r.get("ok"):
        return f"打不开：{r.get('error') or '未知原因'}（只能打开下载目录里面的）", True
    return f"已经打开：{r.get('path')}", False


# ---------------------------------------------------------------- 表

def _schema(props, required=()):
    return {"type": "object", "properties": props, "required": list(required)}


S_HUB = {"type": "string", "enum": ["huggingface", "modelscope"],
         "description": "哪个仓库站，默认 huggingface（国内会自动走镜像）"}

TOOLS = [
    {
        "name": "search_models",
        "description": "在 HuggingFace / ModelScope 上搜模型仓库。默认只看 GGUF 仓库"
                       "（能直接跑的量化）。几秒出结果；被上游限流时会叫你等半分钟。",
        "parameters": _schema({
            "query": {"type": "string", "description": "关键词，比如 Qwen4 35B"},
            "hub": S_HUB,
            "gguf_only": {"type": "boolean", "description": "只看 GGUF 仓库，默认 true"},
            "limit": {"type": "integer", "description": "取多少条，5~50，默认 20"},
            "page": {"type": "integer", "description": "第几页，默认 1"},
        }, ["query"]),
        "func": t_search_models,
    },
    {
        "name": "list_model_files",
        "description": "列一个模型仓库里的文件：有哪些量化档、各多大、分几片、本地是不是已经有了。"
                       "下之前先看一遍，别下错量化。",
        "parameters": _schema({
            "repo": {"type": "string", "description": "仓库名，形如 unsloth/Qwen4-35B-A3B-GGUF"},
            "hub": S_HUB,
            "revision": {"type": "string", "description": "分支或版本，不填走默认分支"},
            "all_files": {"type": "boolean", "description": "连非 GGUF 的一起列（safetensors 等），默认 false"},
        }, ["repo"]),
        "func": t_list_model_files,
    },
    {
        "name": "analyze_link",
        "description": "先解析一个链接：标题、时长、有哪些清晰度/格式、多大、是不是播放列表。"
                       "视频类是十几秒到一分钟（要联网探测），下之前先看一眼能省很多返工。",
        "parameters": _schema({
            "url": {"type": "string", "description": "视频页 / 模型仓库 / 网盘分享的链接"},
            "playlist": {"type": "boolean", "description": "按播放列表解析，默认 false"},
        }, ["url"]),
        "func": t_analyze_link,
    },
    {
        "name": "add_download",
        "description": "把链接交给本地下载器（yt-dlp + ffmpeg，支持断点续传、多线程），"
                       "任务立刻开始，关掉界面也照跑。wait 给大了会一直等到跑完再回："
                       "小文件给 120，大文件建议给 0 只交任务、之后用 list_jobs 看。",
        "parameters": _schema({
            "urls": {"type": "string",
                     "description": "一个或多个链接，多个用换行分隔（也可以给数组）"},
            "wait": {"type": "number",
                     "description": "最多等多少秒再返回，默认 0（只交任务不等待）"},
            "format_id": {"type": "string", "description": "指定格式/清晰度（analyze_link 里那个 format_id）"},
            "audio_only": {"type": "boolean", "description": "只要音轨（转 mp3 一类），默认 false"},
            "playlist": {"type": "boolean", "description": "整个播放列表都下，默认 false"},
            "skip_done": {"type": "boolean", "description": "下过的跳过，默认 true；要重下就设 false"},
            "pan_file_id": {"type": "string", "description": "网盘分享里具体哪个文件的 id（analyze_link 会给）"},
        }, ["urls"]),
        "func": t_add_download,
    },
    {
        "name": "list_jobs",
        "description": "看下载队列：进度、速度、剩余时间、失败原因。给 id 就只看那一个。"
                       "不带 wait 提交的任务，靠这个看结果。",
        "parameters": _schema({
            "id": {"type": "string", "description": "只看某个任务，不填列全部"},
        }),
        "func": t_list_jobs,
    },
    {
        "name": "job_action",
        "description": "控制一个下载任务：暂停 / 继续 / 取消。取消会删残件。",
        "parameters": _schema({
            "id": {"type": "string", "description": "任务 id（list_jobs 里那串）"},
            "action": {"type": "string", "enum": ["pause", "resume", "cancel"],
                       "description": "pause 暂停 / resume 继续 / cancel 取消"},
        }, ["id", "action"]),
        "func": t_job_action,
    },
    {
        "name": "history",
        "description": "查下载历史：下过什么、落在哪。可以用来查重，或者找回以前下过的文件路径。",
        "parameters": _schema({
            "query": {"type": "string", "description": "按关键词过滤，不填列最近 30 条"},
        }),
        "func": t_history,
    },
    {
        "name": "open_folder",
        "description": "在资源管理器里打开下载目录（或它里面的子目录），让人自己去看文件。",
        "parameters": _schema({
            "path": {"type": "string", "description": "要打开的目录，不填就打开下载根目录"},
        }),
        "func": t_open_folder,
    },
]

BY_NAME = {t["name"]: t for t in TOOLS}


# ---------------------------------------------------------------- 协议

def reply(mid, result=None, error=None):
    msg = {"jsonrpc": "2.0", "id": mid}
    if error is not None:
        msg["error"] = error
    else:
        msg["result"] = result
    sys.stdout.write(json.dumps(msg, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def _tool_view(t):
    return {"name": t["name"], "description": t["description"],
            "inputSchema": t["parameters"]}


def main():
    for s in (sys.stdin, sys.stdout):
        try:
            s.reconfigure(encoding="utf-8")
        except Exception:                    # noqa: BLE001
            pass

    log(f"freedl 插头起来了，下载器：{FREEDL}，端口 {PORT}，{len(TOOLS)} 个工具")

    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue
        mid = msg.get("id")
        method = msg.get("method")
        if method is None:
            continue

        if method == "initialize":
            reply(mid, {
                "protocolVersion": msg.get("params", {}).get("protocolVersion")
                                   or "2025-06-18",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "freedl", "version": "1.0"},
            })
        elif method == "notifications/initialized":
            continue
        elif method == "ping":
            reply(mid, {})
        elif method == "tools/list":
            reply(mid, {"tools": [_tool_view(t) for t in TOOLS]})
        elif method == "tools/call":
            p = msg.get("params") or {}
            name = p.get("name")
            tool = BY_NAME.get(name)
            if not tool:
                reply(mid, error={"code": -32602, "message": f"没有这个工具：{name}"})
                continue
            try:
                text, bad = tool["func"](p.get("arguments") or {})
            except ValueError as e:          # 参数问题：让模型自己改
                reply(mid, {"content": [{"type": "text", "text": str(e)}],
                            "isError": True})
            except Exception as e:           # noqa: BLE001 服务端问题：说清原因
                log(f"{name} 出错：{type(e).__name__}: {e}")
                reply(mid, {"content": [{"type": "text",
                                         "text": f"{type(e).__name__}: {e}"}],
                            "isError": True})
            else:
                reply(mid, {"content": [{"type": "text", "text": text}],
                            "isError": bool(bad)})
        else:
            reply(mid, error={"code": -32601, "message": f"不支持的方法：{method}"})


if __name__ == "__main__":
    main()
