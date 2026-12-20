"""磁盘清理的转接器 —— 一个 MCP 插头，把「扫一遍看哪儿胖」和「确认后删」拆成两步。

为什么不让模型自己一段段试：
    本地模型自己拼 Get-ChildItem -Recurse 一层层算大小，扫四个目录要 266 秒，
    20 步的预算光摸底就烧掉一大半。慢的不是推理，是「每层目录都调一次 cmdlet」。
    这里一次扫完：os.scandir 递归 + 线程池并行 + 跳过重解析点，同样目录快 5~10 倍。

为什么 scan 和 clean 必须分开，而且 clean 只认编号：
    删东西不可逆。scan 把结果落成一份清单（#1 #2 …），clean 只接受
    「上一次 scan 出来的编号」。模型没法手写一个路径就把 C 盘删了。
    默认 dry_run=true，先出账单给人看，说清楚了再真删。

为什么真删走回收站：
    错了还能捞。回收站按盘容量 10% 自动淘汰最老的，不用自己管。

协议：stdio，每行一个 JSON-RPC 2.0。stdout 只放协议消息，日志走 stderr。

启动（agent-shell 的 config.json → mcp.servers.disk）：
    D:\\agent-shell\\venv\\Scripts\\python.exe D:\\agent-shell\\mcp\\disk_server.py
"""
import ctypes
import ctypes.wintypes as wt
import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor

REPORT_DIR = os.environ.get("CLEAN_REPORT_DIR", r"D:\agent-shell\data\clean")
LAST = os.path.join(REPORT_DIR, "last-scan.json")

# 判定四档：能直接删的、要人点头的、只报大小不给删的、碰都不能碰的
JUDGE = {"del": "可直接删", "ask": "要你确认", "info": "只看不动", "keep": "别动"}

# 硬保护：哪怕清单里有，也绝不交给删除函数。系统自己的东西只该用 DISM / 设置页去动
PROTECT = (
    r"c:\windows", r"c:\users", r"c:\programdata",
    r"c:\program files", r"c:\program files (x86)",
    r"c:\windows\system32", r"c:\windows\syswow64", r"c:\windows\winsxs",
    r"c:\windows\servicing", r"c:\windows\assembly",
    r"c:\recovery",
)

# 例外：这几个落在保护区内，但确实是「删了会自己重建」的缓存/临时。
# 没有这张白名单，C:\Windows 和 C:\Users 一刀切下去，连 Temp 都删不了。
_L = os.environ.get("LOCALAPPDATA", "").lower()
ALLOW = tuple(a for a in (
    r"c:\windows\temp",
    r"c:\windows\softwaredistribution\download",
    r"c:\windows\prefetch",
    os.path.join(_L, "temp"),
    os.path.join(_L, "crashdumps"),
    os.path.join(_L, "d3dscache"),
    os.path.join(_L, "nvidia", "dxcache"),
    os.path.join(_L, "microsoft", "windows", "explorer"),
    os.path.join(_L, "microsoft", "edge", "user data"),
    os.path.join(_L, "google", "chrome", "user data"),
    os.path.join(_L, "bravesoftware"),
) if a)

# deep 模式侦察时直接绕开的目录：扫它们纯粹是浪费时间，而且报了也不能删
SYS_SCAN_SKIP = {
    "windows", "program files", "program files (x86)", "programdata",
    "users",                                    # 用户目录单独扫一次，别在这儿重复算
    "$recycle.bin", "system volume information", "recovery", "perflogs",
    "config.msi", "boot", "msocache", "documents and settings",
}

FILE_ATTR_REPARSE = 0x400          # 联接点 / 符号链接，跟进去就跑到别的盘了


def log(*a):
    print(*a, file=sys.stderr, flush=True)


# ---------------------------------------------------------------- 小工具

def _size(n) -> str:
    """字节转人话。走 1024 进制，跟资源管理器一致。"""
    if not n or n <= 0:
        return "0"
    f = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if f < 1024 or unit == "TB":
            return f"{f:.1f} {unit}" if unit != "B" else f"{int(f)} B"
        f /= 1024
    return f"{f:.1f} TB"


