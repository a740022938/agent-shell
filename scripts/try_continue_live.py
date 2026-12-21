r"""真机验证：走满之后那句「继续」，它到底接不接得上。

前面三刀（走满兜底 / 待续账 / 寒暄闸）全是 mock 服务器验的——逻辑对，
但真模型会不会照着接点走、会不会还是啰嗦，得拿真接口跑一遍。

这一段做三件事：
  1. 造 6 个小文件，让它抄进一个 notes.md —— 步数故意压到 5，逼它走满；
  2. 回一句「继续」，看第二轮的 system 里有没有「接着上一轮做」，
     以及它有没有从停下的地方往下做（而不是从头再抄一遍）；
  3. 再单开一轮说「你好」，量一下回复多长、发了几个工具表。

跑法：venv\Scripts\python.exe scripts\try_continue_live.py
注意：这段会真调接口（花的是配置里那把 key 的额度），也会真写 D:\agent-work\live-run。
"""
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import config, events, journal, tools   # noqa: E402
from core.agent import Agent                      # noqa: E402

BOX = Path(r"D:\agent-work\live-run")
checks = []


def chk(name, ok, detail=""):
    checks.append(bool(ok))
    print(("  ok  " if ok else "  NG  ") + name + (f"   [{detail}]" if detail else ""))


def make_samples():
    BOX.mkdir(parents=True, exist_ok=True)
    want = {
        "a.txt": "苹果 五块",
        "b.txt": "香蕉 三块",
        "c.txt": "橙子 六块",
        "d.txt": "梨 四块",
        "e.txt": "葡萄 十二块",
        "f.txt": "西瓜 二十块",
    }
    for name, body in want.items():
        (BOX / name).write_text(body + "\n", encoding="utf-8")
    (BOX / "notes.md").unlink(missing_ok=True)
    return want


def watch(agent):
    """记下每次请求的现场：给了几个工具、system 里有没有接点段。"""
    seen = []
    real = agent.client.stream

    def spy(messages, tool_schemas, *a, **kw):
        sys_txt = next((str(m.get("content") or "") for m in messages
                        if m.get("role") == "system"), "")
        seen.append({"n_tools": len(tool_schemas or []),
                     "n_msgs": len(messages),
                     "has_open": "接着上一轮做" in sys_txt,
                     "sys_len": len(sys_txt),
                     "tools": [d.get("function", {}).get("name")
                               for d in (tool_schemas or [])][:6]})
        return real(messages, tool_schemas, *a, **kw)

    agent.client.stream = spy
    return seen


def drive(cfg, text, steps, tag):
    cfg = dict(cfg)
    cfg["max_steps"] = steps
    cfg["ask_timeout"] = 15
    tools.configure(cfg)
    tools.load_all()
    evs = []
    ag = Agent(cfg, evs.append)
    ag.add_user(text)
    seen = watch(ag)
    t0 = time.time()
    ag.run()
    said = "".join(e.get("text", "") for e in evs if e["type"] == events.DELTA)
    done = next((e for e in evs if e["type"] == events.DONE), {})
    used = [(e.get("name")) for e in evs if e["type"] == events.TOOL_CALL]
    print(f"  [{tag}] 用了 {time.time() - t0:.1f}s · 请求 {len(seen)} 次 · "
          f"工具 {len(used)} 刀 · 收尾「{done.get('reason')}」")
    return ag, evs, seen, said, done, used


def main():
    cfg = config.load()
    print(f"服务商 {cfg.get('provider')} / 模型 {config.active(cfg).get('model')}")
    want = make_samples()
    print(f"样本：{BOX} 里放了 {len(want)} 个 txt")

    print("\n— 第一轮：故意只给 5 步，逼它走满 —")
    ag, evs, seen, said, done, used = drive(
        cfg, f"把 {BOX} 里每个 txt 的第一个词抄进 notes.md，一行一个", 5, "走满")
    op = journal.load_open(ag.session.id)
    chk("走满（收尾写明到上限）", "上限" in done.get("reason", ""), done.get("reason"))
    chk("待续账留着", bool(op) and op.get("open") is True,
        f"step={op.get('step')}/of={op.get('of')} 落了{len(op.get('artifacts') or [])}个")
    chk("临走留了交代", bool((op.get("wrap") or "").strip()), (op.get("wrap") or "")[:60])

    print("\n— 第二轮：回一句「继续」 —")
    ag2 = Agent(dict(cfg), lambda e: None)
    ag2.session = ag.session
    ag2.add_user("继续")
    seen = watch(ag2)
    tools.configure(cfg)
    tools.load_all()
    t0 = time.time()
    evs2 = []
    ag2.emit = evs2.append
    ag2.run()
    said2 = "".join(e.get("text", "") for e in evs2 if e["type"] == events.DELTA)
    done2 = next((e for e in evs2 if e["type"] == events.DONE), {})
    used2 = [e.get("name") for e in evs2 if e["type"] == events.TOOL_CALL]
    print(f"  [继续] 用了 {time.time() - t0:.1f}s · 请求 {len(seen)} 次 · 工具 {len(used2)} 刀 · "
          f"收尾「{done2.get('reason')}」")
    chk("提示词里挂上了接点段", seen and seen[0]["has_open"], seen[:1])
    chk("账被接上了", bool(getattr(ag2, "_open", {})))
    chk("第二轮也干活（而不是只说话）", len(used2) > 0, used2[:6])
    notes = (BOX / "notes.md")
    body = notes.read_text(encoding="utf-8") if notes.exists() else ""
    hits = [w for w in ("苹果", "香蕉", "橙子", "梨", "葡萄", "西瓜") if w in body]
    chk("笔记真写出来了", notes.exists() and len(hits) >= 5, f"{len(hits)}/6 行对得上")
    chk("没有重抄成两遍", body.count("苹果") <= 1 and body.count("西瓜") <= 1, body[:80].replace("\n", " | "))
    chk("账已销（正常收工）", not journal.load_open(ag.session.id), journal.load(ag.session.id).get("open"))

    print("\n— 第三轮：说一句「你好」 —")
    ag3, evs3, seen3, said3, done3, used3 = drive(cfg, "你好", 8, "寒暄")
    chk("只发了 1 次请求", len(seen3) == 1, len(seen3))
    chk("没给工具表", seen3 and seen3[0]["n_tools"] == 0, seen3[:1])
    chk("提示词很短", seen3 and seen3[0]["sys_len"] < 400, seen3 and seen3[0]["sys_len"])
    chk("回得短（≤60 字）", len(said3) <= 60, f"{len(said3)} 字 · {said3}")
    chk("没动工具", not used3, used3)

    print("\n证据：")
    print("  第一轮交代：", (op.get("wrap") or "")[:160].replace("\n", " "))
    print("  第二轮开头：", said2[:160].replace("\n", " "))
    print("  寒暄回复：", said3.replace("\n", " "))

    bad = sum(1 for v in checks if not v)
    print(f"\n真机走满 → 继续：{len(checks) - bad}/{len(checks)} "
          + ("通过" if not bad else f"失败 {bad} 项"))
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())
