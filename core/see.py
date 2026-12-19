"""看图：把屏幕上的字变成能用的坐标。

为什么单独一层：`screen_shot` 只给图，「图上的字在哪」得靠 OCR 的框。
框是**相对截图**的像素（还可能是放大/缩小过的），要点得准，必须换算回屏幕坐标。
这段换算原先只活在流程自愈里（flows._window_boxes / _text_hits），
模型手上没有入口——它认得「保存」两个字，却拿不到该点哪儿。
所以把这一层提出来，流程和工具共用同一份实现，两份代码漂移的坑就不会有。

三条做法上的取舍：

1. **截图不激活窗口**（`window_boxes`）。激活会打断用户打字，而按窗口矩形抓屏
   够用了。代价是：窗口被别的窗口挡住时，截到的是遮挡者的内容——
   所以点击前另有遮挡检查（见 tools/builtin/desktop.click_text）。
2. **匹配是双向包含**。流程里存的常是整行「保存(S)」，用户嘴里说的是「保存」；
   反过来也可能。所以两条都认。代价是「文件」会同时命中「文件夹」，
   靠 index 挑，挑了哪个要如实说出来。
3. **坐标一律物理像素**，和 desktop 的点击同一套，不换算就不会错。

对外：
  screen_boxes(region=None)       截屏（或其中一块）→ (boxes, ox, oy)
  window_boxes(window)            只认某个窗口的字 → (boxes, wx, wy)
  match(boxes, needle, exact)     → [{text,x,y,w,h,cx,cy}, ...]（按 y 再 x 排）
  as_text(boxes, limit)           → 给模型看的「文字 @(x,y)」清单
  locate(needle, window, region, exact)  → 一次拿全（清单 + 命中 + 图尺寸 + 原点）
"""
from __future__ import annotations

import os
import re
import tempfile
from pathlib import Path

from . import desktop, ocr

# 一次最多报多少行字给模型。整屏密密麻麻几百行全倒过去，等于把上下文填满还看不清重点
SHOW_LINES = 40
MAX_LINE_CHARS = 40


def _tmp_png() -> Path:
    fd, name = tempfile.mkstemp(suffix=".png", prefix="see-")
    os.close(fd)
    return Path(name)


def from_image(im):
    """PIL 图 → boxes（坐标相对这张图，加不加原点由调用方决定）。"""
    tmp = _tmp_png()
    try:
        im.save(tmp, "PNG")
        boxes = ocr.ocr_boxes(tmp)
    except Exception:                            # noqa: BLE001  认不出就当没看见
        boxes = []
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass
    return boxes


def _shift(boxes, ox: int, oy: int) -> list[dict]:
    for b in boxes:
        b["x"] += ox
        b["y"] += oy
    return boxes


def screen_boxes(region=None, absolute: bool = True):
    """整屏或一块 → (boxes, (ox, oy), (w, h))。region 是屏幕物理坐标 (x, y, w, h)。

    absolute=False 时 boxes 是相对截图的坐标（流程录制要的就是这个）。
    """
    im, ox, oy = desktop.grab(region)
    boxes = from_image(im)
    if absolute:
        _shift(boxes, ox, oy)
    return boxes, (ox, oy), im.size


def window_boxes(window: str, absolute: bool = True):
    """某个窗口画面里的字 → (boxes, (wx, wy), 标题, (w, h))。

    找不到 → ([], (0,0), "", (0,0))。**不激活窗口**。
    """
    d = desktop.find_window(window)
    if not d:
        return [], (0, 0), "", (0, 0)
    hwnd, title = d["hwnd"], d["title"]
    x, y, w, h = desktop._rect(hwnd)
    if w < 16 or h < 16:
        return [], (x, y), title, (max(0, w), max(0, h))
    # 窗口可能有一半在屏幕外，裁进虚拟桌面，否则截出来是黑的
    vx, vy, vw, vh = desktop.virtual_screen()
    x1, y1 = max(x, vx), max(y, vy)
    x2, y2 = min(x + w, vx + vw), min(y + h, vy + vh)
    if x2 - x1 < 16 or y2 - y1 < 16:
        return [], (x1, y1), title, (max(0, x2 - x1), max(0, y2 - y1))
    im, ox, oy = desktop.grab((x1, y1, x2 - x1, y2 - y1))
    boxes = from_image(im)
    if absolute:
        _shift(boxes, ox, oy)
    return boxes, (ox, oy), title, im.size


_SPACE = re.compile(r"\s+")


def _norm(s) -> str:
    """去掉所有空白再比。OCR 爱在汉字之间塞空格（「保 存」），不去掉永远比不上。"""
    return _SPACE.sub("", str(s or "")).strip()


def match(boxes, needle: str, exact: bool = False) -> list[dict]:
    """在 boxes 里找 needle，返回带中心点的命中（按 y 再 x 排，位置稳定）。"""
    want = _norm(needle)
    hits = []
    if not want:
        return hits
    for b in boxes:
        t = _norm(b.get("text"))
        if not t:
            continue
        if exact:
            ok = (t == want)
        else:
            # 双向包含，但短行不参与反向包含（否则「A」会命中「ABC」那一大行）
            ok = (want in t) or (len(t) >= 2 and t in want)
        if not ok:
            continue
        x, y, w, h = int(b["x"]), int(b["y"]), int(b["w"]), int(b["h"])
        hits.append({"text": b.get("text") or "", "x": x, "y": y, "w": w, "h": h,
                     "cx": x + w // 2, "cy": y + h // 2})
    hits.sort(key=lambda r: (r["cy"], r["cx"]))
    return hits


def as_text(boxes, limit: int = SHOW_LINES) -> str:
    """给模型看：「这行字 @(x,y)」，一行一个。坐标是这行字的中心，点就直接传。"""
    rows = []
    for b in boxes:
        t = _norm(b.get("text"))
        if not t:
            continue
        if len(t) > MAX_LINE_CHARS:
            t = t[:MAX_LINE_CHARS] + "…"
        cx = int(b["x"]) + int(b["w"]) // 2
        cy = int(b["y"]) + int(b["h"]) // 2
        rows.append(f"{t} @({cx},{cy})")
    if not rows:
        return ""
    more = ""
    if len(rows) > limit:
        more = f"\n…还有 {len(rows) - limit} 行没列，窄一点（region）再看"
        rows = rows[:limit]
    return "\n".join(rows) + more


def locate(needle: str, window: str = "", region=None, exact: bool = False) -> dict:
    """一次拿全：命中的坐标 + 画面上有什么字 + 图多大 + 原点在哪。

    返回 dict：hits / boxes / text / size / origin / title / error
    出错不算异常——「没找到」和「窗口不在」都是要给模型看的结果，不是崩溃。
    """
    title = ""
    out = {"hits": [], "boxes": [], "text": "", "size": (0, 0),
           "origin": (0, 0), "title": "", "error": ""}
    try:
        if (window or "").strip():
            boxes, (ox, oy), title, size = window_boxes(window)
            if not title:
                out["error"] = f"没找到标题含「{window}」的窗口"
                return out
        else:
            boxes, (ox, oy), size = screen_boxes(region)
    except Exception as e:                       # noqa: BLE001
        out["error"] = f"{type(e).__name__}: {e}"
        return out
    out["boxes"] = boxes
    out["origin"] = (ox, oy)
    out["size"] = size
    out["title"] = title
    out["hits"] = match(boxes, needle, exact=exact)
    out["text"] = as_text(boxes)
    return out