def _is_link(entry) -> bool:
    """这个目录项是不是联接点/符号链接。Windows 上符号链接和 junction 都带这个属性。"""
    try:
        if entry.is_symlink():
            return True
        st = entry.stat(follow_symlinks=False)
        return bool(getattr(st, "st_file_attributes", 0) & FILE_ATTR_REPARSE)
    except OSError:
        return True                    # 连 stat 都失败的，当作不能碰


def _dir_size(path):
    """算一个目录的总大小。返回 (字节, 文件数, 跳过的错误数)。

    用栈 + scandir，不用 os.walk：walk 每层都要额外拼一次列表，
    scandir 拿到的 DirEntry 自带缓存过的 stat，几万小文件能差一倍。
    """
    total = files = errs = 0
    stack = [path]
    while stack:
        d = stack.pop()
        try:
            with os.scandir(d) as it:
                for e in it:
                    try:
                        if e.is_dir(follow_symlinks=False):
                            if _is_link(e):
                                continue
                            stack.append(e.path)
                        elif e.is_file(follow_symlinks=False):
                            total += e.stat(follow_symlinks=False).st_size
                            files += 1
                    except OSError:
                        errs += 1
        except OSError:
            errs += 1                  # 权限拒绝 / 目录跑了，跳过，别整锅翻
    return total, files, errs


# ---------------------------------------------------------------- 扫哪儿

def _env(k, default=""):
    v = os.environ.get(k)
    return v if v else default


def _targets():
    """要扫的位置。规则就硬编码在这张表里，想加一行就行。

    每项：(路径, 类别, 判定, 一句说明)
    判定 del = 纯缓存/临时，删了程序自己重建；ask = 删不删看人；
    keep = 系统关键，只报大小不动手。
    """
    L = _env("LOCALAPPDATA")
    U = _env("USERPROFILE")
    W = _env("SystemRoot", r"C:\Windows")
    out = []

    def add(p, kind, judge, note):
        if p and os.path.exists(p):
            out.append({"path": p, "kind": kind, "judge": judge, "note": note})

    # ---- 纯临时：删了谁也感觉不到 ----
    add(_env("TEMP") or os.path.join(L, "Temp"), "用户临时文件", "del", "程序的中间产物，删了自动重建")
    add(os.path.join(W, "Temp"), "系统临时文件", "del", "同上，系统级的那份")
    add(os.path.join(W, "SoftwareDistribution", "Download"),
        "更新包缓存", "del", "装完就没用的补丁包；删前最好把 wuauserv 停了")
    add(os.path.join(L, "CrashDumps"), "崩溃转储", "del", "程序崩一次留一个，几十上百兆")
    add(os.path.join(L, "D3DSCache"), "着色器缓存", "del", "游戏/显卡的编译缓存，删了会重新编译")
    add(os.path.join(L, "Microsoft", "Windows", "Explorer"),
        "缩略图/图标缓存", "del", "资源管理器自己会重建；删完可能要多刷一下")
    add(os.path.join(L, "NVIDIA", "DXCache"), "显卡着色器缓存", "del", "同上")

    # ---- 浏览器缓存：删了要重新登录的情况没有，只是首次打开慢一点 ----
    # Edge 在 Microsoft\Edge 下，Chrome 在 Google\Chrome 下；别把 Edge 写成顶层 Edge
    for brand, base in (
            ("Edge", os.path.join(L, "Microsoft", "Edge", "User Data")),
            ("Chrome", os.path.join(L, "Google", "Chrome", "User Data")),
            ("Brave", os.path.join(L, "BraveSoftware", "Brave-Browser", "User Data"))):
        if not os.path.isdir(base):
            continue
        # Default 之外还可能有 Profile 1 / Profile 2，各有各的缓存
        try:
            profiles = [e.path for e in os.scandir(base)
                        if e.is_dir(follow_symlinks=False)
                        and (e.name == "Default" or e.name.startswith("Profile"))]
        except OSError:
            profiles = []
        for prof in profiles:
            for sub, note in (("Cache", "网页缓存"),
                              ("Code Cache", "脚本编译缓存"),
                              ("GPUCache", "网页渲染缓存"),
                              ("Service Worker\\CacheStorage", "离线缓存")):
                add(os.path.join(prof, sub), f"{brand} {note}", "del",
                    "删了只是下次打开网页慢一点，不影响登录")

    # ---- 要人点头的：安装包、旧备份 ----
    for d, label in ((os.path.join(U, "Downloads"), "下载目录"),
                     (os.path.join(U, "Desktop"), "桌面")):
        if not os.path.isdir(d):
            continue
        try:
            for e in os.scandir(d):
                if not e.is_file(follow_symlinks=False):
                    continue
                if os.path.splitext(e.name)[1].lower() not in (
                        ".exe", ".msi", ".iso", ".zip", ".7z", ".rar", ".msix"):
                    continue
                st = e.stat(follow_symlinks=False)
                age = (time.time() - st.st_mtime) / 86400
                if age < 30 or st.st_size < 50 * 1024 * 1024:
                    continue           # 太新或太小，不值得占一行
                out.append({"path": e.path, "kind": f"{label}·旧安装包", "judge": "ask",
                            "note": f"{int(age)} 天没动过，{_size(st.st_size)}"})
        except OSError:
            continue                   # 这个目录读不了就跳过，不影响别人的

    # ---- 别动：只报大小，让人知道它占多少，但盘它得用专门工具 ----
    add(os.path.join(W, "WinSxS"), "组件库", "keep", "删不得，要清用 DISM /StartComponentCleanup")
    hb = os.path.join(os.path.splitdrive(W)[0] + "\\", "hiberfil.sys")
    if os.path.isfile(hb):
        try:
            out.append({"path": hb, "kind": "休眠文件", "judge": "keep",
                        "note": "占着整机内存那么大；不要就 powercfg /h off"})
        except OSError:
            pass

    # ---- 回收站 ----
    for drive in _drives():
        rb = os.path.join(drive, "$Recycle.Bin")
        if os.path.isdir(rb):
            add(rb, f"{drive} 回收站", "ask", "清空就真没了，先看看有没有要找回来的")

    return out


