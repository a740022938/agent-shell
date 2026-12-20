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


def summary(rec: dict) -> str:
    """给人看的一句话：停在哪、已经干了几步。"""
    step = int(rec.get("step") or 0)
    of = int(rec.get("of") or 0)
    done = sum(1 for m in (rec.get("turn") or []) if m.get("role") == "tool")
    tail = f"停在 第 {step}/{of} 步" if of else f"停在第 {step} 步"
    return f"{tail}，已经跑完 {done} 个工具"
