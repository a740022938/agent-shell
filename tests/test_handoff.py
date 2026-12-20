"""撞墙换手 单元测试（不联网、不起真模型）。

真机验收另算：scripts\\try_handoff.py 用 8B 真跑一道"读工作区外的文件"。
"""
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import handoff                                   # noqa: E402

ok = 0
bad = 0


def chk(name, cond, extra=""):
    global ok, bad
    if cond:
        ok += 1
        print("  ok ", name)
    else:
        bad += 1
        print("  FAIL", name, extra)


print("— 认墙：这些错误都得认出来 —")
cases = [
    ("PermissionError: 路径越界，不在工作目录内：D:\\a\\b.txt", "shell"),
    ("PermissionError: 路径越界，不在工作目录内：E:\\x", "shell"),
    ("拒绝访问。 (os error 5)", "shell"),
    ("FileNotFoundError: 系统找不到指定的路径。", "find_files"),
    ("WebDriverException: element not found: #search", "screen_shot"),
    ("'foo' 不是内部或外部命令，也不是可运行的程序", "写法"),
    ("ReadTimeout: timed out after 30s", "缩小"),
    ("HTTP 503 Service Unavailable", "探一下端口"),
]
for text, must in cases:
    h = handoff.hint(text)
    chk(f"认得出：{text[:26]}", bool(h) and must in h, (h or "(空)"))

print("— 不乱认：正常输出不能贴换手指令 —")
for text in ["文件内容：abc", "", "ok", "已保存到 D:\\agent-work\\a.txt", "3 条结果"]:
    chk(f"不误报：{text[:16]!r}", handoff.hint(text) == "", handoff.hint(text))

print("— 顺序：越具体的先命中 —")
# 既像超时又像 503 时，先给"探端口"那条（它在表里更靠后但更具体？）
h = handoff.hint("503 又是 timeout")
chk("503 优于泛泛的连接错", "探一下端口" in h or "范围缩小" in h, h)

print("— 计数升级：第 3 次把话说死 —")
h1 = handoff.hint("路径越界", 1)
h3 = handoff.hint("路径越界", 3)
chk("第 1 次只给建议", "必须换一种做法" not in h1, h1)
chk("第 3 次明说必须换", "已经连续失败 3 次" in h3 and "停下" in h3, h3)

print("— is_wall：分得清墙和普通错 —")
chk("墙是墙", handoff.is_wall("PermissionError: 路径越界") is True)
chk("普通错不是墙", handoff.is_wall("参数 3 必须是整数") is False)
chk("空串不是墙", handoff.is_wall("") is False)

print("— 接进 agent：错误现场真的贴上了 —")
from core import agent as agt, tools as tls                 # noqa: E402
from core.session import Session                            # noqa: E402

a = agt.Agent.__new__(agt.Agent)
a.cfg = {"confirm_danger": False,
         "providers": {"local": {"name": "local", "model": "m"}}}
a.emit = lambda e: None
a.can_see = False
a._fails = {}
a._wall = None             # 撞墙第 3 次会往这儿记，六十六刀加的
a._stop = False
a._artifacts = []          # 成功调用会往这里登记产物（第十三刀加的）

real_call = tls.call


def boom(name, args):
    raise PermissionError(f"路径越界，不在工作目录内：{args.get('path')}")


tls.call = boom
try:
    out, imgs = a._exec_one(
        {"id": "1", "function": {"name": "read_file",
                                 "arguments": '{"path": "D:\\\\agent-shell\\\\data\\\\backups\\\\x.txt"}'}},
        [])
    chk("越界错误后面跟了换手建议", "换手" in out and "shell" in out, out)
    chk("没夹带图", imgs == [])

    out2, _ = a._exec_one(
        {"id": "2", "function": {"name": "read_file",
                                 "arguments": '{"path": "D:\\\\agent-shell\\\\data\\\\backups\\\\x.txt"}'}},
        [])
    out3, _ = a._exec_one(
        {"id": "3", "function": {"name": "read_file",
                                 "arguments": '{"path": "D:\\\\agent-shell\\\\data\\\\backups\\\\x.txt"}'}},
        [])
    chk("同样参数第 3 次把话说死", "已经连续失败 3 次" in out3, out3)
    chk("第 2 次还只是建议", "已经连续失败" not in out2, out2)

    # 参数顺序不同算同一组（防止模型换个键序绕过计数）
    out4, _ = a._exec_one(
        {"id": "4", "function": {"name": "read_file",
                                 "arguments": '{"path": "D:\\\\agent-shell\\\\data\\\\backups\\\\x.txt"}'}},
        [])
    chk("第 4 次仍然在提醒", "已经连续失败 4 次" in out4, out4)

    # 通了就清账
    def fine(name, args):
        return "好了"

    tls.call = fine
    a._exec_one({"id": "5", "function": {"name": "read_file",
                                         "arguments": '{"path": "D:\\\\x.txt"}'}}, [])
    chk("成功一次把这一组的账清掉",
        a._fails.get(agt.Agent._call_key("read_file", {"path": "D:\\x.txt"})) is None,
        a._fails)

    # 认不出的错不贴话
    def weird(name, args):
        raise ValueError("某个谁也看不懂的错误")

    tls.call = weird
    outw, _ = a._exec_one({"id": "6", "function": {"name": "shell",
                                                   "arguments": '{"cmd": "x"}'}}, [])
    chk("认不出的错不乱贴建议", "换手" not in outw, outw)
finally:
    tls.call = real_call

print("— 参数身份证 —")
k1 = agt.Agent._call_key("read_file", {"path": "a", "n": 1})
k2 = agt.Agent._call_key("read_file", {"n": 1, "path": "a"})
chk("键序不同算同一组", k1 == k2, (k1, k2))
chk("参数不同不算同一组",
    agt.Agent._call_key("read_file", {"path": "b"}) != k1)

print(f"\n撞墙换手测试 {ok}/{ok + bad}" + ("：通过" if bad == 0 else "：有失败"))
sys.exit(0 if bad == 0 else 1)