def _drives():
    return [f"{c}:\\" for c in "CDEFGH" if os.path.isdir(f"{c}:\\")]


def _big_dirs(root, min_mb=500, limit=8, skip=SYS_SCAN_SKIP):
    """看一个目录底下哪些一级子目录胖。deep 模式用，帮人找「谁在吃盘」。

    结果一律标 info（只看不动）：这些是「哪块最沉」的情报，
    不是「删这里」的指令。真要大扫除，得人自己进去看是什么再决定。
    """
    found = []
    try:
        with os.scandir(root) as it:
            dirs = [e for e in it
                    if e.is_dir(follow_symlinks=False) and not _is_link(e)
                    and e.name.lower() not in skip]
    except OSError:
        return found
    def one(e):
        b, _, _ = _dir_size(e.path)
        return (b, e.path) if b >= min_mb * 1024 * 1024 else None
    with ThreadPoolExecutor(max_workers=6) as ex:
        for r in ex.map(one, dirs):
            if r:
                found.append(r)
    found.sort(reverse=True)
    return found[:limit]


# ---------------------------------------------------------------- 扫描

def _scan(mode="junk"):
    """扫一遍，落清单。返回 (条目列表, 耗时秒, 报告路径)。"""
    t0 = time.time()
    items = _targets()

    # 并行算大小；单个目录再大也不会拖住别的
    def measure(it):
        if it["judge"] == "keep" and it["kind"] == "休眠文件":
            # 休眠文件单个，不是目录，直接读它自己的大小
            b = os.path.getsize(it["path"]) if os.path.isfile(it["path"]) else 0
            return b, 1, 0
        return _dir_size(it["path"])

    with ThreadPoolExecutor(max_workers=8) as ex:
        for it, (b, f, e) in zip(items, ex.map(measure, items)):
            it["bytes"] = b
            it["files"] = f
            it["errors"] = e

    # 大目录侦察：只在 deep 模式下跑。结果只报不动 —— 这是「谁在吃盘」的情报，
    # 不是「删这里」的指令。系统目录（Windows / Program Files）直接绕开，扫了也白扫。
    if mode == "deep":
        jobs = [(d, f"{d[0]} 盘") for d in _drives()]
        u = _env("USERPROFILE")
        if u and os.path.isdir(u):
            jobs.append((u, "用户目录"))

        def per(pair):
            root, label = pair
            return [(b, p, label) for b, p in _big_dirs(root, 500, 6)]

        with ThreadPoolExecutor(max_workers=4) as ex:
            for group in ex.map(per, jobs):
                for b, p, label in group:
                    items.append({"path": p, "kind": f"{label}·大目录", "judge": "info",
                                  "note": "deep 找出来的胖子，只报不动；要清得先进去看是什么",
                                  "bytes": b, "files": 0, "errors": 0})

    # 排完序再编号：大的在前，人一眼看到症结
    order = {"del": 0, "ask": 1, "info": 2, "keep": 3}
    items.sort(key=lambda x: (order[x["judge"]], -x["bytes"]))
    for i, it in enumerate(items, 1):
        it["id"] = i

    cost = time.time() - t0
    report = _write_report(items, cost, mode)
    os.makedirs(REPORT_DIR, exist_ok=True)
    with open(LAST, "w", encoding="utf-8") as f:
        json.dump({"when": time.strftime("%Y-%m-%d %H:%M:%S"), "items": items},
                  f, ensure_ascii=False, indent=1)
    return items, cost, report


