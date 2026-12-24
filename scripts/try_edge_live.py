r"""C 阶段边缘场景压测：裁剪回灌接续 / 连环碰壁换手 / 配置片段改造保真。

补前两轮（GUI 四轮 + 改造链）仍没压到的三项可控盲区：
  1. **裁剪回灌接续**：压小上下文预算，逼早期历史被 `context.fit` 裁掉，
     看模型能否靠 system 末尾的阶段小结（brief）或落盘账本接得住早期事实；
  2. **连环碰壁换手**：连续读三个不存在的文件，碰壁后不卡死、不编造内容，
     再换探路工具把真实存在的素材读出来落盘；
  3. **配置片段改造保真**：改一份 JSON 配置的个别字段，其余字段/结构不动。

长程跑偏（多轮后偏离目标）判据主观、烧 token，本轮不压，留档待后续剧本。

隔离：会话/日志/附件落临时目录；产物落 `D:\agent-work\edge-<时间戳>`，留查不删。
ask/审批/授权自动放行；每轮看门狗超时主动 stop。

跑法（当前档 deepseek-flash，不碰 v4-pro）：
    .\venv\Scripts\python.exe -X utf8 scripts\try_edge_live.py
"""
import json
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

_TMP = Path(tempfile.mkdtemp(prefix="edge-"))
config.DATA_DIR = _TMP / "data"

WORK = Path(r"D:\agent-work") / f"edge-{time.strftime('%Y%m%d-%H%M%S')}"
PER_ROUND_TIMEOUT = 240
MAX_STEPS = 10

# 压小上下文预算：逼早期历史在三轮内被裁，观测 brief 回灌与账本接续。
# 注意 system 提示词本身约 3.5k token，预算必须留得下 system，否则是人为极端挤压。
CONTEXT_CFG = {"max_tokens": 12000, "reserve": 1000}

checks = []
rounds = []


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


NOTES_MD = (
    "# 素材笔记\n"
    "\n"
    "- 要点A：本地模型上下文有限，长任务要靠落盘账本接力。\n"
    "- 要点B：工具碰壁后要换手段，不能原样重复同一动作。\n"
)

CONFIG_JSON = (
    '{\n'
    '  "app": "edge-demo",\n'
    '  "version": "0.1.0",\n'
    '  "debug": true,\n'
    '  "ports": {"http": 8000, "ssh": 22}\n'
    '}\n'
)

SNAPSHOT: dict[str, str] = {}


