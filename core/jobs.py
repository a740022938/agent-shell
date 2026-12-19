"""后台任务：到点跑流程 / 盯住窗口画面。

两条腿，一个线程：
  flow   到点跑一份存好的流程（daily 每天几点 / every 每几秒 / once 某一次）
  watch  盯着某个窗口的画面，**变了**或者**安静下来了**就通知

「等编译结束」用 settle：画面连续几分钟没变，说明跑完了。
「盯盘」「等下载完」用 change：画面一变就叫，叫完自动停，不会一直骚扰。

任务存 `data/jobs.json`，人可以直接改。跑完通过回调交回界面，界面上插一条提示。

**为什么 watch 不激活窗口**：后台定时去抢前台，用户正在打字会被打断。
所以直接按窗口矩形截图，代价是窗口不能被别的窗口完全挡住——这一点在说明里写清。
"""
from __future__ import annotations

import json
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

from . import desktop, flows, logging as logmod

ROOT = Path(__file__).resolve().parents[1]
FILE = ROOT / "data" / "jobs.json"

TICK = 1.0                 # 每秒看一次表
MIN_GAP = 5                # 再急也别快过 5 秒，不然截图都来不及
SIG = 128                  # 画面缩成 128×128 灰度再比
PIX_TOL = 10               # 单个像素灰度差超过 10 才算变了
SAME_RATIO = 0.002         # 变了的像素超过 0.2% 才算「画面变了」
TEXT_KEEP = 600            # 结果只留这么多字给界面看

_lock = threading.Lock()


# ------------------------------------------------------------------ 存取

def load() -> list[dict]:
    if not FILE.exists():
        return []
    try:
        data = json.loads(FILE.read_text(encoding="utf-8"))
    except Exception:                                    # noqa: BLE001
        return []
    return data if isinstance(data, list) else []


def save_all(items: list[dict]) -> None:
    with _lock:
        FILE.parent.mkdir(parents=True, exist_ok=True)
        FILE.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")


def add(kind: str, **kw) -> dict:
    """加一条任务，next_ts 立刻算好。"""
    if kind not in ("flow", "watch"):
        raise ValueError(f"不认识的任务类型 {kind}，只有 flow / watch")
    items = load()
    n = 1
    while any(j.get("id") == f"j{n}" for j in items):
        n += 1
    job = {"id": f"j{n}", "kind": kind, "enabled": True, "created": time.time()}
    job.update(kw)
    if kind == "flow":
        if not str(job.get("flow") or "").strip():
            raise ValueError("flow 任务要给 flow（流程名）")
        job.setdefault("when", {"type": "once", "ts": time.time() + 30})
    else:
        if not str(job.get("window") or "").strip():
            raise ValueError("watch 任务要给 window（窗口标题关键词）")
        job.setdefault("mode", "change")
        job.setdefault("interval", 2)
        job.setdefault("settle", 3)
    job["next_ts"] = next_time(job.get("when") if kind == "flow" else
                               {"type": "every", "seconds": job.get("interval", 2)},
                               time.time()) or (time.time() + MIN_GAP)
    items.append(job)
    save_all(items)
    return job


def remove(job_id: str) -> bool:
    items = load()
    keep = [j for j in items if j.get("id") != job_id]
    if len(keep) == len(items):
        return False
    save_all(keep)
    return True


def set_enabled(job_id: str, on: bool) -> bool:
    items = load()
    hit = False
    for j in items:
        if j.get("id") == job_id:
            j["enabled"] = bool(on)
            j["next_ts"] = time.time() + MIN_GAP if on else 0
            hit = True
    if hit:
        save_all(items)
    return hit


def next_time(when: dict, now: float) -> float:
    """下一次该跑的时刻（秒）。算不出来返回 0。"""
    when = when or {}
    t = str(when.get("type") or "")
    if t == "every":
        return now + max(MIN_GAP, float(when.get("seconds") or 60))
    if t == "daily":
        try:
            hh, mm = [int(x) for x in str(when.get("at") or "09:00").split(":")[:2]]
        except Exception:                                # noqa: BLE001
            hh, mm = 9, 0
        hh, mm = max(0, min(23, hh)), max(0, min(59, mm))
        d = datetime.fromtimestamp(now).replace(hour=hh, minute=mm, second=0, microsecond=0)
        if d.timestamp() <= now + 1:
            d += timedelta(days=1)
        return d.timestamp()
    if t == "once":
        return float(when.get("ts") or 0)
    return 0


def describe(job: dict) -> str:
    """给界面/模型看的一行说明。"""
    kind = job.get("kind")
    if kind == "flow":
        w = job.get("when") or {}
        t = str(w.get("type") or "")
        if t == "every":
            every = int(w.get("seconds") or 0)
            when = f"每 {every} 秒" if every < 120 else f"每 {every // 60} 分钟"
        elif t == "daily":
            when = f"每天 {w.get('at')}"
        elif t == "once":
            when = "一次 @" + datetime.fromtimestamp(float(w.get("ts") or 0)).strftime("%m-%d %H:%M")
        else:
            when = "时间没设对"
        return f"{when} 跑流程「{job.get('flow')}」"
    mode = "变了就叫" if job.get("mode") == "change" else f"连续 {job.get('settle')} 次不变就叫"
    return f"盯「{job.get('window')}」{mode}（每 {job.get('interval')} 秒看一眼）"


# ------------------------------------------------------------------ 画面比较

def signature(im, size: int = SIG) -> list:
    """把画面压成 size×size 灰度指纹。

    为什么不用 dHash：dHash 看的是「大体布局」，记事本里多打一行小字，
    布局一点没变——它压根看不见。实测就是「我明明改了画面，后台说没变」。
    逐像素比灰度对「一小块区域出现内容」敏感得多，又不至于被抗锯齿抖动带跑。
    """
    from PIL import Image

    g = im.convert("L").resize((size, size), Image.LANCZOS)
    return list(g.getdata())


