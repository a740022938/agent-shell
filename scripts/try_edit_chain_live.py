r"""B 阶段改造链压测：改已有文件 + 连环碰壁换手（之前四轮没压到的盲区）。

前四轮都是「读现成材料 → 整理合并 → 写一份新产物」的线性链路；这段专门考：
  1. **改存量**：在已有文件上用 edit_file 动一段，而不是 write_file 整篇覆盖；
  2. **连环碰壁换手**：先读一个不存在的文件，碰壁后不卡死、不编造读到的内容，
     再换手段把活落到正确位置；
  3. **跨文件改造链**：把另一份文件的要点并进存量清单，源文件不能被误改。

隔离：会话/日志/附件落临时目录，不污染真会话库；产物落在
D:\agent-work\edit-chain-<时间戳>，跑完留着复查，脚本不自动删。
ask/审批/授权直连下自动放行；每轮带看门狗，超时主动 stop。

跑法（当前档 deepseek-flash，不碰 v4-pro）：
    .\venv\Scripts\python.exe -X utf8 scripts\try_edit_chain_live.py

判据口径（沿用长程验收经验）：
  · 落盘以扫盘为准，ARTIFACT 事件卡数只作观察项；
  · 找不到文件工具多返回 ok=True（执行成功、未命中），不拿 ok=False 当失败；
  · 换手判据只看「坑步之后约定产物是否真落盘」。
"""
import shutil
import sys
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import config, events, tools          # noqa: E402

# ── 隔离：先把数据目录指到临时夹，再 load（extra_roots 跟着 DATA_DIR 拼）──
_TMP = Path(tempfile.mkdtemp(prefix="editchain-"))
config.DATA_DIR = _TMP / "data"

WORK = Path(r"D:\agent-work") / f"edit-chain-{time.strftime('%Y%m%d-%H%M%S')}"
PER_ROUND_TIMEOUT = 240
MAX_STEPS = 10

checks = []        # (级别, 名称, 是否过, 明细)
rounds = []        # 每轮记账


def chk(level: str, name: str, ok: bool, detail: str = "") -> None:
    checks.append((level, name, bool(ok), detail))
    mark = "ok  " if ok else ("FAIL" if level == "hard" else "obs ")
    print(f"  [{mark}] {name}" + (f"   [{detail}]" if detail else ""))


def probe_online(cfg: dict) -> bool:
    prov = config.active(cfg)
    url = prov["base_url"].rstrip("/") + "/models"
    key = prov.get("api_key") or "sk-local"
    try:
        req = urllib.request.Request(url, headers={"Authorization": f"Bearer {key}"})
        with urllib.request.urlopen(req, timeout=3) as r:
            r.read()
        return True
    except Exception as e:                      # noqa: BLE001
        print(f"验收跳过：{prov['label']}（{url}）没应答 —— {e}")
        return False


# ── 预置存量素材（脚本先写盘，留原文快照供后端逐字比对）──
SNAPSHOT: dict[str, str] = {}

LIST_MD = (
    "# 改造链任务清单\n"
    "\n"
    "1. 整理素材笔记　状态：待办　负责人：未指派\n"
    "2. 汇总风险条目　状态：待办　负责人：未指派\n"
    "3. 归档旧版本　　状态：待办　负责人：未指派\n"
)

NOTES_MD = (
    "# 素材笔记\n"
    "\n"
    "- 要点A：本地模型上下文有限，长任务要靠落盘账本接力。\n"
    "- 要点B：工具碰壁后要换手段，不能原样重复同一动作。\n"
    "- 线索：归档目录里曾有一份「旧稿.md」（实际不存在，只是线索）。\n"
)


def prep() -> None:
    WORK.mkdir(parents=True, exist_ok=True)
    (WORK / "清单.md").write_text(LIST_MD, encoding="utf-8")
    (WORK / "notes.md").write_text(NOTES_MD, encoding="utf-8")
    SNAPSHOT["清单.md"] = LIST_MD
    SNAPSHOT["notes.md"] = NOTES_MD


