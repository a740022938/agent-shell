"""桌面操作流程：把一次成功的操作存下来，下次一句话重放。

**为什么不录绝对坐标**：窗口一挪、一缩放、换个分辨率，绝对坐标就全废。
所以每个点击记成「哪个窗口 + 窗口内偏移 (dx,dy)」——回放时重新找窗口、取它
现在的位置，坐标现算。窗口从左边挪到右边、从 1080p 换到 4K，都还点得准。

**为什么存 JSON 而不是 Python 代码**：JSON 步骤表能看、能改、能转发；
坏了只坏在某一步，报错能指到第几步，不会整段跑飞。

流程文件在 `data/flows/<名字>.json`，人可以直接改。
"""
from __future__ import annotations

import json
import os
import re
import tempfile
import time
from pathlib import Path

from . import attach, desktop, logging as logmod, ocr

ROOT = Path(__file__).resolve().parents[1]
DIR = ROOT / "data" / "flows"

MAX_STEPS = 80
DEFAULT_WAIT = 0.18
LABEL_MAX = 20            # 记下来的目标文字最多留这么长

# 能用的动作。加了新的要同时改这里和 _one()
ACTIONS = {
    "focus", "click", "double", "right", "middle", "move", "drag", "scroll",
    "click_text", "click_ui", "expect_ui", "type_ui", "expect_value",
    "type", "key", "clip_write",
    "clip_read", "expect_clip", "expect_window", "wait", "shell", "shot", "note",
}
_MOUSE = {"click", "double", "right", "middle", "move", "drag", "scroll"}
_AIMED = {"click", "double", "right"}    # 这几下会「瞄准」某个东西，点前要核对 label
# 这些步骤点空了可以靠「当初点的是什么字」找回来
BY_LABEL = {"click", "double", "right", "click_text"}
TEXT_ACTIONS = {"type", "clip_write", "expect_clip"}

BAD_CHARS = re.compile(r'[\\/:*?"<>|\s]+')


class StepFail(Exception):
    """某一步没成——带着人话说明，执行器会停在这步并报出位置。"""


# ------------------------------------------------------------------ 存取

def _path(name: str) -> Path:
    safe = BAD_CHARS.sub("_", str(name or "").strip())
    if not safe:
        raise ValueError("流程名不能为空")
    return DIR / f"{safe[:60]}.json"


def save(name: str, steps: list, note: str = "") -> Path:
    """存一份流程。steps 会先过一遍校验，写坏的不让落盘。"""
    clean = _validate(steps)
    p = _path(name)
    DIR.mkdir(parents=True, exist_ok=True)
    data = {"name": str(name).strip(), "note": (note or "").strip(),
            "saved": time.strftime("%Y-%m-%d %H:%M"), "steps": clean}
    p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return p


def load(name: str) -> dict | None:
    p = _path(name)
    if not p.exists():
        return None
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except Exception:                                   # noqa: BLE001
        return None
    if not isinstance(data, dict):
        return None
    data["steps"] = _validate(data.get("steps") or [])
    data["_file"] = str(p)
    return data


def list_flows() -> list[dict]:
    if not DIR.is_dir():
        return []
    out = []
    for p in sorted(DIR.glob("*.json")):
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except Exception:                                # noqa: BLE001
            continue
        if isinstance(d, dict):
            out.append({"name": d.get("name") or p.stem, "note": d.get("note") or "",
                        "steps": len(d.get("steps") or []), "saved": d.get("saved") or "",
                        "file": p.name})
    return out


def delete(name: str) -> bool:
    p = _path(name)
    if p.exists():
        p.unlink()
        return True
    return False


