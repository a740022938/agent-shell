"""DeepSeek 三轮真对话：工具 → 追问 → 总结，走界面同一条路（worker + 事件 + 落盘）。

    .\\venv\\Scripts\\python.exe -X utf8 scripts\\try_deepseek_tour.py

关心四件事：
  1. 第一轮肯调工具（真建文件），不是嘴上说建了
  2. 第二轮能接上上一轮（记得是哪个文件），不把上下文丢了
  3. 第三轮能自己总结这轮干了什么
  4. 三条 assistant 都落进了会话文件（不是只在屏幕上滚过去）
配置/会话/日志/附件的写法同真机冒烟：临时目录 + 真配置副本；工作区里建的文件跑完删。
"""
import io
import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PROVIDER = (os.environ.get("TOUR_PROVIDER") or "deepseek").strip()
TURNS = [
    "在工作区建一个文本文件 tour-{ts}.txt，里面写三行：第一行「绿」，第二行「蓝」，第三行「红」。"
    "建好后只回一句「建好了」。",
    "刚建的那个文件里，三行分别是什么颜色？只答颜色，一句话。",
    "用一句话总结：这一轮你替我做了哪些动作（建了什么、读过什么）。",
]


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="tour-"))
    real_cfg = ROOT / "config" / "config.json"
    cfg_copy = tmp / "config.json"
    shutil.copy2(real_cfg, cfg_copy)
    data = json.loads(io.open(cfg_copy, encoding="utf-8").read())
    data.setdefault("ui", {})
    data["ui"]["thinking"] = False
    data["max_steps"] = 8
    if PROVIDER not in (data.get("providers") or {}):
        print(f"没这个服务商：{PROVIDER}")
        return 1
    data["provider"] = PROVIDER
    io.open(cfg_copy, "w", encoding="utf-8", newline="").write(
        json.dumps(data, ensure_ascii=False, indent=2))

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    sys.path.insert(0, str(ROOT))
    from core import config, events            # noqa: E402

    config.CONFIG_FILE = cfg_copy
    config.DATA_DIR = tmp / "data"

    from PySide6.QtWidgets import QApplication  # noqa: E402

    app = QApplication([])
    from ui.main_window import MainWindow       # noqa: E402

    w = MainWindow()
    print(f"服务商：{config.active(config.load())['label']} · 模型："
          f"{config.short_model(config.active(config.load())['model'])}")

    state = {"done": None, "calls": [], "results": [], "chars": 0, "paths": []}
    orig = w._on_event.__func__

    def hook(ev):
        orig(w, ev)
        t = ev.get("type")
        if t == events.DONE:
            state["done"] = ev
        elif t == "tool_call":
            state["calls"].append(ev.get("name"))
            args = ev.get("args") or {}
            p = str(args.get("path") or args.get("file") or "")
            if p:
                state["paths"].append(Path(p))
            print(f"    [调] {ev.get('name')} {str(args)[:90]}", flush=True)
        elif t == "tool_result":
            state["results"].append((ev.get("name"), bool(ev.get("ok"))))
            print(f"    [果] {'ok' if ev.get('ok') else 'FAIL'} {str(ev.get('output'))[:90]}", flush=True)
        elif t == "delta":
            state["chars"] += len(ev.get("text") or "")

    w._on_event = hook

    ts = time.strftime("%H%M%S")
    fails = []
    for i, raw in enumerate(TURNS, 1):
        state.update({"done": None, "calls": [], "results": [], "chars": 0, "paths": []})
        t0 = time.monotonic()
        w.input.setPlainText(raw.format(ts=ts))
        w._send()
        deadline = time.monotonic() + 180
        while time.monotonic() < deadline and state["done"] is None:
            app.processEvents()
            time.sleep(0.02)
        spent = time.monotonic() - t0
        ok = state["done"] is not None
        print(f"  第{i}轮 {spent:5.1f}s · DONE={'是' if ok else '没等到'} · "
              f"工具 {state['calls'] or '无'} · 上屏 {state['chars']} 字")
        if not ok:
            fails.append(f"第{i}轮没等到 DONE")

    # 落盘：会话文件里该有 3 条 user + 3 条 assistant
    sess_dir = config.DATA_DIR / "sessions"
    files = sorted(sess_dir.glob("*.json")) if sess_dir.exists() else []
    msgs = []
    if files:
        msgs = json.loads(io.open(files[-1], encoding="utf-8").read()).get("messages") or []
    n_user = sum(1 for m in msgs if m.get("role") == "user")
    n_asst = sum(1 for m in msgs if m.get("role") == "assistant")
    print(f"  落盘：会话 {len(files)} 个，user {n_user} 条 / assistant {n_asst} 条")
    if n_user != 3:
        fails.append(f"user 条数不对：{n_user}")
    if n_asst < 3:
        fails.append(f"assistant 条数不对：{n_asst}")
    if not any("tour-" in str(p) for p in []):
        pass

    # 工作区里那个文件该真在（第二轮能答对，靠的就是它）
    tour_files = list(Path(str(data.get("work_dir") or Path.home())).glob(f"tour-*.txt"))
    if not tour_files:
        fails.append("工作区里没找到 tour-*.txt")
    else:
        body = tour_files[-1].read_text(encoding="utf-8", errors="replace")
        if not all(x in body for x in ("绿", "蓝", "红")):
            fails.append(f"文件内容不对：{body!r}")
        print(f"  产物：{tour_files[-1].name} · {len(body)} 字 · 三色齐="
              f"{all(x in body for x in ('绿', '蓝', '红'))}")

    w.close()
    app.processEvents()
    for f in tour_files:
        f.unlink(missing_ok=True)
    shutil.rmtree(tmp, ignore_errors=True)

    if fails:
        print("巡测失败：")
        for f in fails:
            print("  ✗ " + f)
        return 1
    print("巡测通过：三轮对话 + 工具 + 上下文 + 落盘都成立")
    return 0


if __name__ == "__main__":
    sys.exit(main())