def _write_report(items, cost, mode):
    """清单落成 md，界面上点开就能看，也能留个底。"""
    os.makedirs(REPORT_DIR, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    path = os.path.join(REPORT_DIR, f"扫描-{stamp}.md")
    tot = {k: sum(i["bytes"] for i in items if i["judge"] == k) for k in JUDGE}
    lines = [f"# 磁盘扫描 · {time.strftime('%Y-%m-%d %H:%M:%S')}",
             "", f"模式 `{mode}`，用了 {cost:.1f} 秒，扫了 {len(items)} 处。", "",
             "| 判定 | 合计 |", "|---|---|"]
    for k, v in JUDGE.items():
        lines.append(f"| {v} | {_size(tot[k])} |")
    for k in ("del", "ask", "keep"):
        rows = [i for i in items if i["judge"] == k]
        if not rows:
            continue
        lines += ["", f"## {JUDGE[k]}（{_size(tot[k])}，{len(rows)} 处）", "",
                  "| # | 大小 | 位置 | 类别 | 说明 |", "|---|---|---|---|---|"]
        for i in rows:
            lines.append(f"| {i['id']} | {_size(i['bytes'])} | `{i['path']}` | "
                         f"{i['kind']} | {i['note']} |")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    return path


def _summary(items, cost, mode):
    """给模型看的那几行。带编号，好让 clean 直接引用。"""
    tot = {k: sum(i["bytes"] for i in items if i["judge"] == k) for k in JUDGE}
    out = [f"扫描用了 {cost:.1f} 秒（{mode} 模式），{len(items)} 处，"
           f"可直接删 {_size(tot['del'])}。"]
    for k in ("del", "ask", "info", "keep"):
        rows = [i for i in items if i["judge"] == k]
        if not rows:
            continue
        out += ["", f"【{JUDGE[k]}】{_size(tot[k])} / {len(rows)} 处"]
        cap = 8 if k in ("info", "keep") else 12
        for i in rows[:cap]:
            out.append(f"  #{i['id']}  {_size(i['bytes']):>9}  {i['path']}  ({i['kind']})")
        if len(rows) > cap:
            out.append(f"  …还有 {len(rows) - cap} 处，完整清单在报告里")
    if tot["del"]:
        out += ["", f"要清，就 clean ids=…（先给 dry_run=true 看账单，说好了再 false）。"]
    else:
        out += ["", "没找到能直接删的东西，这盘挺干净。"]
    return "\n".join(out)


# ---------------------------------------------------------------- 删

class SHFILEOP(ctypes.Structure):
    _fields_ = [("hwnd", wt.HWND), ("wFunc", wt.UINT),
                ("pFrom", wt.LPCWSTR), ("pTo", wt.LPCWSTR),
                ("fFlags", ctypes.c_uint16),
                ("fAnyOperationsAborted", wt.BOOL),
                ("hNameMappings", ctypes.c_void_p),
                ("lpszProgressTitle", wt.LPCWSTR)]


def _to_trash(paths):
    """扔进回收站。用 SHFileOperationW，纯 ctypes，不依赖 pywin32。

    为什么不用 os.remove：硬删没有后悔药。回收站能还原，
    满了系统自己淘汰最老的，不用管。
    """
    FO_DELETE = 3
    FOF_SILENT, FOF_NOCONFIRMATION, FOF_ALLOWUNDO = 0x0004, 0x0010, 0x0040
    FOF_NOERRORUI, FOF_NOCONFIRMMKDIR = 0x0400, 0x0200
    if not hasattr(ctypes, "windll"):
        raise RuntimeError("这个插头只能在 Windows 上用")
    op = SHFILEOP()
    # 多路径用 \0 分隔，整串再以一个 \0 收尾（等于双 \0）
    op.pFrom = "\0".join(paths) + "\0\0"
    op.wFunc = FO_DELETE
    op.fFlags = (FOF_SILENT | FOF_NOCONFIRMATION | FOF_ALLOWUNDO
                 | FOF_NOERRORUI | FOF_NOCONFIRMMKDIR)
    rc = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
    return rc, bool(op.fAnyOperationsAborted)


def _guarded(p):
    """这条路径能不能交出去删。

    先看例外（明确是缓存/临时的才放行），再看保护区。
    顺序反了就会把 C:\\Windows\\Temp 也拦掉 —— 那正是最该清的地方。
    """
    low = os.path.abspath(p).lower()
    for a in ALLOW:
        if low == a or low.startswith(a + "\\"):
            return True
    for pre in PROTECT:
        if low == pre or low.startswith(pre + "\\"):
            return False
    return True


def _load_last():
    if not os.path.isfile(LAST):
        raise ValueError("还没扫过。先 scan 一次，clean 只认上一次 scan 出来的编号。")
    with open(LAST, encoding="utf-8") as f:
        return json.load(f)


def _parse_ids(v):
    """ids 允许 "1,2,5" / [1,2,5] / "1 2 5" / "all"。"""
    if v is None:
        raise ValueError("要删哪些？给编号，比如 ids=\"1,2,5\"；全删给 ids=\"all\"")
    if isinstance(v, (int, float)):
        return [int(v)]
    if isinstance(v, (list, tuple)):
        return [int(x) for x in v]
    s = str(v).strip().lower()
    if s in ("all", "全部", "*"):
        return "all"
    out = []
    for part in s.replace("，", ",").replace(" ", ",").split(","):
        part = part.strip().lstrip("#")
        if not part:
            continue
        try:
            out.append(int(part))
        except ValueError:
            raise ValueError(f"「{part}」不是编号。给 clean 的是 scan 结果里 # 后面那个数字。") from None
    if not out:
        raise ValueError("没解析出任何编号。")
    return out


# ---------------------------------------------------------------- 工具

def t_scan(a):
    mode = (a.get("mode") or "junk").strip().lower()
    if mode not in ("junk", "deep"):
        raise ValueError("mode 只有 junk（只扫已知垃圾位，快）和 deep（顺带查各盘大目录，慢一些）")
    items, cost, report = _scan(mode)
    text = _summary(items, cost, mode)
    return f"{text}\n\n__ART__ {report}", False


def t_clean(a):
    ids = _parse_ids(a.get("ids"))
    dry = a.get("dry_run", True)
    if isinstance(dry, str):
        dry = dry.strip().lower() not in ("0", "false", "no", "否", "不")
    last = _load_last()
    by_id = {i["id"]: i for i in last["items"]}

    if ids == "all":
        pool = [i for i in last["items"] if i["judge"] in ("del", "ask")]
    else:
        missing = [i for i in ids if i not in by_id]
        if missing:
            raise ValueError(f"清单里没有编号 {missing}。重扫一次（编号会变），或者核对一下。")
        pool = [by_id[i] for i in ids]
        # 「只看不动」和「别动」这两档，点名了也不给删
        refused = [i for i in pool if i["judge"] in ("keep", "info")]
        if refused:
            raise ValueError("这几条只报不删，clean 不接：\n" + "\n".join(
                f"  #{i['id']}  {JUDGE[i['judge']]}  {i['path']}" for i in refused))

    blocked = [i for i in pool if not _guarded(i["path"])]
    pool = [i for i in pool if _guarded(i["path"])]
    total = sum(i["bytes"] for i in pool)

    if not pool:
        msg = "这些编号对应的东西一个都不能动（系统关键目录）。"
        if blocked:
            msg += "\n被拦下的：" + "、".join(i["path"] for i in blocked)
        return msg, True

    head = [f"清单来自 {last['when']}，这批 {len(pool)} 处，合计 {_size(total)}。"]
    if blocked:
        head.append(f"另有 {len(blocked)} 处属于系统保护，已跳过。")

    if dry:
        detail = [f"  #{i['id']}  {_size(i['bytes']):>9}  {i['path']}"
                  for i in pool]
        text = "\n".join(head + ["", "【预演，什么都没删】"] + detail
                         + ["", "确认无误就把 dry_run 设成 false 再调一次。"])
        return text, False

    rc, aborted = _to_trash([i["path"] for i in pool])
    ok = rc == 0 and not aborted
    detail = [f"  #{i['id']}  {_size(i['bytes']):>9}  {i['path']}" for i in pool]
    body = ["\n".join(head + [""] + detail), ""]
    if ok:
        body.append(f"已进回收站，能腾出约 {_size(total)}（实际以盘为准）。要后悔就去回收站还原。")
    else:
        body.append(f"有一批没删成（返回码 {rc}，{('被中断' if aborted else '部分文件被占用')}）。"
                    f"被占用的多半正在跑，关了那个程序再试。")

    # 删过的从清单里划掉，免得再 clean 一次又来一遍
    remain = [i for i in last["items"] if i["id"] not in {p["id"] for p in pool}]
    try:
        with open(LAST, "w", encoding="utf-8") as f:
            json.dump({"when": last["when"], "items": remain}, f, ensure_ascii=False, indent=1)
    except OSError:
        pass
    return "\n".join(body), not ok


def t_open_folder(a):
    p = (a.get("path") or REPORT_DIR).strip()
    if not os.path.exists(p):
        raise ValueError(f"没有这个位置：{p}")
    os.startfile(p)                    # noqa: S606 本机开个窗口，没风险
    return f"已打开：{p}", False


def _schema(props, required=()):
    return {"type": "object", "properties": props, "required": list(required)}


TOOLS = [
    {
        "name": "scan",
        "description": "扫一遍磁盘，找出能清的地方，按大小排好给编号。"
                       "一次扫完（几秒到几十秒），不要自己再用 Get-ChildItem 一层层算大小。"
                       "mode=junk 只扫已知垃圾位（临时文件、浏览器缓存、崩溃转储、旧安装包、回收站），最快；"
                       "mode=deep 再顺带查各盘根下哪些一级目录最胖，慢一些。"
                       "报告会落成文件，界面上能直接点开。",
        "parameters": _schema({
            "mode": {"type": "string", "enum": ["junk", "deep"],
                     "description": "junk 只扫垃圾位（默认）；deep 额外查各盘大目录"},
        }),
        "func": t_scan,
    },
    {
        "name": "clean",
        "description": "按 scan 给的编号清理。只认上一次 scan 出来的 #编号，不接受文件路径——"
                       "所以不能凭空指定删什么。默认 dry_run=true 只出账单，人看过再设 false 真删。"
                       "真删是扔进回收站，能还原。系统关键目录会被硬拦，拦了会说。",
        "parameters": _schema({
            "ids": {"type": "string",
                    "description": "编号，如 \"1,3,5\"；全删给 \"all\"（会跳过「别动」那些）"},
            "dry_run": {"type": "boolean",
                        "description": "预演不真删，默认 true；确认后给 false"},
        }, ["ids"]),
        "func": t_clean,
    },
    {
        "name": "open_folder",
        "description": "在资源管理器里打开一个目录，让人自己去看。不填就打开报告目录。",
        "parameters": _schema({
            "path": {"type": "string", "description": "要打开的目录"},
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

    log(f"disk 插头起来了，报告落在 {REPORT_DIR}，{len(TOOLS)} 个工具")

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
                "serverInfo": {"name": "disk", "version": "1.0"},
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
