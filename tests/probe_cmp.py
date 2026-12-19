"""三底座对照探针：同一套 Agent、同一批任务，换 provider/model 跑，产出可比数据。

用法：python probe_cmp.py <provider> <model> <A|B>
    provider: local / deepseek
    model:    本地传档位名（Qwen3-8B / Qwen4-35B-IQ2XS），云端传模型名（deepseek-flash）
结果追加到 D:\\agent-work\\cmp\\results.jsonl，同时打印一行 @@RESULT@@ JSON。
"""
import contextlib
import io
import json
import sys
import time
from pathlib import Path

ROOT = Path(r"D:\agent-shell")
sys.path.insert(0, str(ROOT))

provider = sys.argv[1]
model = sys.argv[2]
task = sys.argv[3].upper()

short = model.split("\\")[-2] if "\\" in model else model
LABEL = f"{provider}:{short}"

TASKS = {
    "A": {
        "prompt": (
            "在工作目录下建三个文件：K1.txt 写「一号」，K2.txt 写「二号」，K3.txt 写「三号」。"
            "建完分别读回来核对，确认内容对不对。"
        ),
        "expect": {"K1.txt": "一号", "K2.txt": "二号", "K3.txt": "三号"},
    },
    "B": {
        "prompt": (
            "在工作目录下完成三件事：\n"
            "1) 计算 1234 乘以 5678 的结果，把结果这个数字本身写进 calc.txt（只写数字，不要写算式）；\n"
            "2) 如果这个结果大于 1000000，在 calc.txt 里再追加一行写「范围:大」，否则追加「范围:小」；\n"
            "3) 把 calc.txt 读回来核对，然后告诉我文件里到底写了什么。\n"
            "注意：数字要先算出来，不要写占位符。"
        ),
        "expect": {"calc.txt": ["7006652", "范围:大"]},
    },
}

WORK = Path(r"D:\agent-work\cmp") / (LABEL.replace(":", "-") + "-" + task)


def prep():
    WORK.mkdir(parents=True, exist_ok=True)
    for f in WORK.iterdir():
        if f.is_file():
            f.unlink()


def main():
    from core import config
    from core import agent as agent_mod
    from core import events as ev
    from core.session import Session
    from core.tools import loader, registry

    loader.load_all()

    cfg = config.load()
    cfg["provider"] = provider
    cfg["providers"][provider]["model"] = model
    cfg["max_steps"] = 8
    cfg["work_dir"] = str(WORK)
    registry.configure(cfg)
    prep()

    spec = TASKS[task]
    calls, notes, err = [], [], {}
    usage = {"totals": None}

    def emit(e):
        e = e or {}
        t = e.get("type")
        if t == ev.TOOL_CALL:
            calls.append(e.get("name"))
        elif t == ev.NOTE:
            notes.append(str(e.get("text", "")))
        elif t == ev.USAGE:
            usage["totals"] = e.get("totals")
        elif t == ev.ERROR:
            err["msg"] = str(e.get("message", ""))

    sess = Session()
    sess.add_user(spec["prompt"])
    a = agent_mod.Agent(cfg, emit, sess)

    reqs = []
    real = a.client.stream

    def spy(messages, tool_schemas, **kw):
        reqs.append(len(messages))
        return real(messages, tool_schemas, **kw)

    a.client.stream = spy

    t0 = time.time()
    buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf):
            a.run()
    except Exception as e:  # noqa: BLE001
        err["msg"] = f"{type(e).__name__}: {e}"
    secs = time.time() - t0

    text = ""
    for m in reversed(sess.messages):
        if m.get("role") == "assistant":
            text = m.get("content") or ""
            break

    # 核产物
    got, ok_all = {}, True
    for name, want in spec["expect"].items():
        p = WORK / name
        val = p.read_text(encoding="utf-8", errors="replace").strip() if p.exists() else None
        got[name] = val
        wants = want if isinstance(want, list) else [want]
        good = val is not None and all(w in val for w in wants)
        ok_all = ok_all and good

    row = {
        "底座": LABEL, "任务": task, "秒": round(secs, 1),
        "请求数": len(reqs), "工具调用": len(calls),
        "序列": calls, "产物全对": ok_all, "产物": got,
        "usage": usage["totals"], "报错": err.get("msg", ""),
        "自检note": notes[-1] if notes else "",
        "回复": text[:160],
    }

    out = Path(r"D:\agent-work\cmp")
    out.mkdir(parents=True, exist_ok=True)
    with open(out / "results.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")

    print(f"\n【{LABEL} · 任务{task}】{secs:.1f}s / 请求 {len(reqs)} / 调用 {len(calls)} / 产物{'全对' if ok_all else '有问题'}")
    print(f"  序列: {calls}")
    print(f"  产物: {got}")
    print(f"  usage: {usage['totals']}")
    if err.get("msg"):
        print(f"  报错: {err['msg'][:200]}")
    if notes:
        print(f"  自检: {notes[-1][:150]}")
    print(f"  回复: {text[:120]}")
    print("@@RESULT@@ " + json.dumps(row, ensure_ascii=False))


if __name__ == "__main__":
    main()
