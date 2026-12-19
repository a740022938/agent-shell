"""卸软件：和 install 正好相反——装完要「证明它在」，卸完要「证明它没了」。

卸的时候一个小疏忽会留下垃圾：目录、注册表键、快捷方式。人下次装同一个东西，
安装器一看有残留就当成「已安装」，于是要么走修复、要么报 1638，怎么都不对。
所以卸载的核心不是那条命令，是**事后的清点**：
    哪些东西装之前有、现在该没了（反向验收）
    哪些东西卸完之后只剩个壳（空注册表键、空目录）
    剩的要不要清（这一步得人点头）

为什么默认不清：删注册表是不可逆的，而「空壳键」的判据只有一条——它下面没有任何值。
这个判据很硬（有值就是有东西），但也只能证明「空」，不能证明「这个空键属于刚才卸的那个软件」。
所以默认只报告，`clean=True` 才动手；动手范围也死死卡在 HKCU（当前用户），
绝不碰 HKLM——那是全机器的，删错一个键可能连开机都受影响。

三条规矩：

1. **静默参数按卸载器类型给**。Inno 的卸载器叫 `unins000.exe`（`/VERYSILENT`），
   NSIS 的叫 `uninstall.exe`（`/S`），msi 走 `msiexec /x … /qn`。按文件名猜是合理的，
   但要在说明里写清楚「是猜的」，卡住了让人换参数。
2. **反向验收要验「没了」**，不是验「跑起来了」。所以 verify 里的 file:/reg: 期待结果是
   **不存在**，cmd: 期待**跑不起来**。这一条最容易写反，写反了就是把「装成功」当「卸成功」。
3. **只清空壳，不清「有东西的」**。一个键下面只要还有一条值，就不动它——宁可留一点垃圾，
   也不替人做一个删不回来的决定。
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import time
import unicodedata
from pathlib import Path


# Windows Installer 的卸载语义（和安装共用一张表，但 1605/1614 只在卸载时才见）
UNINSTALL_CODES = {
    0: "卸掉了",
    3010: "卸掉了，但要重启才算完（文件还被占着，重启才真删干净）",
    1641: "卸掉了，卸载器自己发起了重启",
    1602: "用户取消了卸载",
    1603: "致命错误：多半是文件被占用（软件还开着）、或者没权限",
    1605: "这个产品本来就没装（所以等于已经卸干净了）",
    1614: "这个产品已经卸过了（登记信息都没了）",
    1618: "另一个安装/卸载正在进行，等它完了再来",
    1619: "卸载包打不开（路径错、文件损坏）",
    5: "拒绝访问：要管理员权限",
}

_NO_KEY = re.compile(r"错误|系统找不到|ERROR|Unable to find", re.I)
# reg query 末尾那句「End of search: 3 match(es) found.」（中文系统是「搜索结束」），
# 它既不顶格也不缩进的样子都有，留在 values 里会让「这个键空了没」判错。
_JUNK = re.compile(r"^End of search|搜索结束|match\(es\) found", re.I)

# 卸载器的典型文件名 → 默认静默参数（按文件名猜的，说明里会写清楚）
_DEFAULT_SILENT = (
    (re.compile(r"^unins\d*\.exe$", re.I), "/VERYSILENT /NORESTART"),   # Inno Setup
    (re.compile(r"^uninstall.*\.exe$", re.I), "/S"),                    # NSIS
)


class UninstallError(Exception):
    """参数不对、卸载器不在——起跑前就该拦住。"""


_BAD_CAT = {"Cc", "Cn", "Co", "Cs", "Cf"}


def _score(s: str) -> int:
    """给一次解码结果打「像不像人话」的分：控制符/私用区/未分配字符都算坏。
    msiexec 的 UTF-16LE 用 GB18030 也能"解成功"，但会解出私用区字符（\\ue7xx），
    正是靠这个分数把它比下去。"""
    bad = 0
    for ch in s:
        if ch in "\r\n\t":
            continue
        if unicodedata.category(ch) in _BAD_CAT:
            bad += 10
    return bad


def _decode(b: bytes) -> str:
    """控制台输出解码。中文 Windows 上什么样都有，真机逐一撞过：
    - 多数现代 CLI：UTF-8
    - reg.exe / 老卸载器：GBK（cp936）
    - **msiexec /qn：UTF-16LE**（没有 BOM；而且 GB18030 也能"解成功"，
      只是满屏私用区字符——所以不能靠"谁先解成功"，要比谁解得干净）
    """
    if not b:
        return ""
    if b[:2] == b"\xff\xfe":
        return b[2:].decode("utf-16-le", "replace").rstrip("\x00")
    cands = []
    for order, enc in enumerate(("utf-8", "gbk", "gb18030", "utf-16-le")):
        try:
            s = b.decode(enc)
        except UnicodeDecodeError:
            continue
        cands.append((_score(s), order, s))
    if not cands:
        return b.decode("utf-8", "replace")
    cands.sort(key=lambda t: (t[0], t[1]))
    return cands[0][2].rstrip("\x00")


def _run(cmd: str, timeout: int = 60) -> tuple[int, str]:
    """跑一条命令，拿 (退出码, 输出)。不抛异常——退出码本身就是结果的一部分。"""
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        r = subprocess.run(cmd, shell=True, capture_output=True, timeout=timeout,
                           creationflags=flags)
    except subprocess.TimeoutExpired:
        return -1, f"命令跑超时（{timeout} 秒）被掐了：{cmd}"
    except Exception as e:                               # noqa: BLE001
        return -1, f"命令起不来：{type(e).__name__}: {e}"
    return r.returncode, _decode(r.stdout) + _decode(r.stderr)


def guess_silent(path: str) -> str:
    """按卸载器的文件名猜静默参数。猜不到就返回空（意思是：得你自己给）。"""
    name = Path(str(path or "")).name
    for pat, args in _DEFAULT_SILENT:
        if pat.match(name):
            return args
    return ""


def build(path: str, silent: str = "") -> tuple[str, str]:
    """把「卸载器」变成一条命令行。返回 (命令, 给人看的说明)。"""
    p = Path(str(path or "").strip().strip('"'))
    if not str(path or "").strip():
        raise UninstallError("没给卸载器路径。可以是安装包（.msi 会走 msiexec /x）、"
                             "也可以是软件目录里的 unins000.exe / uninstall.exe")
    if not p.exists():
        raise UninstallError(f"卸载器不在这里：{p}")
    if p.is_dir():
        raise UninstallError(f"这是个文件夹，不是卸载器：{p}\n"
                             "要不给里面的 unins000.exe / uninstall.exe，"
                             "要不给安装时用的那个 .msi")

    quoted = f'"{p}"'
    notes = []
    if p.suffix.lower() == ".msi":
        args = (silent or "").strip() or "/qn /norestart"
        cmd = f"msiexec /x {quoted} {args}"
        notes.append(f"用 msiexec 卸载（参数 {args}）")
    else:
        args = (silent or "").strip()
        guessed = ""
        if not args:
            guessed = guess_silent(str(p))
            args = guessed
        cmd = f"{quoted} {args}".strip()
        if guessed:
            notes.append(f"按文件名认出来这是 {p.name}，静默参数用 {guessed}"
                         "（猜的；要是卡在那儿不动，就自己给 silent）")
        elif args:
            notes.append(f"带参数 {args} 跑")
        else:
            notes.append("没给静默参数，也不认得这个卸载器——它会弹出确认窗口等人点")
    return cmd, "；".join(notes)


def explain(code: int) -> str:
    """卸载退出码翻成人话。特别要记住：1605/1614 其实是好消息（本来就没装）。"""
    if code in UNINSTALL_CODES:
        return UNINSTALL_CODES[code]
    if code == 0:
        return "卸掉了"
    if code > 0:
        return f"退出码 {code}（没有对照表，去看卸载器日志）"
    return f"退出码 {code}（负数一般是被强行结束，比如超时被掐）"


# ------------------------------------------------------------------ 注册表快照


def parse_reg(text: str) -> dict:
    """解析 `reg query KEY /s` 的输出 → {小写键名: {"name": 原样键名, "values": [值名…]}}。

    reg query 的输出只有两种行：顶格的键名、缩进的值行。值名里可能有空格，
    所以不能按空格切，只能按「两个以上空格 / Tab」切——`reg` 自己就是这么对齐的。
    """
    out: dict = {}
    cur = None
    for raw in str(text or "").splitlines():
        line = raw.rstrip()
        if not line.strip():
            continue
        if line.lstrip().startswith("HKEY_"):
            key = line.strip()
            cur = key.lower()
            out.setdefault(cur, {"name": key, "values": []})
            continue
        if cur is None:
            continue
        s = line.strip()
        if _NO_KEY.search(s) or _JUNK.search(s):
            continue
        # 值行：值名 + 若干空格/Tab + 类型 + 若干空格 + 数据
        parts = re.split(r"\s{2,}|\t+", s, maxsplit=1)
        name = parts[0] if parts else s
        data = parts[1] if len(parts) > 1 else ""
        # 去掉类型前缀（REG_SZ / REG_DWORD / …），只留数据本身——
        # 「这条值指向的路径还在不在」要靠它判，混着类型名就没法认。
        data = re.sub(r"^REG_[A-Z_]+\s*", "", data).strip()
        out[cur]["values"].append(name)
        out[cur].setdefault("data", {})[name] = data
    return out


def snapshot(entries: list[str], timeout: int = 30) -> dict:
    """给一组 `reg:KEY` / `file:路径` 拍快照，卸载完之后拿来比对。

    返回 {entry: {"kind":…, "exists":…, "values": 值条数, "files": 文件数, "bytes": 字节数}}
    """
    snap: dict = {}
    for e in entries:
        kind, _, what = str(e).partition(":")
        kind, what = kind.strip().lower(), what.strip().strip('"')
        if not what:
            continue
        if kind == "reg":
            code, txt = _run(f'reg query "{what}" /s', timeout=timeout)
            keys = parse_reg(txt) if code == 0 else {}
            snap[e] = {
                "kind": "reg", "what": what, "exists": bool(keys),
                "keys": keys,
                "values": sum(len(v["values"]) for v in keys.values()),
                "subkeys": max(0, len(keys) - 1),
            }
        elif kind == "file":
            p = Path(what)
            if p.is_dir():
                files = bytes_ = 0
                for root, _dirs, names in os.walk(p):
                    for n in names:
                        files += 1
                        try:
                            bytes_ += (Path(root) / n).stat().st_size
                        except OSError:
                            pass
                snap[e] = {"kind": "file", "what": what, "exists": True,
                           "is_dir": True, "files": files, "bytes": bytes_}
            else:
                snap[e] = {"kind": "file", "what": what, "exists": p.exists(),
                           "is_dir": False,
                           "files": 1 if p.exists() else 0,
                           "bytes": p.stat().st_size if p.exists() else 0}
        else:
            snap[e] = {"kind": kind, "what": what, "exists": None}
    return snap


_PATHY = re.compile(r"[\\/]|^[A-Za-z]:")


def _shell_kind(kd: dict, k: str) -> str:
    """这个键（含所有子孙）现在算不算「壳」，算哪一种。

    两种壳，判据都是硬的：

        empty     —— 一条值都没有（真机里 3.11 卸完就是这样）
        dangling  —— 有值，但没有一条「指向还存在的文件」：全是从前那个目录的
                     旧路径（`…\\Lib\\;…\\DLLs\\`）和版本号。判据落在「指向的东西还在不在」，
                     不看值的名字，所以换哪个软件都认。

    只要有一条值指向现存路径，就返回 ""（不是壳）——那是还有用的东西，一律不动。
    `%XXX%` 这种环境变量没展开，拿它判会误伤，算「存在」。
    """
    total = live = 0
    for o, v in kd.items():
        if not (o == k or o.startswith(k + "\\")):
            continue
        data_map = v.get("data") or {}
        for name in v["values"]:
            total += 1
            data = str(data_map.get(name) or "")
            for frag in re.split(r"[;；]", data):
                f = frag.strip().strip('"')
                if not f or not _PATHY.search(f):
                    continue
                if "%" in f or Path(f).exists():
                    live += 1
    if live:
        return ""
    return "empty" if total == 0 else "dangling"


def hollow(snap_before: dict, snap_after: dict) -> list[dict]:
    """比对两次快照，挑出「卸完之后只剩空壳」的东西。

    空壳的定义只有一条，硬得很：
        注册表——这个键下面（含所有子键）**一条值都没有**
        目录  ——这棵子树里**一个文件都没有**
    返回最上层的那种壳：父目录空了就不必再报子目录（删父目录就一锅端了）。
    """
    out = []
    for e, a in (snap_after or {}).items():
        b = (snap_before or {}).get(e) or {}
        if a.get("kind") == "reg":
            if not a.get("exists"):
                continue                     # 整个键没了，干净，最理想
            keys = a.get("keys") or {}
            bk = b.get("keys") or {}

            def _vals(kd: dict, k: str) -> int:
                """这棵子树（自己 + 所有子孙）一共有几条值。"""
                return sum(len(v["values"]) for o, v in kd.items()
                           if o == k or o.startswith(k + "\\"))

            # 判据按「键」算，不按整条快照算：父键还挂着 DisplayName、
            # 里面某个子键空了，那也是残留，而且该清的正是那个子键。
            # 同时要求「卸之前这里有值」——本来就空的键不是我们弄出来的，别乱认领。
            dead = []
            for k in keys:
                kind = _shell_kind(keys, k)
                if kind and _vals(bk, k) > 0:
                    dead.append((k, kind))
            # 只报最上层：父子都空了报父就够（删父一锅端），别让人以为有几堆垃圾
            dead_keys = [k for k, _kind in dead]
            for k, kind in dead:
                if any(k != o and k.startswith(o + "\\") for o in dead_keys):
                    continue
                out.append({"kind": "reg", "path": keys[k]["name"],
                            "shell": kind,
                            "note": ("这个键连同下面的子键，一条值都没有了" if kind == "empty"
                                     else "值还在，但没有一条指向还存在的文件——"
                                          "全是悬空的旧路径和版本号"),
                            "before_values": _vals(bk, k)})
        elif a.get("kind") == "file" and a.get("exists"):
            if a.get("is_dir"):
                if a.get("files"):
                    continue                 # 还有文件 → 不动
                out.append({"kind": "dir", "path": a["what"],
                            "note": "目录还在，但里面一个文件都没有",
                            "before_files": b.get("files", 0)})
            else:
                out.append({"kind": "file", "path": a["what"],
                            "note": "文件还在（卸完应该没了）",
                            "before_files": 1})
    return out


def residue(snap: dict) -> list[dict]:
    """没有卸载器可跑时的残留判定：只对你指名的位置做一次体检。

    现实里有一大类东西没有卸载器：绿色软件、卸载器已经被删、安装器只解压不登记
    （真机遇到的 Python 3.11.9 就是这样——目录、注册表登记都在，`unins*.exe` 却没有）。
    这种情况没有「卸载前后」可比，能比的只有「这地方现在还有没有用」——
    所以判据不变，还是那两种壳：一条值都没有 / 有值但全指向空。

    和 `hollow()` 的区别只有两点：① 不需要 before；② 不做「卸前有值才算」的认领过滤
    （own 是你亲自指名的，本来就该由你负责）。
    """
    out = []
    for _e, a in (snap or {}).items():
        if a.get("kind") == "reg":
            if not a.get("exists"):
                continue                     # 整个键都没了，最理想
            keys = a.get("keys") or {}
            dead = [(k, _shell_kind(keys, k)) for k in keys]
            dead = [(k, kind) for k, kind in dead if kind]
            dead_keys = [k for k, _k in dead]
            for k, kind in dead:
                if any(k != o and k.startswith(o + "\\") for o in dead_keys):
                    continue                 # 父子都空，报父就够
                out.append({"kind": "reg", "path": keys[k]["name"], "shell": kind,
                            "note": ("这个键连同下面的子键，一条值都没有" if kind == "empty"
                                     else "值还在，但没有一条指向还存在的文件"),
                            "before_values": sum(len(v["values"]) for o, v in keys.items()
                                                 if o == k or o.startswith(k + "\\"))})
        elif a.get("kind") == "file" and a.get("exists"):
            if a.get("is_dir"):
                if a.get("files"):
                    continue                 # 还有文件 → 那是有用的东西，不动
                out.append({"kind": "dir", "path": a["what"],
                            "note": "目录还在，但里面一个文件都没有",
                            "before_files": 0})
            else:
                out.append({"kind": "file", "path": a["what"],
                            "note": "文件还在（本该没了）", "before_files": 1})
    return out


def is_user_scope(key: str) -> bool:
    """只允许动当前用户的 HKCU。HKLM 是全机器的，删错一个键能影响开机。"""
    return _norm_key(key).startswith("hkey_current_user")


def backup_root() -> Path:
    """备份放哪儿：`data\\regbackups\\`。

    为什么不放 `data\\backups`（那里本来是给「覆盖写前备份」用的）：那棵树有保留策略
    （只留最近 100 批），而且测试里会被整棵 `rmtree` 当沙盒清（`test_backup.py` 第一版
    就是这么干的——一次全量回归把卸载护栏刚导出的 `.reg` 全抹了，连目录都没了）。
    真备份不能住在随时会被清理的房子里，所以物理隔开。
    """
    from . import config
    return Path(config.data_dir("regbackups"))


def backup_reg(key: str, base: Path | None = None) -> tuple[Path | None, str]:
    """删键之前，先把整棵键导出一份 `.reg`。

    为什么必须先备份再删：`reg delete` 没有回收站，删错了就真没了。上一刀就是这么
    把 3.12 / 3.13 的组件登记项删掉的——判据没错、范围错了，而错了没有退路。
    所以规矩定死：**备份不成功就不许删**。宁可这次没清干净，也不许制造一个不可逆的动作。

    恢复只要一句：`reg import "备份.reg"`。
    """
    if not str(key or "").strip():
        return None, "备份失败：没给键名"
    base = Path(base) if base else backup_root()
    base.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    safe = re.sub(r"[^0-9A-Za-z._-]+", "_", str(key)).strip("_")[-60:] or "key"
    out = base / f"{stamp}-{safe}.reg"
    code, txt = _run(f'reg export "{key}" "{out}" /y', timeout=60)
    if code == 0 and out.exists() and out.stat().st_size > 0:
        return out, f"已备份 {out.stat().st_size} 字节 → {out}"
    return None, f"导出备份失败，所以不动它：{txt.strip()[:160]}"


def note_removed_dirs(paths: list[str], base: Path | None = None) -> str:
    """删掉的空目录没内容可备份，但得留一笔账：删过什么、什么时候删的。"""
    if not paths:
        return ""
    base = Path(base) if base else backup_root()
    base.mkdir(parents=True, exist_ok=True)
    log = base / "removed-dirs.log"
    stamp = time.strftime("%Y-%m-%d %H:%M:%S")
    with open(log, "a", encoding="utf-8") as f:
        for p in paths:
            f.write(f"{stamp}\t{p}\n")
    return f"删过的空目录记在 {log}"


def delete_reg(key: str, backup_dir: Path | None = None) -> tuple[bool, str]:
    """删一个注册表键（含子树）。只删 HKCU，别的拒。先 `reg export` 备份，**备份不成就不删**。"""
    if not is_user_scope(key):
        return False, f"拒绝：{key} 不在 HKEY_CURRENT_USER 下（动 HKLM 要管理员，而且风险太大）"
    bak, why = backup_reg(key, backup_dir)
    if bak is None:
        return False, why
    code, txt = _run(f'reg delete "{key}" /f', timeout=30)
    if code == 0:
        return True, f"删了 {key}（备份在 {bak}，后悔就 reg import 回来）"
    return False, f"删不掉 {key}：{txt.strip()[:160]}（备份仍在 {bak}）"


def rmdir_tree(path: str) -> tuple[bool, str]:
    """删一个（已经确认没有文件的）目录树。有文件就拒——那种情况得人来决定。"""
    p = Path(path)
    if not p.exists():
        return True, f"{p} 本来就不在了"
    for _root, _dirs, names in os.walk(p):
        if names:
            return False, f"拒绝：{p} 里还有文件，不清（只清空壳）"
    try:
        shutil.rmtree(p)
        return True, f"删了空目录 {p}"
    except Exception as e:                               # noqa: BLE001
        return False, f"删不掉 {p}：{type(e).__name__}: {e}"


# ------------------------------------------------------------------ 反向验收


def check_gone(verify: str) -> tuple[bool, str]:
    """卸载后验收：verify 里每一条都该**不存在**了，全部满足才算卸干净。

    file: / reg: 期待不存在；cmd: 期待跑不起来（跑得起来说明还在）。
    这条最容易写反——验「跑起来了」等于把「装成功」当「卸成功」。
    """
    lines = [ln.strip() for ln in str(verify or "").splitlines() if ln.strip()]
    if not lines:
        return True, "没要求卸后验收（只看卸载器的退出码）"
    got, left = [], []
    for ln in lines:
        kind, _, what = ln.partition(":")
        kind, what = kind.strip().lower(), what.strip().strip('"')
        if kind not in ("file", "cmd", "reg") or not what:
            left.append(f"{ln}（这行没写前缀，要写 file: / cmd: / reg: 开头）")
            continue
        try:
            if kind == "file":
                still = Path(what).exists()
                got.append(f"文件{'还在' if still else '没了'}：{what}")
            elif kind == "reg":
                code, _txt = _run(f'reg query "{what}"', timeout=30)
                still = code == 0
                got.append(f"注册表{'还在' if still else '清了'}：{what}")
            else:
                exe = what.split()[0]
                found = bool(shutil.which(exe)) or Path(exe).exists()
                if not found:
                    still = False
                else:
                    code, _txt = _run(what, timeout=60)
                    still = code == 0
                got.append(f"命令{'还能跑（没删干净）' if still else '跑不起来了（删干净了）'}：{what}")
            if still:
                left.append(ln)
        except Exception as e:                           # noqa: BLE001
            left.append(f"{ln}（验的时候出错：{type(e).__name__}: {e}）")
    if left:
        tail = f"\n（看过的：{'；'.join(got)}）" if got else ""
        return False, "卸后验收没通过，还有东西在：\n- " + "\n- ".join(left) + tail
    return True, "卸后验收通过：" + "；".join(got)


_ALIAS = {"hkcu": "hkey_current_user", "hklm": "hkey_local_machine",
          "hkcr": "hkey_classes_root", "hku": "hkey_users",
          "hkcc": "hkey_current_config"}


def _norm_key(k: str) -> str:
    """注册表根名的缩写统一成全名。

    `reg query` 吐出来的是 `HKEY_CURRENT_USER\\…`，而人（和模型）习惯写 `HKCU\\…`；
    真机上就因为这个，own 指了 `reg:HKCU\\…\\3.11`、查出来是 `HKEY_CURRENT_USER\\…\\3.11`，
    两边一个字符串都对不上，判成「别人的，不动」——自己的残留反而清不掉。
    """
    s = str(k or "").strip().rstrip("\\").lower()
    head, sep, rest = s.partition("\\")
    return (_ALIAS.get(head, head) + sep + rest) if sep else _ALIAS.get(head, head)


def in_scope(path: str, kind: str, own_items: list[str]) -> bool:
    """这个东西是不是「这次卸的那个软件」自己的。

    watch 是「顺手看一眼的范围」（父目录、父键），own 才是「这次归我管的范围」。
    两者必须分开：watch 给的是 `HKCU\\Software\\Python` 这种大家共用的父键，
    里面还躺着 3.12 / 3.13 那些活着的软件——它们的登记项也是「一条值都不指向
    现存文件」（版本号而已），拿「空壳」当唯一判据会把它们一起删掉。
    真机上就是这么把 3.12/3.13 的 InstalledFeatures 删了。

    所以清理范围只能由「这次卸的是谁」决定，不由「扫到了什么」决定。
    """
    p = str(path or "").strip().rstrip("\\")
    for it in own_items or []:
        k, _, w = str(it).partition(":")
        k, w = k.strip().lower(), w.strip().strip('"').rstrip("\\")
        if not w:
            continue
        if kind == "reg" and k == "reg":
            a, b = _norm_key(p), _norm_key(w)
            if a == b or a.startswith(b + "\\"):
                return True
        elif kind in ("dir", "file") and k == "file":
            try:
                a, b = Path(p).resolve(), Path(w).resolve()
            except Exception:                            # noqa: BLE001
                continue
            if a == b or b in a.parents:
                return True
    return False


def split_items(text: str) -> list[str]:
    """watch/verify 参数允许一行一条，也允许用分号连着写。"""
    items = []
    for ln in str(text or "").replace("；", ";").splitlines():
        for part in ln.split(";"):
            p = part.strip()
            if p:
                items.append(p)
    return items
