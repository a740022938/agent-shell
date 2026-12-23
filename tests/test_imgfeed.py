"""截图回灌测试：工具回传的图，模型下一轮真能看到，而且只看到一轮。

不起真模型、不起真浏览器——假 client 记账每次请求发了什么，
假工具直接吐一个 [[attach:att://id]] 标记，验 agent 怎么处理它。
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import config, events, tools                       # noqa: E402
from core.agent import Agent                                 # noqa: E402
from core.tools import registry as treg                      # noqa: E402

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


AID = "0123456789abcdef"          # 假附件 id，形状要像真的（16 位十六进制）

treg.REGISTRY["fake_shot"] = treg.Tool(
    "fake_shot", "假装截了张图",
    {"type": "object", "properties": {}},
    lambda **kw: f"截图已存：C:\\tmp\\a.png\n[[attach:att://{AID}]]",
    False, "general", "read")
treg.REGISTRY["fake_ping"] = treg.Tool(
    "fake_ping", "假装干点别的",
    {"type": "object", "properties": {}},
    lambda **kw: "pong",
    False, "general", "read")

SCRIPT = [
    ({"content": "我截个图。"}, [{"id": "c1", "type": "function",
                                "function": {"name": "fake_shot", "arguments": "{}"}}]),
    ({"content": "再确认一下。"}, [{"id": "c2", "type": "function",
                                  "function": {"name": "fake_ping", "arguments": "{}"}}]),
    ({"content": "看清楚了，是浅灰底。"}, []),
]


class FakeClient:
    """按剧本走，同时把每次收到的 messages 原样记下来。"""

    def __init__(self):
        self.requests = []

    def stream(self, messages, schemas=None, on_delta=None, should_stop=None,
               on_usage=None, thinking=None, on_reasoning=None, on_metrics=None):
        self.requests.append(json.loads(json.dumps(messages, default=str)))
        text, calls = SCRIPT[min(len(self.requests) - 1, len(SCRIPT) - 1)]
        if on_delta and text.get("content"):
            on_delta(text["content"])       # 界面上总得看见字在流
        return text.get("content"), calls


def run(script_index_ok=True):
    """跑一轮 agent，返回 (假 client, 事件列表)。"""
    cfg = config.load()
    cfg["provider"] = "mock"
    cfg.setdefault("providers", {})["mock"] = {
        "label": "mock", "model": "fake", "api_key": "x",
        "base_url": "http://127.0.0.1:1/v1", "temperature": 0,
        "request_timeout": 10,
        "model_caps": {"fake": {"tools": True, "vision": VISION}},
    }
    cfg["max_steps"] = 4
    treg.configure(cfg)

    got = []
    a = Agent(cfg, got.append)
    a.client = FakeClient()
    a.add_user("截个图看看这页什么样")
    a.run()
    return a.client, got


def parts_of(req, role="user"):
    """把某次请求里某个角色的所有 content 摊平。"""
    out = []
    for m in req:
        if m.get("role") != role:
            continue
        c = m.get("content")
        out.extend(c if isinstance(c, list) else [{"type": "text", "text": c or ""}])
    return out


def imgs_of(req):
    return [p["image_url"]["url"] for p in parts_of(req) if p.get("type") == "image_url"]


VISION = True
print("— 能看图的模型 —")
cl, got = run()
reqs = cl.requests
chk("跑了三步", len(reqs) == 3, len(reqs))
chk("第一次请求还没图", imgs_of(reqs[0]) == [], imgs_of(reqs[0]))
chk("截图后下一轮带上了图", imgs_of(reqs[1]) == [f"att://{AID}"], imgs_of(reqs[1]))
chk("图挂在 user 消息里", any(m.get("role") == "user"
                             and isinstance(m.get("content"), list)
                             and any(p.get("type") == "image_url"
                                     for p in m["content"] if isinstance(p, dict))
                             for m in reqs[1]))
tool_msgs = [m for m in reqs[1] if m.get("role") == "tool"]
chk("回灌给模型的工具结果是文字", all(isinstance(m.get("content"), str) for m in tool_msgs),
    [type(m.get("content")).__name__ for m in tool_msgs])
chk("标记没漏进 prompt",
    all("[[attach:" not in (m.get("content") or "") for m in tool_msgs),
    [m.get("content") for m in tool_msgs])
chk("再下一轮图已经撤了", imgs_of(reqs[2]) == [], imgs_of(reqs[2]))
chk("但图句话还在历史里", any("截图已存" in str(m.get("content")) for m in reqs[2]))
res = [e for e in got if e["type"] == events.TOOL_RESULT]
chk("事件里的输出也干净", all("[[attach:" not in (e.get("output") or "") for e in res))
chk("工具确实调了两个", [e["name"] for e in res] == ["fake_shot", "fake_ping"],
    [e["name"] for e in res])
img_ev = [e for e in got if e["type"] == events.IMAGE]
chk("回传图推给界面（能看图档）", len(img_ev) == 1 and img_ev[0]["images"] == [AID],
    str(img_ev))

VISION = False
print("— 不看图的模型 —")
cl, got = run()
reqs = cl.requests
chk("全程没有图", all(imgs_of(r) == [] for r in reqs), [imgs_of(r) for r in reqs])
flat = json.dumps(reqs[1], ensure_ascii=False)
chk("告诉模型有几张图没看", "不能看图" in flat and "1 张图" in flat, flat[-300:])
chk("标记照样剥掉", "[[attach:" not in flat)
img_ev0 = [e for e in got if e["type"] == events.IMAGE]
chk("回传图照样推给界面（不能看图档）",
    len(img_ev0) == 1 and img_ev0[0]["images"] == [AID], str(img_ev0))

print(f"\n截图回灌测试 {OK}/{OK + BAD}"
      + ("" if not BAD else "：有失败"))
sys.exit(0 if not BAD else 1)