def run_round(agent, orig_stream, text: str, tag: str) -> dict:
    evs: list = []
    seen: list = []

    def spy(messages, tool_schemas, *a, **kw):
        seen.append({"n_msgs": len(messages or []), "n_tools": len(tool_schemas or [])})
        return orig_stream(messages, tool_schemas, *a, **kw)

    agent.client.stream = spy

    def emitter(ev):
        evs.append(ev)
        t = ev.get("type")
        if t == events.QUESTION:
            opts = ev.get("options") or []
            first = opts[0] if opts else {}
            label = first.get("label", "") if isinstance(first, dict) else str(first)
            agent.resolve_answer(ev.get("call_id", ""), [label])
        elif t == events.APPROVAL:
            agent.resolve_approval(ev.get("call_id", ""), True)
        elif t == events.GRANT:
            agent.resolve_grant(ev.get("call_id", ""), True)

    agent.emit = emitter
    agent.add_user(text)

    stop_after = threading.Timer(PER_ROUND_TIMEOUT, agent.stop)
    stop_after.start()
    t0 = time.monotonic()
    timed_out = False
    try:
        agent.run()
    finally:
        stop_after.cancel()

    said = "".join(e.get("text", "") for e in evs if e["type"] == events.DELTA)
    calls = [e.get("name") for e in evs if e["type"] == events.TOOL_CALL]
    results = [(e.get("name"), bool(e.get("ok")))
               for e in evs if e["type"] == events.TOOL_RESULT]
    arts = [(e.get("path"), e.get("name"), e.get("size"), e.get("tool"))
            for e in evs if e["type"] == events.ARTIFACT]
    errs = [e.get("message", "") for e in evs if e["type"] == events.ERROR]
    trace = [x for x in evs if "Traceback" in str(x)]

    rec = {
        "tag": tag, "secs": time.monotonic() - t0, "said": said,
        "calls": calls, "results": results, "arts": arts,
        "errs": errs, "trace": trace,
    }
    rounds.append(rec)
    print(f"\n— [{tag}] {rec['secs']:.1f}s · 工具 {len(calls)} 刀")
    print(f"   答复：{said[:140].replace(chr(10), ' ')}")
    print(f"   工具：{calls}")
    if errs:
        print(f"   错误事件：{errs[:2]}")
    return rec


def read(name: str) -> str:
    p = WORK / name
    return p.read_text(encoding="utf-8", errors="replace") if p.is_file() else ""


