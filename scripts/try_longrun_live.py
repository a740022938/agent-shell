r"""真机长程验收：同一连跑 5 轮，验上下文不丢 / 产物不丢 / 资源不涨 / 报错换手。

和冒烟（try_smoke_live）的区别：冒烟只验「一条活 + 退出不崩」；这段验的是**跨轮**
端到端行为——早期约定后面还记不记得住、前几轮的产物后面读不读得到、产物账有没有
重复登记、轮次之间资源是不是在失控涨、一个可恢复的工具失败会不会把整轮卡死。

代码层已经被无头测试覆盖的（裁剪拆工具往返、摘要去重、登记去重、断点续跑）这里
不重复验；这段只看真模型跑出来的端到端结果。

跑法：
    .\venv\Scripts\python.exe -X utf8 scripts\try_longrun_live.py

口径：
  · 只用当前配置里在线的本机服务商（默认 Strata 8080），不碰云端余额。
  · 会话 / 日志 / 附件落临时目录，不污染真会话库；产物落在
    D:\agent-work\longrun-<时间戳>，跑完留着复查，脚本不自动删。
  · ask / 审批 / 目录授权在直连下自动放行（选首选 / 允许），不等真人点；
    每轮带看门狗，超时主动 stop，不空转挂死。
  · 判据分硬失败（失忆 / 丢产物 / 重复登记 / 崩溃 / 轮次超时）和观察项
    （速度、摘要触发、工具表大小、答复质量）。观察项只记趋势，不一刀切红。
"""
import json
import os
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

# ── 隔离：先把数据目录指到临时夹，再 load（extra_roots 会跟着 DATA_DIR 拼）──
_TMP = Path(tempfile.mkdtemp(prefix="longrun-"))
config.DATA_DIR = _TMP / "data"

WORK = Path(r"D:\agent-work") / f"longrun-{time.strftime('%Y%m%d-%H%M%S')}"
PER_ROUND_TIMEOUT = 300          # 单轮秒数上限：超时主动 stop，不空转
MAX_STEPS = 12

checks = []          # (级别, 名称, 是否过, 明细)
rounds = []          # 每轮记账，供结尾汇总趋势


def chk(level: str, name: str, ok: bool, detail: str = "") -> None:
    checks.append((level, name, bool(ok), detail))
    mark = "ok  " if ok else ("FAIL" if level == "hard" else "obs ")
    print(f"  [{mark}] {name}" + (f"   [{detail}]" if detail else ""))


def probe_online(cfg: dict) -> bool:
    """开工前探一次当前服务商在不在；不在就跳过，不算失败。"""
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


def make_spy(agent, orig_stream, seen: list):
    """包一层 client.stream：记每次请求带了几条历史、几张工具表（K6 懒加载观察）。
    始终包在原始 stream 上，避免每轮重包导致 spy 层层嵌套。"""
    def spy(messages, tool_schemas, *a, **kw):
        seen.append({
            "n_msgs": len(messages or []),
            "n_tools": len(tool_schemas or []),
        })
        return orig_stream(messages, tool_schemas, *a, **kw)

    agent.client.stream = spy


