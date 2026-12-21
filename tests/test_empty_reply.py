"""空回熔断测试：模型一轮既没出正文、也没调工具，不能落空气泡。

不起真模型、不起真网络——假 client 按剧本返回空正文 / 正常正文，
验 agent：第一次空回限次补一句回灌，补不回就落说明句，对话里不留空白。
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import config, tools                       # noqa: E402
from core.agent import Agent                         # noqa: E402
from core.session import Session                     # noqa: E402
from core.tools import registry as treg              # noqa: E402

OK = 0
BAD = 0


def chk(name, cond, detail=""):
    global OK, BAD
    if cond:
        OK += 1
        print(f"  ok  {name}")
    else:
        BAD += 1
        print(f"  FAIL {name}  {detail}")


class FakeClient:
    """按剧本走，记下每次收到的 messages。"""

    def __init__(self, script):
        self.script = script
        self.requests = []

    def stream(self, messages, schemas=None, on_delta=None, should_stop=None,
               on_usage=None, thinking=None, on_reasoning=None, on_metrics=None):
        self.requests.append(json.loads(json.dumps(messages, default=str)))
        text, calls = self.script[min(len(self.requests) - 1, len(self.script) - 1)]
        if on_delta and text:
            on_delta(text)
        return text, calls


def run(script):
    cfg = config.load()
    cfg["provider"] = "mock"
    cfg.setdefault("providers", {})["mock"] = {
        "label": "mock", "model": "fake", "api_key": "x",
        "base_url": "http://127.0.0.1:1/v1", "temperature": 0,
        "request_timeout": 10,
        "model_caps": {"fake": {"tools": True, "vision": False}},
    }
    cfg["max_steps"] = 4
    treg.configure(cfg)

    got = []
    sess = Session()
    a = Agent(cfg, got.append, session=sess)
    a.client = FakeClient(script)
    a.add_user("随便问一句，看它怎么回")
    a.run()
    return a, sess


def last_assistant(sess):
    for m in reversed(sess.messages):
        if m.get("role") == "assistant":
            return m.get("content") or ""
    return ""


def has_nudge(req):
    """第二次请求里有没有回灌那条「上一条没出正文」的提示。"""
    for m in req:
        if m.get("role") == "user" and "上一条既没返回正文" in (m.get("content") or ""):
            return True
    return False


print("— 连续空回：补一次仍空，落说明句，不落空气泡 —")
a, sess = run([("", []), ("", [])])
reqs = a.client.requests
chk("只补了一次就收尾", len(reqs) == 2, len(reqs))
chk("空回后回灌了补一句提示", has_nudge(reqs[1]), reqs[1][-1])
chk("重试计数用满一次", a._empty_retries == 1, a._empty_retries)
last = last_assistant(sess)
chk("最终落的是说明句", "没返回正文" in last, last)
chk("没落空气泡", last.strip() != "", last)

print("— 补一次就回字：正常正文照常落盘 —")
a, sess = run([("", []), ("你好，这是回答。", [])])
reqs = a.client.requests
chk("补一次后正常收尾", len(reqs) == 2, len(reqs))
chk("回灌过补一句提示", has_nudge(reqs[1]), reqs[1][-1])
last = last_assistant(sess)
chk("落的是正常正文", last == "你好，这是回答。", last)
chk("没出现兜底说明句", "没返回正文" not in last, last)

print(f"\n空回熔断测试 {OK}/{OK + BAD}"
      + ("" if not BAD else "：有失败"))
sys.exit(0 if not BAD else 1)
