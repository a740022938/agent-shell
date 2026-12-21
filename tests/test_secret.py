"""密钥打码：回执出门前抹一道、会话落盘前抹一道。

为什么专门一个测试：这东西一坏就是"悄悄把 key 发到云上"，而它坏的时候什么都没发生——
没有报错、界面照常。所以每一条都得拿实物验：真的 key 长什么样、抹完长什么样、
正常文本有没有被误伤、会话文件里到底还有没有明文。
"""
import json
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import config, secret, store  # noqa: E402
from core.session import Session  # noqa: E402

ok = fail = 0
fails = []


def chk(name, cond, extra=""):
    global ok, fail
    if cond:
        ok += 1
        print("  ok  " + name)
    else:
        fail += 1
        fails.append(name)
        print("  FAIL " + name + (f"  {extra}" if extra else ""))


CFG = config.load()
KEYS = secret.known(CFG)
REAL = next((k for k in KEYS if k.startswith("sk-")), "")
FAKE = "sk-" + "a1b2c3d4e5f6" * 3            # 39 位，格式对、肯定不是配置里那把

print("— 认得出密钥 —")
out, n = secret.scrub(f"OPENAI_API_KEY={FAKE}")
chk("sk 长串被抹", FAKE not in out and n == 1, out)
chk("抹完留前 6 位", "sk-a1b…" in out, out)
chk("抹完标了长度", "39 位" in out and "已打码" in out, out)

out, n = secret.scrub('{"provider":"x","api_key":"%s"}' % FAKE)
chk("JSON 字段值被抹（字段名留着）", "api_key" in out and FAKE not in out, out)

out, n = secret.scrub("Authorization: Bearer abcdefghijklmnop12345")
chk("Bearer 令牌被抹（Bearer 留着）", "Bearer" in out and "abcdefghijklmnop12345" not in out, out)

out, n = secret.scrub("token: ghp_A1b2C3d4E5f6G7h8I9j0k1l2")
chk("GitHub 令牌被抹", "ghp_A1b2C3d4E5f6G7h8I9j0k1l2" not in out and n == 1, out)

out, n = secret.scrub("aws_access_key_id = AKIAIOSFODNN7EXAMPLE")
chk("AWS 访问键被抹", "AKIAIOSFODNN7EXAMPLE" not in out and n >= 1, out)

out, n = secret.scrub("key=AIza" + "B" * 35)
chk("Google 密钥被抹", "AIza" + "B" * 35 not in out and n >= 1, out)

print("— 不误伤 —")
keep = [
    r"D:\AI-Models\sk-learn-pipeline\run.py",
    "sk-local 是本地占位符",
    "这是一段中文，讲了半天密钥该怎么存，但一个密钥都没有。",
    "sha256: 9f2c8e1d4b7a5c3e0f1d2b4a6c8e0f1d",
    "时间 2026-12-21 22:50，模型 deepseek-flash，帧率 25.0fps",
]
for t in keep:
    o, k = secret.scrub(t)
    chk(f"原样不动：{t[:22]}", o == t and k == 0, o)

o1, _ = secret.scrub(f"a {FAKE} b")
o2, n2 = secret.scrub(o1)
chk("抹两遍跟抹一遍一样（幂等）", o1 == o2 and n2 == 0, o2)
chk("空值不炸", secret.scrub("") == ("", 0) and secret.scrub(None) == (None, 0))

print("— 配置里真在用的那把 —")
chk("从配置里收到了真 key", bool(KEYS), KEYS)
chk("占位符 sk-local 不算密钥", all(not k.endswith("local") for k in KEYS), KEYS)
if REAL:
    out, n = secret.scrub(f'{{"api_key":"{REAL}","model":"deepseek-flash"}}', KEYS)
    chk("配置里那把整串被抹", REAL not in out and n >= 1, out)
    chk("抹完还看得出是哪个服务前缀", REAL[:6] in out, out)
else:
    chk("（没配 sk- 开头的 key，跳过整串替换）", True)

deep = secret.scrub_deep({"a": [FAKE, {"b": f"Bearer {'c' * 20}"}], "n": 3}, KEYS)
chk("嵌套 dict / list 全过一遍",
    FAKE not in json.dumps(deep, ensure_ascii=False)
    and "c" * 20 not in json.dumps(deep, ensure_ascii=False)
    and deep["n"] == 3, deep)

print("— 接到壳上 —")
from core.agent import Agent  # noqa: E402

a = Agent.__new__(Agent)
a.__dict__["_secrets"] = KEYS
hidden = Agent._hide_secrets(a, f"文件里写着 {FAKE} 这一串", "read_file")
chk("回执出口把 key 抹掉", FAKE not in hidden, hidden)
chk("抹过会交代一句", "已打码" in hidden and "别照着抄原文" in hidden, hidden[-40:])
same = Agent._hide_secrets(a, "一切正常，没有密钥", "read_file")
chk("没密钥的回执一字不改", same == "一切正常，没有密钥", same)

tmp = Path(tempfile.mkdtemp(prefix="secrettest-"))
bak = store._dir()
try:
    store._dir = lambda: tmp
    s = Session()
    s.add_user("帮我看看配置")
    s.add_assistant(f"你的 key 是 {REAL or FAKE}，模型 deepseek-flash")
    p = store.save(s)
    raw = p.read_text(encoding="utf-8")
    chk("会话落盘里没有明文 key", (REAL or FAKE) not in raw, raw[:120])
    chk("会话落盘里正文还在（不是把整段删了）", "deepseek-flash" in raw, raw[:120])
    back = store.load(s.id)
    chk("读回来还能用", back.id == s.id and len(back.messages) >= 2, len(back.messages))
finally:
    store._dir = bak
    shutil.rmtree(tmp, ignore_errors=True)

print(f"\n密钥打码 {ok}/{ok + fail}:", "通过" if not fail else "失败：" + "、".join(fails))
sys.exit(0 if not fail else 1)