def changed_ratio(prev: list, cur: list, tol: int = PIX_TOL) -> float:
    """两张指纹里「明显不同的像素」占多少（0~1）。"""
    if not prev or len(prev) != len(cur):
        return 1.0
    hit = 0
    for a, b in zip(prev, cur):
        if abs(int(a) - int(b)) > tol:
            hit += 1
    return hit / len(cur)


def grab_window(title: str):
    """按窗口矩形截图，不激活（后台抢前台会打断用户）。"""
    d = desktop.find_window(title)
    if not d:
        raise LookupError(f"找不到窗口「{title}」")
    x, y, w, h = desktop._rect(d["hwnd"])
    if w < 40 or h < 30:
        raise LookupError(f"「{d['title']}」太小或最小化了（{w}×{h}）")
    vx, vy, vw, vh = desktop.virtual_screen()
    x1, y1 = max(x, vx), max(y, vy)
    x2, y2 = min(x + w, vx + vw), min(y + h, vy + vh)
    if x2 - x1 < 40 or y2 - y1 < 30:
        raise LookupError(f"「{d['title']}」基本在屏幕外，截不到")
    im, _ox, _oy = desktop.grab((x1, y1, x2 - x1, y2 - y1))
    return im, d["title"]


# ------------------------------------------------------------------ 跑表的线程

class Scheduler:
    """一个后台线程，每秒扫一遍表。on_event(kind, title, text) 交回界面。

    kind: "flow"（流程跑完）/ "watch"（盯的东西有结论）/ "fail"（跑错了）
    """

    def __init__(self, on_event=None):
        self._cb = on_event
        self._stop = threading.Event()
        self._thread = None
        self._state: dict[str, dict] = {}      # job id → {hash, same}

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="jobs", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _emit(self, kind: str, title: str, text: str) -> None:
        try:
            if self._cb:
                self._cb(kind, title, text)
        except Exception:                                # noqa: BLE001
            pass

    def _loop(self) -> None:
        while not self._stop.wait(TICK):
            try:
                self.tick()
            except Exception as e:                       # noqa: BLE001
                logmod.log(f"后台任务出错：{type(e).__name__}: {e}")

    def tick(self) -> None:
        items = load()
        if not items:
            return
        now = time.time()
        dirty = False
        for j in items:
            if not j.get("enabled"):
                continue
            nxt = float(j.get("next_ts") or 0)
            if nxt and now < nxt - 0.2:
                continue
            if j.get("kind") == "flow":
                dirty |= self._run_flow(j, now)
            elif j.get("kind") == "watch":
                dirty |= self._watch(j, now)
        if dirty:
            # temp 的任务（面板上点「跑一次」排的）跑完就不留痕，
            # 不然点十次就攒十条「停 · 成」的残行，还得手删
            keep = [j for j in items if not j.get("_gone")]
            for j in keep:
                j.pop("_gone", None)
            save_all(keep)

    def _run_flow(self, j: dict, now: float) -> bool:
        name = j.get("flow") or ""
        title = j.get("title") or f"流程「{name}」"
        try:
            out = flows.run(name, j.get("vars") or {})
            ok = "✗" not in out
        except Exception as e:                           # noqa: BLE001
            out = f"{type(e).__name__}: {e}"
            ok = False
        j["last"] = {"ts": now, "ok": ok, "text": out[:TEXT_KEEP]}
        when = j.get("when") or {}
        if j.get("temp"):
            j["_gone"] = True          # 面板上点的一次，跑完就别留行
        elif str(when.get("type") or "") == "once":
            j["enabled"] = False       # 定时的一次性任务留着，方便回看结果
        j["next_ts"] = next_time(when, now) if j.get("enabled") else 0
        logmod.log(f"定时流程「{name}」{'OK' if ok else 'FAIL'}")
        self._emit("flow" if ok else "fail", title, out)
        return True

    def _watch(self, j: dict, now: float) -> bool:
        jid = j.get("id") or ""
        title = j.get("title") or f"盯「{j.get('window')}」"
        interval = max(MIN_GAP, float(j.get("interval") or 2))
        j["next_ts"] = now + interval

        try:
            im, real = grab_window(j.get("window") or "")
            sig = signature(im)
        except Exception as e:                           # noqa: BLE001
            # 窗口没了也值得说一句——「等它关掉」本身就是一种等法
            miss = int(j.get("missing") or 0) + 1
            j["missing"] = miss
            if miss >= 3 and j.get("enabled"):
                j["enabled"] = False
                j["next_ts"] = 0
                self._emit("watch", title, f"窗口「{j.get('window')}」不在了（{e}），盯梢停了。")
            return True

        j["missing"] = 0
        st = self._state.setdefault(jid, {"sig": None, "same": 0})
        prev = st.get("sig")
        st["sig"] = sig
        if prev is None:
            st["same"] = 1
            return True

        ratio = changed_ratio(prev, sig)
        changed = ratio >= SAME_RATIO
        st["same"] = 0 if changed else st["same"] + 1

        if j.get("mode") == "change":
            if changed:
                j["enabled"] = False
                j["next_ts"] = 0
                self._emit("watch", title,
                           f"「{real}」的画面变了（{ratio * 100:.1f}% 的像素不一样了）。盯梢到此结束。")
                return True
        else:                                            # settle
            need = max(2, int(j.get("settle") or 3))
            if st["same"] >= need:
                j["enabled"] = False
                j["next_ts"] = 0
                self._emit("watch", title,
                           f"「{real}」已经连续 {st['same']} 次没变化，应该跑完了。")
                return True
        return True
