"""真机冒烟：开真窗口 → 真模型跑一条会调工具的活 → 关窗 → **退出码必须是 0**。

为什么要这个：88 个无头脚本验的是逻辑，验不出 Qt / WinRT COM 生命周期那类
「测试全绿、进程退出却 0xC0000005」的问题（以前真踩过：界面里初始化 OCR 引擎，
之后退出必崩）。这类毛病只有「真窗口 + 真模型 + 正常退出」这条路看得见。

    .\\venv\\Scripts\\python.exe -X utf8 scripts\\try_smoke_live.py

它自己再起一个子进程跑界面，父进程只看子进程的**退出码**——
崩溃发生在解释器收尾阶段时，只有外部进程看得见。

不吃用户的数据：配置、会话、日志、附件全在临时目录里；工作区只落地一个
`smoke-<时间戳>.txt`，跑完删掉。引擎没起就打印「跳过」并退 0，不算失败。
"""
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TASK = ("在工作区建一个文本文件，文件名用 smoke-{ts}.txt，"
        "内容写一句「冒烟通过」。建好后告诉我文件在哪。")


def parent() -> int:
    env = {k: v for k, v in os.environ.items() if k != "SMOKE_CHILD"}
    env.pop("QT_QPA_PLATFORM", None)        # 要真窗口，不许 offscreen
    env["SMOKE_CHILD"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"

    t0 = time.monotonic()
    try:
        r = subprocess.run([sys.executable, "-X", "utf8", str(Path(__file__).resolve())],
                           env=env, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=300)
    except subprocess.TimeoutExpired:
        print("冒烟失败：子进程 300 秒没退——八成卡在模型或关窗那一步")
        return 1

    out = (r.stdout or "").strip()
    err = (r.stderr or "").strip()
    spent = time.monotonic() - t0

    tail = [x for x in out.splitlines() if x.strip()][-6:]
    for line in tail:
        print("  " + line)

    if r.returncode != 0:
        print(f"\n冒烟失败：**退出码 {r.returncode}**（非 0 就是退出时崩了/报错了）· 用时 {spent:.1f}s")
        if err:
            print("stderr 末尾：\n" + "\n".join(err.splitlines()[-15:]))
        return 1
    if "冒烟跳过" in out:
        print(f"\n冒烟跳过：引擎没起来，这不算失败 · 用时 {spent:.1f}s")
        return 0
    if "冒烟通过" not in out:
        print(f"\n冒烟失败：没跑完检查就被打断了 · 退出码 0 但没结论 · 用时 {spent:.1f}s")
        return 1
    noise = "\n".join([out, err])
    if "Traceback" in noise or "QObject::" in noise:
        print("\n冒烟失败：跑通了，但过程里有 Traceback / Qt 警告（上面滚一下）")
        return 1
    print(f"\n冒烟通过：退出码 0 · 无 Traceback · 无 Qt 警告 · 用时 {spent:.1f}s")
    return 0


def child() -> int:
    # 先把账本挪走：临时目录里放一份真配置的副本，会话/日志/附件全落这儿
    tmp = Path(tempfile.mkdtemp(prefix="smoke-"))
    real_cfg = ROOT / "config" / "config.json"
    cfg_copy = tmp / "config.json"
    if real_cfg.exists():
        shutil.copy2(real_cfg, cfg_copy)
        data = json.loads(io.open(cfg_copy, encoding="utf-8").read())
    else:
        data = {}
    data.setdefault("ui", {})
    data["ui"]["thinking"] = False          # 冒烟要快，不需要想
    data["max_steps"] = 6
    # SMOKE_PROVIDER=deepseek 这种写法可以把冒烟指到指定服务商（验云端链路时用）
    want = (os.environ.get("SMOKE_PROVIDER") or "").strip()
    if want:
        if want not in (data.get("providers") or {}):
            print(f"冒烟跳过：配置里没有服务商 {want!r}（有：{list((data.get('providers') or {}))}）")
            shutil.rmtree(tmp, ignore_errors=True)
            return 0
        data["provider"] = want
        print(f"（冒烟指定服务商：{want}）", flush=True)
    io.open(cfg_copy, "w", encoding="utf-8", newline="").write(
        json.dumps(data, ensure_ascii=False, indent=2))

    sys.path.insert(0, str(ROOT))
    from core import config, events             # noqa: E402

    config.CONFIG_FILE = cfg_copy
    config.DATA_DIR = tmp / "data"

    from PySide6.QtWidgets import QApplication  # noqa: E402

    app = QApplication([])
    app.setStyle("Fusion")
    from ui import i18n                          # noqa: E402
    i18n.install(app)
    from ui.main_window import MainWindow        # noqa: E402

    cfg = config.load()
    prov = config.active(cfg)
    url = prov["base_url"].rstrip("/") + "/models"
    try:
        req = urllib.request.Request(url, headers={
            "Authorization": f"Bearer {prov['api_key'] or 'sk-local'}"})
        with urllib.request.urlopen(req, timeout=3) as r:
            r.read()
    except Exception as e:                        # noqa: BLE001
        print(f"冒烟跳过：{prov['label']}（{url}）没应答 —— {e}")
        shutil.rmtree(tmp, ignore_errors=True)
        return 0

    work = Path(str((cfg.get("work_dir") or "")).strip() or Path.home())
    ts = time.strftime("%Y%m%d-%H%M%S")
    name = f"smoke-{ts}.txt"
    del work                              # 路径不由我们指定，见下面「落在哪都算」

    w = MainWindow()
    w.show()

    seen = {"done": None, "calls": [], "results": [], "chars": 0, "paths": []}
    orig = w._on_event.__func__ if hasattr(w._on_event, "__func__") else None

    def hook(ev):
        # 先把原处理走完（界面照常更新），再偷偷记账
        if orig is not None:
            orig(w, ev)
        t = ev.get("type")
        if t == events.DONE:
            seen["done"] = ev
        elif t == "tool_call":
            seen["calls"].append(ev.get("name"))
            args = ev.get("args") or {}
            p = str(args.get("path") or args.get("file") or "")
            if p:
                seen["paths"].append(Path(p))
            print(f"[调] {ev.get('name')} {str(ev.get('args'))[:120]}", flush=True)
        elif t == "tool_result":
            seen["results"].append((ev.get("name"), bool(ev.get("ok"))))
            print(f"[果] {'ok' if ev.get('ok') else 'FAIL'} "
                  f"{str(ev.get('output'))[:160]}", flush=True)
        elif t == "delta":
            seen["chars"] += len(ev.get("text") or "")

    w._on_event = hook

    w.input.setPlainText(TASK.format(ts=ts))
    w._send()

    deadline = time.monotonic() + 240
    while time.monotonic() < deadline and seen["done"] is None:
        app.processEvents()
        time.sleep(0.02)

    # 「落在哪」不由我们说了算：模型可能写进工作区，也可能当产物写进会话产物目录。
    # 只认两条——文件真的存在、里面真有那句话。（临时目录马上要删，先看再说）
    landed = None
    for p in seen["paths"]:
        try:
            if p.is_file() and "冒烟通过" in p.read_text(encoding="utf-8", errors="replace"):
                landed = p
                break
        except OSError:
            continue

    fails = []
    if seen["done"] is None:
        fails.append("240 秒没等到 DONE")
    if not seen["calls"]:
        fails.append("一次工具都没调（这条活本来就该调 write_file）")
    if seen["results"] and not all(ok for _, ok in seen["results"]):
        fails.append(f"工具报错了：{[n for n, ok in seen['results'] if not ok]}")
    if landed is None:
        fails.append(f"文件没落地（试过 {[str(p) for p in seen['paths']] or '没给路径'}）")
    if seen["chars"] < 10:
        fails.append(f"界面上几乎没字（{seen['chars']} 字符）——模型没说话？")

    w.close()
    app.processEvents()

    # 产物可能落在真工作区（模型会挑地方）：临时目录外的那个得自己收掉，
    # 不然冒烟跑一次就在你的工作区里留一个 smoke-*.txt
    if landed is not None:
        try:
            if tmp not in landed.parents:
                landed.unlink()
        except OSError:
            pass
    shutil.rmtree(tmp, ignore_errors=True)

    if fails:
        print("冒烟失败：")
        for f in fails:
            print("  ✗ " + f)
        return 1

    print(f"冒烟通过：工具 {seen['calls']} · 产物 {landed.name if landed else '?'} · "
          f"上屏 {seen['chars']} 字符 · DONE={seen['done'].get('reason')}")
    return 0


if __name__ == "__main__":
    sys.exit(child() if os.environ.get("SMOKE_CHILD") == "1" else parent())