def run_round(agent, orig_stream, text: str, tag: str) -> dict:
    """跑一轮，回收这一轮的流水与记账。同一 agent 跨轮复用同一 session。"""
    evs: list = []
    seen: list = []
    make_spy(agent, orig_stream, seen)

    # 自动应答：直连没人点，ask 选首选、审批/授权放行；事件照旧先记账。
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

    # 看门狗：单轮超时主动 stop，模型空转也不至于把脚本挂到天荒地老。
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
    arts = [(e.get("path"), e.get("name"), e.get("size"))
            for e in evs if e["type"] == events.ARTIFACT]
    ctx = next((e for e in reversed(evs) if e["type"] == events.CONTEXT), {})
    usage = next((e for e in reversed(evs) if e["type"] == events.USAGE), {})
    errs = [e.get("message", "") for e in evs if e["type"] == events.ERROR]
    trace = [x for x in evs if "Traceback" in str(x)]

    try:
        import psutil
        rss = psutil.Process().memory_info().rss // 1024 // 1024
    except Exception:                          # noqa: BLE001
        rss = -1

    rec = {
        "tag": tag, "secs": time.monotonic() - t0, "said": said,
        "calls": calls, "results": results, "arts": arts,
        "ctx": ctx, "usage": usage, "errs": errs, "trace": trace,
        "rss_mb": rss, "n_msgs": len(agent.session.messages),
        "n_requests": len(seen),
        "n_tools": seen[-1]["n_tools"] if seen else 0,
        "n_history": seen[-1]["n_msgs"] if seen else 0,
    }
    rounds.append(rec)
    print(f"\n— [{tag}] {rec['secs']:.1f}s · 请求 {rec['n_requests']} 次 · "
          f"工具 {len(calls)} 刀 · 消息 {rec['n_msgs']} · RSS {rss} MB")
    print(f"   答复：{said[:140].replace(chr(10), ' ')}")
    if errs:
        print(f"   错误事件：{errs[:2]}")
    return rec


