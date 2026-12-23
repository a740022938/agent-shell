"""断点续跑：把一轮任务走到哪了写到盘上，进程没了还能接着走。

为什么非得有这个：8B 跑一道活要几十秒到几分钟，中途关窗、断电、
接口抖一下，这一轮就白跑。而"从头再跑一遍"对 `run_shell` 这类有副作用的
工具是危险的（删了两次、发了两遍、装了两回）。

所以这里记的不是"重来"，是"接着走"：
已经执行完的工具结果原样留在账上，恢复时直接当既有事实，
**绝不重放**。模型下一步看到的上下文和它断气前一模一样。

存法：`data/runs/<session_id>.json`，每次落盘都是临时文件 + os.replace
（原子替换，断电不会留下半截 JSON）。正常收工就删掉。
"""
import json
import os
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DIR = ROOT / "data" / "runs"

# 同一轮最多自动接几次。接不动的原因往往是模型本身卡死，
# 无限自动续只会把电费烧在一个坏循环上。
MAX_AUTO = 3


def _path(session_id: str) -> Path:
    safe = "".join(c for c in str(session_id) if c.isalnum() or c in "-_")
    return DIR / f"{safe}.json"


def save(session_id: str, rec: dict) -> None:
    """原子落盘。写失败不抛：记进度是保险，不该反过来把任务弄挂。"""
    try:
        DIR.mkdir(parents=True, exist_ok=True)
        p = _path(session_id)
        tmp = p.with_suffix(".tmp")
        rec = dict(rec)
        rec["session"] = session_id
        rec["updated"] = time.time()
        tmp.write_text(json.dumps(rec, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, p)          # 同盘替换，不会出现半个文件
    except Exception as e:
        print(f"[journal] 落盘失败：{e}")


def load(session_id: str) -> dict:
    try:
        p = _path(session_id)
        if not p.exists():
            return {}
        return json.loads(p.read_text(encoding="utf-8")) or {}
    except Exception as e:
        print(f"[journal] 读不出来（当成没有）：{e}")
        return {}


def clear(session_id: str) -> None:
    try:
        _path(session_id).unlink(missing_ok=True)
    except Exception:
        pass


def usable(rec: dict, session) -> bool:
    """这份进度还对得上这个会话吗。

    三种情况算作废：
    - 空的 / 没有工具往返（等于没开跑）
    - 会话又长长了（那一轮其实答完了，或者用户已经问了新的）
    - 那条 user 已经不是最后一条了（用户改了、重试了、删了）
    作废就删，别拿旧账去套新问题——串线的危害比不续大得多。
    """
    if not rec:
        return False
    turn = rec.get("turn") or []
    if not turn:
        return False
    try:
        # 和 agent._save 同一个口径：只数真正发言的，note 不算。
        # 数全部的话，中途落一条 note（比如模型调用出错那句）就让这份账作废，
        # 明明还能接着走的一轮被白白扔掉。
        n = len([m for m in session.messages if m.get("role") != "note"])
        if int(rec.get("answered", -1)) != n:
            return False
    except Exception:
        return False
    msgs = session.messages
    # 末尾可能挂着 note（自检证据、上一轮"接上断点"的提示），它们不是对话内容，
    # 跳过它们去看最后一条真正的发言
    tail = [m for m in msgs if m.get("role") != "note"]
    if not tail or tail[-1].get("role") != "user":
        return False
    want = (rec.get("user_text") or "").strip()
    have = (tail[-1].get("content") or "").strip()
    return want == have


# 走满不销账：这一轮是"跑到步数上限"，不是做完了。用户回一句「继续」才是接着走。
# 单独认这几个词，是因为"待续"这张账只能配一句话——用户换了话题还往上塞，
# 比不接更糟（把上一轮的接点硬套到新问题上，等于凭空给它编了个前情）。
OPEN_WORDS = ("继续", "接着", "往下", "再来", "接上", "续上", "接着做", "继续做",
              "往下走", "再做", "go on", "continue")


def load_open(session_id: str) -> dict:
    """读"跑满待续"的那张账；没有就回空。"""
    rec = load(session_id)
    return rec if rec.get("open") else {}


def usable_open(rec: dict, session) -> bool:
    """这张"待续"的账还认不认这个会话。

    只认两种情况：
    - **用户还没说话**（条数没变）：窗口重开、点了重试，接点照样有效；
    - **用户说的是「继续 / 接着 / 往下」这类短句**（条数正好 +1，最后一条是 user）。
    第三条路一律作废：用户换了话题，说明那一轮在他心里已经翻篇了；
    这时候把"上一轮停在第 12 步"塞进新问题，就是给它编造一个不存在的前情。
    """
    if not rec or not rec.get("open"):
        return False
    if not rec.get("wrap") and not rec.get("artifacts"):
        return False
    try:
        msgs = [m for m in session.messages if m.get("role") != "note"]
        want = int(rec.get("answered") or -1)
        if want < 0:
            return False
        if len(msgs) == want:
            return True
        if len(msgs) != want + 1:
            return False
        last = msgs[-1]
        if last.get("role") != "user":
            return False
        got = (last.get("content") or "").strip()
        if len(got) > 24:                 # 一句话都说不完，那不是"继续"
            return False
        flat = got.replace(" ", "").replace("，", "").replace(",", "")
        return any(w in flat for w in OPEN_WORDS)
    except Exception:
        return False


def open_brief(rec: dict) -> str:
    """给人和模型看的一行：停在第几步、落了几个文件。"""
    step = int(rec.get("step") or 0)
    of = int(rec.get("of") or 0)
    arts = rec.get("artifacts") or []
    where = f"第 {step}/{of} 步" if of else f"第 {step} 步"
    return f"上一轮跑到{where}" + (f"，落了 {len(arts)} 个文件" if arts else "")


def face_brief(rec: dict) -> str:
    """工作面短摘要：工作目录 / 阻塞问题 / 临时结论各一行（老账缺字段按空兜底）。

    只回短摘要、路径与状态，不塞完整工具输出；恢复时随断点提示进上下文。
    """
    lines = []
    cwd = (rec.get("cwd") or "").strip()
    if cwd:
        lines.append(f"工作目录：{cwd}")
    blockers = rec.get("blockers") or []
    for b in blockers:
        if isinstance(b, dict):
            name = b.get("name") or ""
            out = (b.get("out") or "").strip().replace("\n", " ")
            if out:
                lines.append(f"阻塞：{name} —— {out}")
            elif name:
                lines.append(f"阻塞：{name}")
    scratch = (rec.get("scratch") or "").strip()
    if scratch:
        lines.append(f"临时结论：{scratch}")
    return "；".join(lines)


def summary(rec: dict) -> str:
    """给人看的一句话：停在哪、已经干了几步。"""
    step = int(rec.get("step") or 0)
    of = int(rec.get("of") or 0)
    done = sum(1 for m in (rec.get("turn") or []) if m.get("role") == "tool")
    tail = f"停在 第 {step}/{of} 步" if of else f"停在第 {step} 步"
    return f"{tail}，已经跑完 {done} 个工具"
