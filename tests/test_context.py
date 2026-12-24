"""上下文预算：估算准不准、裁剪会不会拆坏工具往返、校准能不能收住。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import context  # noqa: E402

ok = 0
fail = 0


def check(name, cond, extra=""):
    global ok, fail
    if cond:
        ok += 1
        print(f"  OK   {name}")
    else:
        fail += 1
        print(f"  FAIL {name}  {extra}")


SYS = {"role": "system", "content": "你是助手"}
TOOL_CHARS = 4000          # 假装工具定义占 4000 个字符


def chat(n, size=40):
    """造 n 轮对话。"""
    msgs = [SYS]
    for i in range(n):
        msgs.append({"role": "user", "content": f"第 {i} 个问题" + "啊" * size})
        msgs.append({"role": "assistant", "content": f"第 {i} 个回答" + "嗯" * size})
    return msgs


print("上下文预算测试")

# 1 估算
check("中文按字算，1 字约 1 token", 4 <= context.chars_to_tokens("你好世界") <= 8)
check("英文更省", context.chars_to_tokens("hello world") < context.chars_to_tokens("你好世界"))
check("空串为 0", context.chars_to_tokens("") == 0)

# 2 空/短对话不动
short = chat(1)
same, dropped = context.fit(short, 99999, TOOL_CHARS)
check("预算够就原样返回", same is short and dropped == 0)

# 3 超预算裁剪
long = chat(60)
trimmed, dropped = context.fit(long, 3000, TOOL_CHARS, ratio=1.0, min_keep=2)
est = context.estimate(trimmed, TOOL_CHARS, 1.0)
check("裁后条数变少", len(trimmed) < len(long), f"{len(trimmed)} vs {len(long)}")
check("裁后落在预算内", est <= 3000, f"估 {est}")
check("system 永远留着", trimmed[0] is SYS)
check("丢掉条数对得上", dropped == len(long) - len(trimmed))

# 4 工具往返不能被劈开
mix = [SYS, {"role": "user", "content": "看下目录"},
       {"role": "assistant", "content": None,
        "tool_calls": [{"id": "c1", "type": "function",
                        "function": {"name": "list_dir", "arguments": "{}"}}]},
       {"role": "tool", "tool_call_id": "c1", "content": "文件A\n文件B"},
       {"role": "assistant", "content": "有两个文件。"},
       {"role": "user", "content": "再看一个"},
       {"role": "assistant", "content": "好的。"}]
small, dropped = context.fit(mix, 1200, 0, 1.0, min_keep=2)
roles = [m["role"] for m in small]
check("开头不是孤立的 tool 消息", roles[1] != "tool", str(roles))

# 5 极端预算也不返回空
tiny, _ = context.fit(chat(30), 50, TOOL_CHARS, 1.0, min_keep=2)
check("预算极小也留内容", len(tiny) >= 2, f"{len(tiny)} 条")

# 5c 配对净化：裁剪后不能残留「孤儿 tool」（对应 assistant 已被裁），否则兼容口 400
def _tc(*ids):
    return [{"id": i, "type": "function",
             "function": {"name": "x", "arguments": "{}"}} for i in ids]

mix_orphan = [
    SYS,
    {"role": "user", "content": "早期问题甲" + "啊" * 40},
    {"role": "assistant", "content": "早期回答甲" + "嗯" * 40},
    {"role": "assistant", "content": None, "tool_calls": _tc("c1")},
    {"role": "tool", "tool_call_id": "c1", "content": "结果一" + "啊" * 20},
    {"role": "assistant", "content": None, "tool_calls": _tc("c2")},
    {"role": "tool", "tool_call_id": "c2", "content": "结果二" + "啊" * 20},
    {"role": "user", "content": "最近问题乙" + "啊" * 40},
    {"role": "assistant", "content": "最近回答乙" + "嗯" * 40},
]
trim_o, _ = context.fit(mix_orphan, 250, 0, 1.0, min_keep=2)
asst_ids = {c["id"] for m in trim_o if m["role"] == "assistant"
            for c in (m.get("tool_calls") or [])}
orphans = [m for m in trim_o if m["role"] == "tool" and m["tool_call_id"] not in asst_ids]
check("裁剪后无孤儿 tool 消息", not orphans,
      str([m.get("tool_call_id") for m in orphans]))
leftover_tc = [c["id"] for m in trim_o if m["role"] == "assistant"
               for c in (m.get("tool_calls") or [])]
tool_ids = [m["tool_call_id"] for m in trim_o if m["role"] == "tool"]
check("留下的工具调用都有回传", all(i in tool_ids for i in leftover_tc),
      f"tc={leftover_tc} tool={tool_ids}")

# 5b 分层优先级：system（记忆/项目卡/前情）恒留，早期先裁，最近保底
sys_rich = {"role": "system",
            "content": "记忆与项目卡：" + "项" * 200}
msgs = [sys_rich]
for i in range(20):
    msgs.append({"role": "user", "content": f"早期问题 {i}" + "啊" * 30})
    msgs.append({"role": "assistant", "content": f"早期回答 {i}" + "嗯" * 30})
trim, dropped = context.fit(msgs, 1500, TOOL_CHARS, 1.0, min_keep=2)
check("超预算 system 高优先级段仍保留", trim[0] is sys_rich, str(trim[0].get("content"))[:20])
check("最近消息保底没被裁光", len(trim) - 1 >= 2, f"{len(trim)} 条")
check("早期消息被最先裁掉", dropped > 0, f"dropped={dropped}")
check("留下的是尾部最近几条",
      trim[-1].get("content") == msgs[-1].get("content"),
      str(trim[-1].get("content"))[:20])

# 6 校准
r = 1.0
for _ in range(12):
    r = context.calibrate(r, 150, 100)
check("校准会往真实比例收敛", 1.3 < r < 1.6, f"ratio={r}")
r2 = context.calibrate(1.0, 0, 100)
check("拿不到真实值就不动", r2 == 1.0)
r3 = context.calibrate(1.0, 10 ** 9, 1)
check("异常值被夹住", r3 <= context.RATIO_MAX, f"{r3}")

# 7 配置
cs = context.settings({"context": {"max_tokens": 64000, "reserve": 4000}})
check("预算 = 上限 - 预留", cs["budget"] == 60000, str(cs))
check("缺项有默认", cs["min_keep"] == 2)

print(f"\n上下文测试 {ok}/{ok + fail}: " + ("通过" if not fail else "有失败"))
sys.exit(1 if fail else 0)