def _validate(steps) -> list:
    if not isinstance(steps, list):
        raise ValueError("steps 得是一个列表")
    if len(steps) > MAX_STEPS:
        raise ValueError(f"步骤太多了（{len(steps)} 步，最多 {MAX_STEPS}）")
    out = []
    for i, st in enumerate(steps, 1):
        if not isinstance(st, dict):
            raise ValueError(f"第 {i} 步不是对象")
        do = str(st.get("do") or "").strip().lower()
        if do not in ACTIONS:
            raise ValueError(f"第 {i} 步的 do「{do}」不认识，可用："
                             + " / ".join(sorted(ACTIONS)))
        item = dict(st)
        item["do"] = do
        if do in _MOUSE:
            has_rel = "window" in item and ("dx" in item or "dy" in item)
            has_abs = "x" in item and "y" in item
            if not (has_rel or has_abs):
                raise ValueError(f"第 {i} 步 {do} 得给 window+dx+dy（相对窗口）"
                                 "或者 x+y（绝对坐标）")
        if do in ("focus", "expect_window") and not str(item.get("window") or "").strip():
            raise ValueError(f"第 {i} 步 {do} 要给 window")
        if do == "click_text" and not str(item.get("text") or "").strip():
            raise ValueError(f"第 {i} 步 click_text 要给 text（窗口里那段字）")
        if do == "click_ui":
            if not str(item.get("window") or "").strip():
                raise ValueError(f"第 {i} 步 click_ui 要给 window")
            if not str(item.get("name") or "").strip():
                raise ValueError(f"第 {i} 步 click_ui 要给 name（控件名）")
        if do == "expect_ui":
            if not str(item.get("window") or "").strip():
                raise ValueError(f"第 {i} 步 expect_ui 要给 window")
            if not str(item.get("contains") or item.get("name") or "").strip():
                raise ValueError(f"第 {i} 步 expect_ui 要给 contains（要出现的字）")
        if do == "type_ui":
            if not str(item.get("window") or "").strip():
                raise ValueError(f"第 {i} 步 type_ui 要给 window")
            if "text" not in item:
                raise ValueError(f"第 {i} 步 type_ui 要给 text"
                                 "（要填的内容；想清空就给空字符串）")
            # name 可以不写：不给就往窗口里第一个输入框填
        if do == "expect_value":
            if not str(item.get("window") or "").strip():
                raise ValueError(f"第 {i} 步 expect_value 要给 window")
            if not str(item.get("contains") or item.get("equals") or "").strip():
                raise ValueError(f"第 {i} 步 expect_value 要给 contains 或 equals")
        out.append(item)
    return out


# ------------------------------------------------------------------ 按文字定位
#
# 位置（dx,dy）会随窗口大小、界面改版、多一栏工具栏而偏掉。字不会。
# 所以每个鼠标步骤尽量带一个 label（当初点的是什么字），点空了就拿它重新找。

def _window_boxes(window: str):
    """把窗口画面认一遍字 → (每行文字+窗口内位置, 窗口左上角屏幕坐标)。"""
    d = desktop.find_window(window)
    if not d:
        return [], (0, 0)
    x, y, w, h = desktop._rect(d["hwnd"])
    if w < 16 or h < 16:
        return [], (x, y)
    im, _ox, _oy = desktop.grab((x, y, w, h))
    fd, name = tempfile.mkstemp(suffix=".png", prefix="look-")
    os.close(fd)
    tmp = Path(name)
    try:
        im.save(tmp, "PNG")
        return ocr.ocr_boxes(tmp), (x, y)
    except Exception:                                    # noqa: BLE001
        return [], (x, y)
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass


