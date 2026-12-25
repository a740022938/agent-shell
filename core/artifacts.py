"""把「工具说它产出了什么」变成界面上真看得见的东西。

两条路都汇到这里：

1. **参数里就写着目标路径**——`write_file` / `restore_file` / `download_file`。
   老路，见 `Agent.ARTIFACT_ARGS` 那张表。
2. **工具自己决定文件名**，只在回执里报一句——配音、音乐、视频超分、图片超清都是这样。
   新路，靠下面这个标记。

第 2 条为什么用标记，而不是让内核去猜「产物：」：

    工具箱那几个脚本的产物行前缀本来就乱（产物 / 成片 / 产出 / 输出），而且日志里
    会出现「输出：检测到 3 个边框」这种根本不是路径的行。猜=误报。
    server 是我们自己写的，让它多打一行专门的机器标记最省事，也零误报。

标记长这样，一行一个，出现在回执的任何位置：

    __ART__ ~/Desktop/已处理/配音-1217-1830.wav

这行**不回灌给模型**（`strip()` 负责剥），只是给界面看的。模型该知道的事
回执正文里已经说过了（产物：xxx + 用时 + 退出码），它不需要看见一个协议标记。
"""
import os
import subprocess
import sys
from pathlib import Path

MARK = "__ART__ "

IMAGE = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".tif", ".tiff"}
AUDIO = {".wav", ".mp3", ".m4a", ".flac", ".ogg", ".aac"}
VIDEO = {".mp4", ".mov", ".mkv", ".avi", ".webm"}


def kind_of(path) -> str:
    """界面上按这个分档：图出缩略、音出播放条、影出封面位、其余走老卡。"""
    ext = Path(str(path)).suffix.lower()
    if ext in IMAGE:
        return "image"
    if ext in AUDIO:
        return "audio"
    if ext in VIDEO:
        return "video"
    return "file"


def scan(text: str) -> list:
    """从回执里捞出标记过的路径（原样，不校验）。"""
    out = []
    for line in str(text or "").splitlines():
        s = line.strip()
        if not s.startswith(MARK.strip()):
            continue
        p = s[len(MARK.strip()):].strip().strip('"').strip("'").strip()
        if p and p not in out:
            out.append(p)
    return out


def strip(text: str) -> str:
    """把标记行从回执里删掉——回灌给模型的文本不该带协议噪音。"""
    keep = [ln for ln in str(text or "").splitlines()
            if not ln.strip().startswith(MARK.strip())]
    return "\n".join(keep).strip()


def pick(text: str) -> list:
    """捞出来并补全成卡片需要的字段。文件不在盘上就不给（点不开的卡是噪音）。

    这里**不做越界检查**（不套 tools.resolve）。理由：越界拦截是给模型读写文件用的，
    而这张卡只是「用系统程序打开它」——文件是工具自己刚写出来的，真实存在就够了。
    工具箱默认把成品丢在「桌面\\已处理」，那个目录本来就不在可访问目录里，
    套了 resolve 等于多媒体产物一张卡都出不来。
    """
    out, seen = [], set()
    for raw in scan(text):
        try:
            p = Path(raw)
            if not p.is_file():
                continue
            key = str(p)
            if key in seen:
                continue
            seen.add(key)
            out.append({"path": key, "name": p.name,
                        "size": p.stat().st_size, "kind": kind_of(p)})
        except OSError:
            continue
    return out


# ---------- 会话私有产物目录（第八十刀） ----------
#
# 为什么要「一个会话一个文件夹」：删会话要能连带把这一场生成的东西真删掉
# （用户口径：「删除那就真删除了，除非提前保存」）。要做到这件事，
# 「哪些文件属于这场对话」必须天生确定——靠路径判是最省事也最不会错的，
# 而把产物混在 D:\agent-work 里，就永远分不清哪个是用户自己的。
#
# 老文件一个都不搬家：只影响「以后新写的默认落到这儿」。

ROOT_NAME = "artifacts"


def dir_of(session_id: str, create: bool = False) -> Path:
    """这个会话的产物目录。不建目录也能算出来（提示词里要提前告诉模型）。"""
    from core import config

    sid = str(session_id or "").strip() or "_"
    d = Path(config.DATA_DIR) / ROOT_NAME / sid
    if create:
        d.mkdir(parents=True, exist_ok=True)
    return d


def of_session(messages) -> list:
    """会话里记过的产物路径（按出现顺序去重；不校验是否还在盘上）。"""
    out = []
    for m in messages or []:
        ui = m.get("ui") or {}
        for a in (ui.get("arts") or []):
            p = str((a or {}).get("path") or "").strip()
            if p and p not in out:
                out.append(p)
    return out


def inside(folder, paths) -> list:
    """只留下真在 folder 里、还存在的文件。

    删会话**不**照路径表删，只认目录（见 drop_dir）；这条边界留给「要不要显示某个记过的产物」用。
    """
    try:
        root = Path(folder).resolve()
    except OSError:
        return []
    keep = []
    for p in paths or []:
        try:
            f = Path(str(p)).resolve()
            f.relative_to(root)            # 不在里面就抛 ValueError
        except (ValueError, OSError):
            continue
        if f.is_file():
            keep.append(str(f))
    return keep


def size_of(folder) -> tuple:
    """(文件数, 总字节)，给删除确认弹窗报数用。目录不存在给 (0, 0)。"""
    n = total = 0
    d = Path(folder)
    if not d.is_dir():
        return 0, 0
    for p in d.rglob("*"):
        try:
            if p.is_file():
                n += 1
                total += p.stat().st_size
        except OSError:
            continue
    return n, total


def drop_dir(folder) -> int:
    """删掉这个产物目录，返回删了几个文件。删不动就算了（占用中的文件常见）。"""
    import shutil

    d = Path(folder)
    if not d.is_dir():
        return 0
    n = sum(1 for p in d.rglob("*") if p.is_file())
    shutil.rmtree(d, ignore_errors=True)
    return n


# ---------- 交给系统打开 ----------

# 单独抽出来是为了测试能换掉——os.startfile 只有 Windows 有，换掉就不用真弹窗口
_startfile = getattr(os, "startfile", None)
_popen = subprocess.Popen


def open_file(path) -> tuple[bool, str]:
    """把文件交给系统默认程序打开。返回 (成功, 说明)。

    两条通道兜底：优先 os.startfile（Win32 ShellExecute 直唤关联，不走 Qt 服务层，
    在 pythonw 上下文里比 QDesktopServices 稳）；起不来再退 explorer / xdg-open / open
    直接传路径。路径空、文件不在盘上先前置拦下，不瞎喊系统。交出去就撒手，不等它起没起来。
    """
    p = str(path or "").strip().strip('"').strip("'")
    if not p:
        return False, "没给文件路径"
    if not os.path.isfile(p):
        return False, f"找不到：{p}"

    last = ""
    try:
        if _startfile is not None:
            _startfile(p)
            return True, "已交给系统打开"
    except OSError as e:
        last = f"{e.__class__.__name__}: {e}"

    # startfile 不可用或起不来，退命令行通道（explorer 退出码恒为 1，不看 code）
    try:
        if os.name == "nt":
            _popen(["explorer.exe", p])
        elif sys.platform == "darwin":
            _popen(["open", p])
        else:
            _popen(["xdg-open", p])
        return True, "已交给系统打开"
    except OSError as e:
        reason = f"{last}; " if last else ""
        return False, f"起不来：{reason}{e.__class__.__name__}: {e}"