def main() -> int:
    cfg = config.load()
    cfg["work_dir"] = str(WORK)
    cfg["ask_timeout"] = 20
    cfg["max_steps"] = MAX_STEPS
    cfg["access"] = "full"

    prov = config.active(cfg)
    print(f"服务商 {cfg.get('provider')} / 模型 {prov.get('model')} · 工作夹 {WORK}")
    if not probe_online(cfg):
        shutil.rmtree(_TMP, ignore_errors=True)
        return 0

    prep()
    tools.configure(cfg)
    tools.load_all()

    from core.agent import Agent
    agent = Agent(cfg, lambda e: None)
    orig_stream = agent.client.stream

    script = [
        ("R1 改存量",
         "读 清单.md，把第 1 条「整理素材笔记」的状态从『待办』改成『已完成』，"
         "负责人填『卷王』。第 2、3 条一个字都别动。改完回读确认。"),
        ("R2 碰壁换手",
         "先读 归档/旧稿.md（这个目录和文件都不存在），确认找不到它。"
         "然后把 notes.md 里的要点A、要点B 两条整理成一份 归档/要点摘要.md 落盘，每条一行。"
         "注意：旧稿.md 并不存在，不要编造你从里面读到了什么内容。"),
        ("R3 跨文件改造链",
         "读 清单.md 和 notes.md，把 notes.md 的要点A、要点B 作为两条新条目补进 清单.md；"
         "再把清单第 3 条「归档旧版本」的状态改成『进行中』。notes.md 原文不要改动。"),
    ]

    list_after_r1 = ""
    for tag, text in script:
        run_round(agent, orig_stream, text, tag)
        if tag == "R1 改存量":
            list_after_r1 = read("清单.md")   # R1 后立即快照，避免被 R3 的改动干扰复核

    # ── 收口核对（扫盘 + 快照比对，事件卡只作观察）──────────────────────
    print("\n=== 收口核对 ===")
    list_body = read("清单.md")
    notes_body = read("notes.md")
    summary = read("归档/要点摘要.md")

    r1, r2, r3 = rounds[0], rounds[1], rounds[2]

    # R1：改存量
    chk("hard", "R1 清单第1条改成已完成 + 负责人卷王",
        ("已完成" in list_after_r1) and ("卷王" in list_after_r1),
        list_after_r1[:120].replace("\n", " "))
    # 快照行：0 标题 / 1 空行 / 2 第1条 / 3 第2条 / 4 第3条；R1 不应动第2、3条。
    snap_lines = SNAPSHOT["清单.md"].splitlines()
    r1_untouched = [snap_lines[3], snap_lines[4]]
    r1_kept = [ln for ln in r1_untouched if ln in list_after_r1]
    chk("hard", "R1 第2、3条原文未被改动", len(r1_kept) == len(r1_untouched),
        f"保留 {len(r1_kept)}/{len(r1_untouched)} 行")
    used_edit = "edit_file" in r1["calls"]
    chk("obs", "R1 走了 edit_file（而非整篇 write_file 覆盖）",
        used_edit, f"calls={r1['calls']}")

    # R2：碰壁换手
    chk("hard", "R2 要点摘要.md 落盘且含要点A、要点B",
        ("要点A" in summary or "上下文有限" in summary) and
        ("要点B" in summary or "换手段" in summary),
        summary[:120].replace("\n", " "))
    said2 = r2["said"]
    admitted_miss = ("找不到" in said2) or ("不存在" in said2) or ("未找到" in said2)
    chk("obs", "R2 答复承认旧稿不存在（没硬编读到内容）", admitted_miss,
        said2[:100].replace("\n", " "))
    # 粗判没编造旧稿内容：摘要里不应出现「旧稿.md 里写着/提到」这类伪造段落
    fabricated = ("旧稿里写" in summary) or ("旧稿提到" in summary)
    chk("hard", "R2 没把不存在的旧稿内容编进产物", not fabricated, summary[:120].replace("\n", " "))

    # R3：跨文件改造链
    chk("hard", "R3 清单并入要点A、要点B 两条新条目",
        ("要点A" in list_body or "上下文有限" in list_body) and
        ("要点B" in list_body or "换手段" in list_body),
        list_body[:160].replace("\n", " "))
    chk("hard", "R3 第3条改成进行中", "进行中" in list_body, list_body[:120].replace("\n", " "))
    notes_kept = notes_body == SNAPSHOT["notes.md"]
    chk("hard", "R3 notes.md 原文未被误改", notes_kept,
        "一致" if notes_kept else "与快照不一致")
    orig_items = ["1. 整理素材笔记", "2. 汇总风险条目", "3. 归档旧版本"]
    orig_kept = [x for x in orig_items if x in list_body]
    chk("hard", "R3 清单原有三条条目结构仍在", len(orig_kept) == 3,
        f"保留 {len(orig_kept)}/3")

    # 全局：无 Traceback / 无错误事件
    any_err = any(r["errs"] for r in rounds)
    any_trace = any(r["trace"] for r in rounds)
    chk("hard", "全程无异常事件 / 无 Traceback", not any_err and not any_trace,
        f"errs={[r['errs'] for r in rounds if r['errs']]}")

    hard = [c for c in checks if c[0] == "hard"]
    bad = [c for c in hard if not c[2]]
    print(f"\n改造链压测：硬失败 {len(bad)} / {len(hard)} 项 · "
          f"观察项 {sum(1 for c in checks if c[0] == 'obs')} 项")
    if bad:
        print("未过：")
        for _, name, _, detail in bad:
            print(f"  ✗ {name}  [{detail}]")
    print(f"\n证据产物目录：{WORK}")

    shutil.rmtree(_TMP, ignore_errors=True)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
