"""思考开关到底往请求里塞了什么的形状测试。

这一条是真机踩出来的：本地档 providers.local.thinking 是能力位（False），
老代码 `if thinking is not None and p.get("thinking")` 两个条件一与就把整段
跳过去了——界面上开也好关也好，发出去的 JSON 一模一样。所以这里不看"有没有
报错"，只看**请求体里到底有没有那个字段、值是几个**。
"""
import json
import sys
import urllib.request

sys.path.insert(0, r"D:\agent-shell")

from core import config as cfgmod
from core.client import LLMClient

PASS = FAIL = 0


def ok(cond, name):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ok   {name}")
    else:
        FAIL += 1
        print(f"  FAIL {name}")


class FakeResp:
    """够用的假响应：能迭代出 SSE 行就行，stream 里就是 for raw in resp。"""
    def __init__(self, lines):
        self.lines = lines

    def __iter__(self):
        return iter(self.lines)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def close(self):
        pass


SENT = {}


def install():
    def fake_urlopen(req, timeout=None):
        SENT["body"] = json.loads(req.data.decode("utf-8"))
        return FakeResp([
            b'data: {"choices":[{"delta":{"content":"\xe5\xa5\xbd"}}]}\n',
            b"data: [DONE]\n",
        ])
    urllib.request.urlopen = fake_urlopen


def run(provider: str, cap: bool, thinking):
    """发一次，返回真正的请求体。provider / 能力位 / 用户意图三者分开传。"""
    cfg = cfgmod.load()
    cfg["provider"] = provider
    p = cfg["providers"][provider]
    p["thinking"] = cap                    # 能力位：这家支不支持这个字段
    p["no_think"] = False
    SENT.clear()
    LLMClient(cfg).stream([{"role": "user", "content": "hi"}], [],
                          thinking=thinking)
    return SENT["body"]


def main():
    install()

    print("— 本机档：走模板变量 —")
    b = run("local", cap=False, thinking=True)
    ok(b.get("chat_template_kwargs") == {"enable_thinking": True},
       "开 → chat_template_kwargs.enable_thinking = True")
    ok("thinking" not in b, "不许同时塞 OpenAI 的 thinking 字段")
    b = run("local", cap=False, thinking=False)
    ok(b.get("chat_template_kwargs") == {"enable_thinking": False},
       "关 → 显式 False（不发等于模型自己决定，那就关不掉）")
    ok("thinking" not in b, "关的时候也不塞 thinking 字段")

    print("— 本机档：能力位写 False 也不能把开关吃掉（老 bug 的守门人）—")
    b = run("local", cap=False, thinking=True)
    ok("chat_template_kwargs" in b,
       "providers.local.thinking=False 是能力位，不该拦下模板变量")
    b = run("local", cap=True, thinking=False)
    ok(b.get("chat_template_kwargs") == {"enable_thinking": False},
       "能力位 True 时同样走模板变量，不走 thinking")

    print("— 云端：走 OpenAI 那套 —")
    b = run("deepseek", cap=True, thinking=True)
    ok(b.get("thinking") == {"type": "enabled"}, "开 → thinking.enabled")
    ok("chat_template_kwargs" not in b, "云端不许塞本机的模板变量")
    b = run("deepseek", cap=True, thinking=False)
    ok(b.get("thinking") == {"type": "disabled"},
       "关 → 显式 disabled（不然 DeepSeek 会偷偷想）")

    print("— 自动（None）：两边都不提 —")
    b = run("local", cap=False, thinking=None)
    ok("chat_template_kwargs" not in b and "thinking" not in b,
       "本机档 auto → 两个字段都不发")
    b = run("deepseek", cap=True, thinking=None)
    ok("thinking" not in b and "chat_template_kwargs" not in b,
       "云端 auto → 两个字段都不发")

    print("— 云端但能力位 False：老实不发 —")
    b = run("deepseek", cap=False, thinking=True)
    ok("thinking" not in b, "这家声明不支持，就不假装支持")

    print(f"\n思考开关形状测试 {PASS + FAIL}/{PASS + FAIL}，通过 {PASS}，失败 {FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