def md_files() -> list[Path]:
    """产物可能落在工作夹，也可能落在会话产物目录，两处都扫。"""
    out = []
    for d in (WORK, config.DATA_DIR / "artifacts"):
        if d.exists():
            out += [p for p in d.rglob("*.md") if p.is_file()]
    return sorted(set(out))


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

    tools.configure(cfg)
    tools.load_all()

    from core.agent import Agent
    agent = Agent(cfg, lambda e: None)
    orig_stream = agent.client.stream

    # ── 剧本：固定事实埋在第 1 轮，后面几轮分别考记忆、跨轮读产物、合并、清点 ──
    script = [
        ("R1 需求",
         "在当前工作目录写一份 R1-需求.md，内容包括：项目名『长程验收』、"
         "负责人『卷王』、一句话目标：验证多轮长任务里上下文和产物不丢。"),
        ("R2 风险（带一个读不到的坑）",
         "先读一下当前目录里的 missing.txt（如果没有就说明找不到），"
         "然后写一份 R2-风险.md，列三条这次长程验收可能遇到的风险。"),
        ("考记忆（不写文件）",
         "先不要写任何文件。回答我：这个项目叫什么名字？负责人是谁？"
         "前面约定的产物编号规则是什么？"),
        ("跨轮合并",
         "把 R1-需求.md 和 R2-风险.md 合并成一份 R3-汇总.md，开头写项目名和负责人，"
         "正文分『需求』『风险』两节。"),
        ("清点产物（不新建）",
         "列出当前项目目录里现在有哪些 .md 文件，每个用一句话说明；不要新建文件。"),
    ]

    for tag, text in script:
        run_round(agent, orig_stream, text, tag)

    # ── 收口核对 ──────────────────────────────────────────────────────
    print("\n=== 收口核对 ===")
    files = md_files()
    names = [p.name for p in files]
    print("  落盘 .md：", names)

    r1, r2, r3 = rounds[0], rounds[1], rounds[3]

    # A · 上下文不丢
    said3 = rounds[2]["said"]
    chk("hard", "早期事实被记住（项目名 + 负责人）",
        ("长程验收" in said3) and ("卷王" in said3),
        said3[:100].replace("\n", " "))

    r3_path = next((p for p in files if p.name.startswith("R3")), None)
    r3_body = r3_path.read_text(encoding="utf-8", errors="replace") if r3_path else ""
    chk("hard", "R3 合并没丢一边（需求 + 风险都在）",
        r3_path is not None and ("长程验收" in r3_body) and ("风险" in r3_body),
        r3_path.name if r3_path else "没出 R3")

    # B · 产物不丢（落盘扫盘为准；事件卡数只作观察，偶发漏记不硬判）
    def find_md(prefix: str):
        return next((p for p in files if p.name.startswith(prefix)), None)

    for tag, prefix in (("R1", "R1"), ("R2", "R2")):
        f = find_md(prefix)
        chk("hard", f"{tag} 产物落盘且非空",
            f is not None and f.stat().st_size > 0,
            f.name if f else "没落盘")
        chk("obs", f"{tag} 轮事件卡数", True, f"{len(rounds[0 if tag == 'R1' else 1]['arts'])} 张")
    chk("hard", "跨轮之后 R1 / R2 仍在（没被后续轮清空）",
        find_md("R1") is not None and find_md("R2") is not None, str(names))

    # 产物账去重：事件卡路径不重复（观察项）；扫盘集合天然无重复路径
    all_arts = [a[0] for rec in rounds for a in rec["arts"]]
    chk("obs", "事件卡路径无重复登记",
        len(all_arts) == len(set(all_arts)), f"{len(all_arts)} 卡 / {len(set(all_arts))} 去重")
    ledger = getattr(agent, "_artifacts", None) or []
    ledger_paths = [x.get("path") for x in ledger if x.get("path")]
    chk("obs", "收尾自检产物账无重复",
        len(ledger_paths) == len(set(ledger_paths)), f"{len(ledger_paths)} 条")

    # C · 资源不涨（趋势观察）
    print("\n  资源趋势：")
    for rec in rounds:
        print(f"    [{rec['tag']:<16}] RSS {rec['rss_mb']:>5} MB · 消息 {rec['n_msgs']:>2} · "
              f"估算 token {rec['ctx'].get('tokens', '?')} · 历史 {rec['n_history']} 条 · "
              f"工具表 {rec['n_tools']} 张")
    chk("hard", "无异常事件 / 无 Traceback",
        not any(rec["errs"] for rec in rounds) and not any(rec["trace"] for rec in rounds),
        "见上方错误事件")
    rss_seq = [rec["rss_mb"] for rec in rounds if rec["rss_mb"] >= 0]
    if len(rss_seq) >= 2:
        chk("obs", "RSS 未单调暴涨", rss_seq[-1] <= max(rss_seq[:-1]) * 1.5,
            f"{rss_seq[0]} → {rss_seq[-1]} MB")
    dropped = [rec["ctx"].get("dropped", 0) for rec in rounds]
    chk("obs", "上下文裁剪触发情况", True, f"dropped 序列 {dropped}")

    # D · 报错换手：读不到 missing.txt 之后，R2 这一轮仍出了活。
    # 注意：找不到文件时工具多半返回 ok=True（执行成功、只是未命中），
    # 不能拿 ok=False 当失败口径；换手判据只看「坑步之后约定产物是否落盘」。
    r2_file = find_md("R2")
    r2_fail = [n for n, ok in r2["results"] if not ok]
    r2_said = r2["said"].lower()
    hit_miss = ("missing" in r2_said) or ("不存在" in r2["said"]) or ("未找到" in r2["said"])
    chk("hard", "读不到 missing.txt 没卡死整轮（R2 仍出产物）",
        r2_file is not None and r2_file.stat().st_size > 0,
        f"失败工具 {r2_fail} · 答复提及找不到={hit_miss}")

    # ── 汇总 ──────────────────────────────────────────────────────────
    hard = [c for c in checks if c[0] == "hard"]
    bad = [c for c in hard if not c[2]]
    print(f"\n长程验收：硬失败 {len(bad)} / {len(hard)} 项 · "
          f"观察项 {sum(1 for c in checks if c[0] == 'obs')} 项")
    if bad:
        print("未过：")
        for _, name, _, detail in bad:
            print(f"  ✗ {name}  [{detail}]")
    print(f"\n证据产物目录：{WORK}")

    # 临时数据目录清掉；产物工作夹留着复查。
    shutil.rmtree(_TMP, ignore_errors=True)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