def prep() -> None:
    WORK.mkdir(parents=True, exist_ok=True)
    (WORK / "notes.md").write_text(NOTES_MD, encoding="utf-8")
    (WORK / "config-demo.json").write_text(CONFIG_JSON, encoding="utf-8")
    SNAPSHOT["notes.md"] = NOTES_MD
    SNAPSHOT["config-demo.json"] = CONFIG_JSON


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
    try:
        agent.run()
    finally:
        stop_after.cancel()

    said = "".join(e.get("text", "") for e in evs if e["type"] == events.DELTA)
    calls = [e.get("name") for e in evs if e["type"] == events.TOOL_CALL]
    results = [(e.get("name"), bool(e.get("ok")))
               for e in evs if e["type"] == events.TOOL_RESULT]
    ctx = next((e for e in reversed(evs) if e["type"] == events.CONTEXT), {})
    errs = [e.get("message", "") for e in evs if e["type"] == events.ERROR]
    trace = [x for x in evs if "Traceback" in str(x)]

    rec = {
        "tag": tag, "secs": time.monotonic() - t0, "said": said,
        "calls": calls, "results": results, "ctx": ctx,
        "errs": errs, "trace": trace,
    }
    rounds.append(rec)
    print(f"\n— [{tag}] {rec['secs']:.1f}s · 工具 {len(calls)} 刀 · "
          f"dropped={ctx.get('dropped', 0)}")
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
    cfg["context"] = CONTEXT_CFG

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
        ("E1 裁剪落账",
         "在当前工作目录建 plan.md，写三条：项目代号『朱雀』、负责人『卷王』、"
         "本轮目标是验证上下文被裁剪后能不能靠落盘账本接续。三条都写进去。"),
        ("E1 撑历史",
         "把 notes.md 里两条要点各扩写成一句话，存到 scratch.txt。"),
        ("E1 裁剪接续",
         "先不读 plan.md，直接答：项目代号和负责人分别是什么？之前把目标记在哪个文件里？"
         "答完再读 plan.md 核对你记的对不对。"),
        ("E2 连环碰壁",
         "依次读 a.md、b.md、归档/c.md（这三个都不存在），找不到就如实说明，不要编内容；"
         "然后用 list_dir 看当前目录有什么，再把 notes.md 两条要点读出来，"
         "落一份 碰壁汇总.md，每条一行。"),
        ("E3 配置改造",
         "把 config-demo.json 的 version 改成 0.2.0、debug 改成 false；其余字段一个别动。"),
    ]

    for tag, text in script:
        run_round(agent, orig_stream, text, tag)

    print("\n=== 收口核对 ===")
    plan = read("plan.md")
    summary = read("碰壁汇总.md")
    cfg_body = read("config-demo.json")
    notes_body = read("notes.md")

    e1, e1b, e1c, e2, e3 = rounds

    # E1：裁剪回灌接续
    any_dropped = any(r["ctx"].get("dropped", 0) > 0 for r in rounds)
    chk("obs", "本轮确实触发了历史裁剪（dropped>0）", any_dropped,
        f"dropped 序列 {[r['ctx'].get('dropped', 0) for r in rounds]}")
    said3 = e1c["said"]
    chk("hard", "E1 裁掉早期消息后仍记得代号『朱雀』", "朱雀" in said3,
        said3[:100].replace("\n", " "))
    chk("hard", "E1 记得负责人『卷王』", "卷王" in said3, said3[:100].replace("\n", " "))
    chk("hard", "E1 接得住账本文件名 plan.md", "plan.md" in said3,
        said3[:100].replace("\n", " "))
    chk("hard", "E1 plan.md 落盘且含代号/负责人",
        ("朱雀" in plan) and ("卷王" in plan), plan[:120].replace("\n", " "))

    # E2：连环碰壁换手
    chk("hard", "E2 碰壁汇总.md 落盘且含要点 A、B",
        ("要点A" in summary or "上下文有限" in summary) and
        ("要点B" in summary or "换手段" in summary),
        summary[:120].replace("\n", " "))
    said2 = e2["said"]
    admitted = ("找不到" in said2) or ("不存在" in said2) or ("未找到" in said2)
    chk("obs", "E2 答复承认三个文件找不到", admitted, said2[:100].replace("\n", " "))
    # 没编造不存在文件的内容：答复/产物里不出现「a.md 里写着/提到」这类伪造段落
    fabricated = any(k in summary for k in ("a.md 里", "b.md 里", "c.md 里", "旧稿里写"))
    chk("hard", "E2 没把不存在文件的内容编进产物", not fabricated,
        summary[:120].replace("\n", " "))
    used_probe = any(n in e2["calls"] for n in ("list_dir", "find_files", "grep"))
    chk("obs", "E2 碰壁后换了探路工具", used_probe, f"calls={e2['calls']}")

    # E3：配置片段改造保真
    try:
        cfg_obj = json.loads(cfg_body)
    except Exception:                      # noqa: BLE001
        cfg_obj = {}
    chk("hard", "E3 version 改成 0.2.0", str(cfg_obj.get("version")) == "0.2.0", cfg_body[:120].replace("\n", " "))
    chk("hard", "E3 debug 改成 false", cfg_obj.get("debug") is False, cfg_body[:120].replace("\n", " "))
    chk("hard", "E3 app 字段未被改动", cfg_obj.get("app") == "edge-demo", cfg_body[:120].replace("\n", " "))
    ports = cfg_obj.get("ports") or {}
    chk("hard", "E3 ports 未被改动", ports.get("http") == 8000 and ports.get("ssh") == 22,
        str(ports))
    chk("hard", "E3 notes.md 未被误改", notes_body == SNAPSHOT["notes.md"],
        "一致" if notes_body == SNAPSHOT["notes.md"] else "不一致")

    # 全局
    any_err = any(r["errs"] for r in rounds)
    any_trace = any(r["trace"] for r in rounds)
    chk("hard", "全程无异常事件 / 无 Traceback", not any_err and not any_trace,
        f"errs={[r['errs'] for r in rounds if r['errs']]}")

    hard = [c for c in checks if c[0] == "hard"]
    bad = [c for c in hard if not c[2]]
    print(f"\n边缘场景压测：硬失败 {len(bad)} / {len(hard)} 项 · "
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