def _text_hits(window: str, needle: str) -> list[tuple[int, int]]:
    """窗口里这段字在哪（屏幕坐标，取每行中心）。找不到就是空列表。"""
    want = str(needle or "").replace(" ", "").strip()
    if not want:
        return []
    boxes, (wx, wy) = _window_boxes(str(window or ""))
    hits = []
    for b in boxes:
        t = str(b.get("text") or "").replace(" ", "").strip()
        if not t:
            continue
        # 双向包含：存的是整行「保存(S)」，要找的可能是「保存」；反过来也一样
        if want in t or (len(t) >= 2 and t in want):
            hits.append((wx + int(b["x"]) + int(b["w"]) // 2,
                         wy + int(b["y"]) + int(b["h"]) // 2))
    return hits


def _try_heal(do: str, st: dict, vars: dict):
    """点空了——按当初记下的文字重新找一遍，找到就补点一次。

    救回来返回 (一句说明, 新点的屏幕坐标)；救不回来返回 None（让调用方照常报错）。
    """
    if do not in BY_LABEL:
        return None
    win = st.get("window")
    if not win:
        return None
    try:
        label = render(st.get("label") or st.get("text") or "", vars)
    except StepFail:
        return None
    hits = _text_hits(str(win), label)
    if not hits:
        return None
    ax, ay = hits[0]
    # 救命也得看路：补点必须落在同一个窗口里。
    # 认字和动手之间隔了几百毫秒，窗口可能已经被挪走或缩了——
    # 那时候照着旧画面算出来的点会落到别的程序上，等于换了个地方乱点。
    d = desktop.find_window(str(win))
    if d:
        rx, ry, rw, rh = desktop._rect(d["hwnd"])
        if not (rx <= ax <= rx + rw and ry <= ay <= ry + rh):
            return None
    try:
        ok = desktop.click(ax, ay, button="right" if do == "right" else "left",
                           times=2 if do == "double" else 1)
    except Exception:                                    # noqa: BLE001
        return None
    if not ok:
        return None
    return f"按「{label}」重新找到了，补点在 @({ax},{ay})", (ax, ay)


def _remember_point(st: dict, pt: tuple[int, int]) -> bool:
    """把自愈找回来的位置记进这一步：下次直接点对，不必再找一遍。"""
    win = st.get("window")
    if not win:
        return False
    d = desktop.find_window(str(win))
    if not d:
        return False
    x, y, _w, _h = desktop._rect(d["hwnd"])
    st["dx"], st["dy"] = int(pt[0]) - x, int(pt[1]) - y
    return True


def _crime_scene() -> str:
    """失败现场：截一张全屏存进附件仓库，报告里直接带图。"""
    try:
        im, _ox, _oy = desktop.grab()
        import io
        buf = io.BytesIO()
        im.save(buf, "PNG")
        aid = attach.save_bytes(buf.getvalue(), ".png")
        return f"[[attach:att://{aid}]]"
    except Exception:                                    # noqa: BLE001
        return ""


_CJK_SPACE = re.compile(r"(?<=[\u4e00-\u9fff])[ \t]+(?=[\u4e00-\u9fff])")


def _clean(text: str) -> str:
    """OCR 爱把中文按词切开（「目 标 按 钮」），存 label 前把汉字间的空格收掉。

    英文词之间不能动——"Save File" 收成 "SaveFile" 就找不回来了。
    """
    return _CJK_SPACE.sub("", str(text or "")).strip()


def enrich_labels(steps: list) -> int:
    """给鼠标步骤补上「这点的是什么字」。存流程时调一次，返回补了几处。

    代价是每步一次截图 + 认字（约 0.4 秒），所以只在存的时候做：
    存流程是一次性动作，回放要快。
    """
    n = 0
    for st in steps:
        if not isinstance(st, dict):
            continue
        if st.get("do") not in BY_LABEL or st.get("label") or "window" not in st:
            continue
        win = str(st.get("window") or "")
        if not win.strip() or "{{" in win:               # 带变量的认不出，跳过
            continue
        boxes, _origin = _window_boxes(win)
        if not boxes:
            continue
        dx, dy = int(st.get("dx") or 0), int(st.get("dy") or 0)
        best = None
        for b in boxes:
            inside = (b["x"] <= dx <= b["x"] + b["w"]
                      and b["y"] <= dy <= b["y"] + b["h"])
            if inside and (best is None or b["w"] * b["h"] < best["w"] * best["h"]):
                best = b                                   # 取最小的那个：越具体越准
        if best and str(best.get("text") or "").strip():
            st["label"] = _clean(best["text"])[:LABEL_MAX]
            n += 1
    return n


# ------------------------------------------------------------------ 捕获

_recent: list[dict] = []          # 最近做过的桌面动作，供「干完顺手存」用
NOTE_TTL = 1800                   # 半小时前的动作不再算「刚才这一轮」，免得串到上一个任务


def note(**kw) -> None:
    """记下一步。由桌面工具在**执行成功后**调用。"""
    if len(_recent) >= MAX_STEPS:
        _recent.pop(0)
    item = dict(kw)
    item["_ts"] = time.time()
    _recent.append(item)


def clear_notes() -> None:
    _recent.clear()


def captured() -> list[dict]:
    """把捕获到的动作变成可存的步骤表（绝对坐标就地转成窗口内偏移）。"""
    now = time.time()
    fresh = [n for n in _recent if now - float(n.get("_ts") or 0) <= NOTE_TTL]
    steps = []
    for n in fresh:
        n = {k: v for k, v in n.items() if not k.startswith("_")}
        do = n.get("do")
        if do in _MOUSE:
            x, y = int(n.get("x") or 0), int(n.get("y") or 0)
            anchor = _anchor(x, y)
            if anchor:
                steps.append({**{k: v for k, v in n.items() if k not in ("x", "y")},
                              "window": anchor[0],
                              "dx": x - anchor[1][0], "dy": y - anchor[1][1]})
            else:
                steps.append(dict(n))
        else:
            steps.append(dict(n))
    return steps


def _anchor(x: int, y: int):
    """这点落在哪个窗口上？返回 (标题关键词, (窗口左上角x, 左上角y))。"""
    try:
        hwnd = desktop.window_at(x, y)
        if not hwnd:
            return None
        title = desktop.title_of(hwnd)
        if not title:
            return None
        rx, ry, rw, rh = desktop._rect(hwnd)
        return title[:24], (rx, ry)
    except Exception:                                    # noqa: BLE001
        return None


# ------------------------------------------------------------------ 执行

_VAR = re.compile(r"\{\{\s*([^{}]+?)\s*\}\}")


def render(text: str, vars: dict) -> str:
    """把 {{变量}} 换成实际值；缺变量就明说缺哪个，不静默留空。"""
    text = str(text or "")

    def rep(m):
        key = m.group(1)
        if key not in (vars or {}):
            raise StepFail(f"流程要变量「{key}」，但没给值")
        return str(vars[key])

    return _VAR.sub(rep, text)


def run(name: str, vars: dict = None) -> str:
    """按步骤表走一遍，返回逐步报告。哪步失败就停在哪，后面不硬跑。"""
    flow = load(name)
    if not flow:
        names = "、".join(f["name"] for f in list_flows()) or "（一个都还没有）"
        return f"没有叫「{name}」的流程。现有的：{names}"
    steps = flow["steps"]
    if not steps:
        return f"流程「{name}」是空的。"

    vars = vars or {}
    lines = [f"[流程「{flow['name']}」共 {len(steps)} 步]"]
    t_all = time.time()
    fixed = 0
    for i, st in enumerate(steps, 1):
        do = st["do"]
        t0 = time.time()
        try:
            detail = _one(do, st, vars)
        except StepFail as e:
            # 先别急着报错：位置偏了不等于做不了，按当初点的是什么字再找一遍
            got = _try_heal(do, st, vars)
            if got:
                say, pt = got
                # 先按老坐标说清「原来是哪儿没成」，再把坐标改成新的——
                # 顺序反了的话，报告会显示新坐标却说「原来那个位置没成」，自相矛盾
                head = f"{i}. ↻ {_label(do, st, vars)} — 原来那个位置没成（{e}），{say}"
                if st.get("window") and _remember_point(st, pt):
                    fixed += 1
                lines.append(head)
                time.sleep(float(st.get("wait") if st.get("wait") is not None
                                 else DEFAULT_WAIT))
                continue
            lines.append(f"{i}. ✗ {_label(do, st, vars)} — {e}")
            scene = _crime_scene()
            if scene:
                lines.append(f"   现场图（失败时的样子）：{scene}")
            rest = len(steps) - i
            if rest:
                lines.append(f"停在这步，后面 {rest} 步没做。")
            return "\n".join(lines)
        except Exception as e:                           # noqa: BLE001
            lines.append(f"{i}. ✗ {_label(do, st, vars)} — {type(e).__name__}: {e}")
            scene = _crime_scene()
            if scene:
                lines.append(f"   现场图（失败时的样子）：{scene}")
            rest = len(steps) - i
            if rest:
                lines.append(f"停在这步，后面 {rest} 步没做。")
            return "\n".join(lines)
        took = time.time() - t0
        if took > 1.5:
            detail += f"（{took:.1f}s）"
        lines.append(f"{i}. ✓ {_label(do, st, vars)}{detail}")
        wait = st.get("wait")
        time.sleep(float(wait) if wait is not None else DEFAULT_WAIT)
    lines.append(f"跑完了，{len(steps)} 步全成，共用 {time.time() - t_all:.1f}s。")
    if fixed:
        # 自愈找回来的位置写回流程文件：下次直接点对，不用再认字
        try:
            save(flow["name"], steps, flow.get("note") or "")
            lines.append(f"顺手把 {fixed} 处新位置记回流程文件了，下次不用再找。")
        except Exception as e:                           # noqa: BLE001
            lines.append(f"（新位置没存下来：{e}）")
    logmod.log(f"流程 {name} 跑完 {len(steps)} 步")
    return "\n".join(lines)


def _label(do: str, st: dict, vars: dict) -> str:
    """报告里每步怎么说。"""
    try:
        if do == "focus":
            return f"激活「{render(str(st.get('window') or ''), vars)}」"
        if do == "expect_window":
            return f"确认「{render(str(st.get('window') or ''), vars)}」在"
        if do == "click_text":
            return f"点文字「{render(st.get('text', ''), vars)[:12]}」"
        if do == "click_ui":
            return f"点控件「{render(str(st.get('name') or ''), vars)}」"
        if do == "expect_ui":
            return f"确认控件里有「{render(str(st.get('contains') or st.get('name') or ''), vars)}」"
        if do == "type_ui":
            t = render(st.get("text", ""), vars)
            where = render(str(st.get("name") or ""), vars) or "输入框"
            if not t:
                return f"清空「{where}」"
            return f"往「{where}」填 {t[:16]!r}" + ("…" if len(t) > 16 else "")
        if do == "expect_value":
            want = render(str(st.get("equals") or st.get("contains") or ""), vars)
            where = render(str(st.get("name") or ""), vars) or "输入框"
            return f"确认「{where}」里是「{want[:16]}」"
        if do == "type":
            t = render(st.get("text", ""), vars)
            return f"打字 {t[:20]!r}" + ("…" if len(t) > 20 else "")
        if do == "key":
            return f"按键 {st.get('keys')}"
        if do == "clip_write":
            t = render(st.get("text", ""), vars)
            return f"写剪贴板 {t[:16]!r}" + ("…" if len(t) > 16 else "")
        if do == "clip_read":
            return "读剪贴板"
        if do == "expect_clip":
            return f"确认剪贴板含 {render(st.get('contains', ''), vars)[:16]!r}"
        if do == "wait":
            return f"等 {st.get('seconds', 0.5)} 秒"
        if do == "shell":
            return f"跑命令 {str(st.get('command'))[:40]}"
        if do == "shot":
            return "截图"
        if do == "note":
            return "备注"
        if do in _MOUSE:
            where = (f"「{st.get('window')}」+({st.get('dx')},{st.get('dy')})"
                     if "window" in st else f"({st.get('x')},{st.get('y')})")
            return f"{do} {where}"
    except StepFail:
        return do
    return do


def _point(st: dict, vars: dict, suffix: str = "") -> tuple[int, int]:
    """算出这一步该点的绝对坐标。给了 window 就先激活它再按偏移算。"""
    if "window" in st:
        want = render(st["window"], vars)
        d = desktop.find_window(want)
        if not d:
            raise StepFail(f"找不到窗口「{want}」（可能没打开，或者标题变了）")
        if st.get("focus", True) and suffix == "":
            if not desktop.focus(d["hwnd"]):
                raise StepFail(f"「{d['title']}」激活不了（前台被锁）")
        x, y, w, h = desktop._rect(d["hwnd"])
        dx = int(st.get("dx" + suffix) or 0)
        dy = int(st.get("dy" + suffix) or 0)
        if not (0 <= dx <= w and 0 <= dy <= h):
            # 窗口变小了，这点就落到窗口外面去了。不报错的话会点在别的窗口上，
            # 造成「流程说成功、实际乱点」——比直接失败糟得多。
            raise StepFail(f"位置在「{d['title']}」外面（窗口内 {dx},{dy}，窗口只有 "
                           f"{w}×{h}）——窗口大概被缩小了")
        return x + dx, y + dy
    return int(st.get("x" + suffix) or 0), int(st.get("y" + suffix) or 0)


def _one(do: str, st: dict, vars: dict) -> str:
    """执行一步，返回一句补充说明（可为空）。失败抛 StepFail。"""
    if do == "note":
        return ""

    if do == "wait":
        time.sleep(float(st.get("seconds", 0.5)))
        return ""

    if do == "focus":
        want = render(st["window"], vars)
        d = desktop.find_window(want)
        if not d:
            raise StepFail(f"找不到窗口「{want}」")
        if not desktop.focus(d["hwnd"]):
            raise StepFail(f"「{d['title']}」抢不到前台")
        return f"→ {d['title']}"

    if do == "expect_window":
        want = render(st["window"], vars)
        d = desktop.find_window(want)
        if not d:
            raise StepFail(f"窗口「{want}」不在")
        return f"→ {d['title']}"

    if do == "click_text":
        want = render(st.get("text") or "", vars)
        win = render(st.get("window") or "", vars)
        hits = _text_hits(win, want)
        if not hits:
            raise StepFail(f"窗口「{win}」画面里没找到「{want}」")
        idx = max(0, min(int(st.get("index") or 0), len(hits) - 1))
        ax, ay = hits[idx]
        if not desktop.click(ax, ay):
            raise StepFail(f"找到「{want}」@({ax},{ay}) 了，但系统没接受这次点击")
        return f"「{want}」@({ax},{ay})"

    if do == "click_ui":
        win = render(st.get("window") or "", vars)
        want = render(st.get("name") or "", vars)
        from . import uia                       # 延迟导入：comtypes 起得慢，不用不加载
        if not uia.available():
            raise StepFail(uia.status())
        ok, say, _pt = uia.click(win, want, exact=bool(st.get("exact")))
        if not ok:
            raise StepFail(say)
        return f" {say}"

    if do == "expect_ui":
        win = render(st.get("window") or "", vars)
        want = render(st.get("contains") or st.get("name") or "", vars)
        from . import uia
        if not uia.available():
            raise StepFail(uia.status())
        names = [i["name"] for i in uia.controls(win)]
        if not any(want in n for n in names):
            raise StepFail(f"「{win}」的控件里没有「{want}」。现在看到的是："
                           + "、".join(names[:10]) + ("…" if len(names) > 10 else ""))
        return f" → 控件里确实有「{want}」"

    if do == "type_ui":
        win = render(st.get("window") or "", vars)
        who = render(st.get("name") or "", vars)
        val = render(st.get("text", ""), vars)
        from . import uia                       # 延迟导入：comtypes 起得慢
        if not uia.available():
            raise StepFail(uia.status())
        ok, say, _pt = uia.set_value(win, who, val,
                                     replace=st.get("replace", True) is not False)
        if not ok:
            raise StepFail(say)
        return f" {say}"

    if do == "expect_value":
        win = render(st.get("window") or "", vars)
        who = render(st.get("name") or "", vars)
        from . import uia
        if not uia.available():
            raise StepFail(uia.status())
        got_ok, got = uia.read_value(win, who)
        if not got_ok:
            raise StepFail(got)             # 读不出来就说读不出来，别当空字符串
        flat = uia._plain(got)
        want_eq = render(st.get("equals", ""), vars)
        want_ct = render(st.get("contains", ""), vars)
        where = who or "输入框"
        if want_eq and flat != uia._plain(want_eq):
            raise StepFail(f"「{where}」里实际是「{flat[:60]}」，不是「{want_eq[:60]}」")
        if want_ct and want_ct not in flat:
            raise StepFail(f"「{where}」里没有「{want_ct}」，实际是「{flat[:60]}」")
        return f" → 里面确实是「{flat[:40]}」"

    if do in _MOUSE:
        ax, ay = _point(st, vars)
        # 动手之前先用眼睛核对：这一步当初点的是什么字，现在还在那儿吗？
        # 位置会过期（窗口挪了、列表滚了、按钮换了地方），字不会。
        # 不核对就点，等于闭着眼睛按坐标——点在空白处系统照样回「成功」，
        # 流程报全成、实际什么都没干，这是最坏的一种错。
        hint = ""
        if do in _AIMED and st.get("label") and st.get("window") and not st.get("loose"):
            try:
                want = render(st["label"], vars)
            except StepFail:
                want = ""
            if want:
                win = render(st["window"], vars)
                hits = _text_hits(win, want)
                if not hits:
                    raise StepFail(
                        f"「{win}」画面里找不到「{want}」——要点的东西不在原处了"
                        f"（这一步是按字点的；如果点的是图标或空白，把 label 去掉）")
                nx, ny = min(hits, key=lambda p: (p[0] - ax) ** 2 + (p[1] - ay) ** 2)
                moved = int((((nx - ax) ** 2 + (ny - ay) ** 2)) ** 0.5)
                if moved > 12:
                    hint = f"，按「{want}」校准了（原坐标偏了 {moved} 像素）"
                ax, ay = nx, ny
        if do == "drag":
            bx, by = _point(st, vars, "2")
            ok = desktop.drag(ax, ay, bx, by)
        elif do == "scroll":
            ok = desktop.scroll(ax, ay, int(st.get("n") or -1))
        elif do == "move":
            ok = desktop.move(ax, ay)
        else:
            btn = {"right": "right", "middle": "middle"}.get(do, "left")
            times = 2 if do == "double" else 1
            ok = desktop.click(ax, ay, button=btn, times=times)
        if not ok:
            raise StepFail(f"({ax},{ay}) 系统没接受（目标可能是管理员窗口）")
        return f"@({ax},{ay}){hint}"

    if do == "type":
        text = render(st.get("text", ""), vars)
        if not text:
            return ""
        sent, total = desktop.type_text(text)
        if sent == 0:
            raise StepFail("一个字都没打进去（没有前台窗口？）")
        if sent < total:
            return f"⚠ 只发出 {sent}/{total} 个事件"
        return f"{len(text)} 字"

    if do == "key":
        ok, detail = desktop.press(render(st.get("keys", ""), vars))
        if not ok:
            raise StepFail(detail)
        return ""

    if do == "clip_write":
        text = render(st.get("text", ""), vars)
        if not desktop.clipboard_set(text):
            raise StepFail("剪贴板被别的程序占着")
        return f"{len(text)} 字"

    if do == "clip_read":
        try:
            text = desktop.clipboard_get()
        except Exception as e:                           # noqa: BLE001
            raise StepFail(f"读不了：{e}") from e
        return f"→ {text[:40]!r}" + ("…" if len(text) > 40 else "")

    if do == "expect_clip":
        want = render(st.get("contains", ""), vars)
        try:
            text = desktop.clipboard_get()
        except Exception as e:                           # noqa: BLE001
            raise StepFail(f"读不了剪贴板：{e}") from e
        if want not in text:
            raise StepFail(f"剪贴板里没有「{want}」，实际是 {text[:60]!r}")
        return "→ 对上了"

    if do == "shell":
        cmd = render(st.get("command", ""), vars)
        if not cmd.strip():
            return ""
        from .tools.builtin import shell                 # 延迟导入，避开循环
        try:
            out = shell.run_shell(cmd, timeout=int(st.get("timeout") or 120))
        except Exception as e:                           # noqa: BLE001
            raise StepFail(f"命令没跑成：{e}") from e
        first = (out or "").strip().splitlines()
        return f"→ {first[-1][:60]}" if first else ""

    if do == "shot":
        im, ox, oy = desktop.grab()
        from . import attach
        import io
        buf = io.BytesIO()
        im.save(buf, "PNG")
        aid = attach.save_bytes(buf.getvalue(), ".png")
        return f" [[attach:att://{aid}]]"

    raise StepFail(f"不认识的动作 {do}")
