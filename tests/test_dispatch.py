"""调度层测试：失败分类、只读缓存、超时、克制重试。

不联网、不起真模型：dispatch.run 支持注入 backend，用假后端记录调用次数、
按规则抛异常。缓存只对真实注册表后端生效，所以缓存用例把假工具注册进
REGISTRY，走 registry.call。判定只看结构化结果 {ok, kind, cached} 和后端被调几次。

跑法：venv\\Scripts\\python.exe tests\\test_dispatch.py
"""
import os
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.tools import dispatch, errors, registry    # noqa: E402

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


tmp = Path(tempfile.mkdtemp())
registry.configure({"work_dir": str(tmp), "access": "standard"})
dispatch.configure({"tools": {"scheduler": {"cache": True, "retry": True,
                                            "timeout": {"read": 0.1, "write": 120, "exec": 120}}}})
dispatch.clear_cache()


def reg_fake(name, fn, mode="read"):
    registry.REGISTRY[name] = registry.Tool(
        name, "测试假工具", {"type": "object", "properties": {}},
        fn, group="test", mode=mode, par=True)


def reg_fake_to(name, fn, mode="read", timeout=None):
    registry.REGISTRY[name] = registry.Tool(
        name, "测试假工具", {"type": "object", "properties": {}},
        fn, group="test", mode=mode, par=True, timeout=timeout)


# ---------- 1. 失败分类 ----------
print("— 异常类型归类 —")
chk("ValueError 归参数", errors.classify(ValueError("缺参"))[0] == errors.PARAM)
chk("TypeError 归参数", errors.classify(TypeError("类型"))[0] == errors.PARAM)
chk("PermissionError 归权限", errors.classify(PermissionError("拒绝"))[0] == errors.PERMISSION)
chk("FileNotFoundError 归找不到",
    errors.classify(FileNotFoundError("没文件"))[0] == errors.NOT_FOUND)
chk("TimeoutError 归超时", errors.classify(TimeoutError("等满"))[0] == errors.TIMEOUT)
chk("ConnectionError 归网络", errors.classify(ConnectionError("连不上"))[0] == errors.NETWORK)
chk("RuntimeError 归程序错", errors.classify(RuntimeError("崩了"))[0] == errors.RUNTIME)

# 补齐常见异常类型的显式归类（P1-1）
chk("CalledProcessError 归程序错",
    errors.classify(subprocess.CalledProcessError(1, ["x"]))[0] == errors.RUNTIME)
chk("FileExistsError 归程序错",
    errors.classify(FileExistsError("已存在"))[0] == errors.RUNTIME)
chk("IsADirectoryError 归找不到",
    errors.classify(IsADirectoryError("是目录"))[0] == errors.NOT_FOUND)
chk("BrokenPipeError 归网络",
    errors.classify(BrokenPipeError("管道断了"))[0] == errors.NETWORK)
# 可重试口径：命令错/已存在/目录不符不重试；管道断按网络可重试
chk("新归类不可重试口径",
    not errors.is_retryable(errors.RUNTIME)
    and not errors.is_retryable(errors.NOT_FOUND)
    and errors.is_retryable(errors.NETWORK))

# 第二轮 P1-2：分类边界逐类核对
chk("socket.gaierror 归网络",
    errors.classify(socket.gaierror("域名解析失败"))[0] == errors.NETWORK)
# socket.timeout 是内置 TimeoutError 的别名（同一对象），类型层无法区分，统一超时。
chk("socket.timeout 与 TimeoutError 同口径归超时",
    errors.classify(socket.timeout("socket 超时"))[0] == errors.TIMEOUT)
chk("subprocess.TimeoutExpired 归超时",
    errors.classify(subprocess.TimeoutExpired(["x"], 1))[0] == errors.TIMEOUT)
chk("UnicodeDecodeError 归程序错（非参数）",
    errors.classify(UnicodeDecodeError("utf-8", b"\xff", 0, 1, "解码错"))[0]
    == errors.RUNTIME)
chk("UnicodeDecodeError 不可重试",
    not errors.is_retryable(
        errors.classify(UnicodeDecodeError("utf-8", b"\xff", 0, 1, "x"))[0]))

print("— 错误文本兜底归类 —")
chk("文本『路径越界』归权限", errors.classify(None, "路径越界，不在工作目录内")[0] == errors.PERMISSION)
chk("文本『502』归网络", errors.classify(None, "502 bad gateway")[0] == errors.NETWORK)
chk("文本『超时』归超时", errors.classify(None, "请求超时")[0] == errors.TIMEOUT)
chk("文本『找不到文件』归找不到",
    errors.classify(None, "FileNotFoundError: 找不到文件")[0] == errors.NOT_FOUND)
chk("认不出的文本归程序错", errors.classify(None, "爆炸啦")[0] == errors.RUNTIME)
chk("文本『cannot open』归找不到",
    errors.classify(None, "cannot open /x/y.py")[0] == errors.NOT_FOUND)
chk("规则顺序：越界优先于找不到",
    errors.classify(None, "路径越界：文件不在工作目录内")[0] == errors.PERMISSION)
chk("只有超时/网络可重试",
    errors.is_retryable(errors.TIMEOUT) and errors.is_retryable(errors.NETWORK)
    and not errors.is_retryable(errors.PARAM) and not errors.is_retryable(errors.PERMISSION))

# ---------- 2. 只读缓存（走真实注册表后端） ----------
print("— 白名单只读工具命中缓存 —")
calls = {"n": 0}


def fake_read(**kw):
    calls["n"] += 1
    return "文件内容：一二三"


reg_fake("read_file", fake_read)
dispatch.clear_cache()
r1 = dispatch.run("read_file", {"path": "a.txt"})
r2 = dispatch.run("read_file", {"path": "a.txt"})
chk("第一次成功", r1["ok"] and r1["output"].startswith("文件内容"))
chk("第二次命中缓存", r2["cached"] is True and r2["output"] == r1["output"])
chk("后端只跑了一次", calls["n"] == 1, calls["n"])

print("— 非白名单工具不缓存 —")
calls["n"] = 0


def fake_web(**kw):
    calls["n"] += 1
    return "搜索结果"


reg_fake("web_search", fake_web)
dispatch.clear_cache()
for _ in range(2):
    dispatch.run("web_search", {"query": "x"})
chk("网络读工具两次都跑后端", calls["n"] == 2, calls["n"])

# ---------- 3. 文件改动使缓存失效 ----------
print("— 文件 mtime/size 变了缓存作废 —")
f = tmp / "hit.txt"
f.write_text("原版", encoding="utf-8")
calls["n"] = 0


def fake_file(**kw):
    calls["n"] += 1
    return f.read_text(encoding="utf-8")


reg_fake("list_dir", fake_file)
dispatch.clear_cache()
dispatch.run("list_dir", {"path": str(f)})
f.write_text("改后的内容，更长一点", encoding="utf-8")
time.sleep(0.02)
dispatch.run("list_dir", {"path": str(f)})
chk("文件改过后缓存失效重跑", calls["n"] == 2, calls["n"])

# ---------- 3b. 缓存口径收口（第二轮 P1-1） ----------
print("— 配置重载清旧缓存 —")
calls["n"] = 0
dispatch.clear_cache()
dispatch.run("read_file", {"path": "a.txt"})
chk("重载前已入缓存", calls["n"] == 1, calls["n"])
# configure 重载等同边界重置：旧只读缓存一并清掉，不沿用陈旧结果。
dispatch.configure({"tools": {"scheduler": {"cache": True, "retry": True,
                                            "timeout": {"read": 30, "write": 120, "exec": 120}}}})
dispatch.run("read_file", {"path": "a.txt"})
chk("重载配置后缓存不命中、后端重跑", calls["n"] == 2, calls["n"])

print("— 参数顺序无关命中同一条缓存 —")
calls["n"] = 0
dispatch.clear_cache()
dispatch.run("read_file", {"a": 1, "b": 2})
r_order = dispatch.run("read_file", {"b": 2, "a": 1})
chk("键序不同命中缓存", r_order["cached"] is True, r_order)
chk("参数顺序无关后端只跑一次", calls["n"] == 1, calls["n"])

print("— 禁用后旧缓存不放行 —")
calls["n"] = 0
dispatch.clear_cache()
dispatch.run("read_file", {"path": "a.txt"})
registry.DISABLED.add("read_file")
r_dis = dispatch.run("read_file", {"path": "a.txt"})
registry.DISABLED.discard("read_file")
chk("禁用不返回旧缓存", r_dis["cached"] is False, r_dis)
chk("禁用判权限类", r_dis["kind"] == errors.PERMISSION, r_dis)

print("— 未知工具不返回陈旧缓存 —")
# 先往缓存塞一条陈旧结果（模拟早先执行过），再把注册表对应条目移除。
dispatch.clear_cache()
dispatch._cache[("read_file", dispatch._args_key({"path": "ghost.txt"}))] = {
    "result": "陈旧旧结果", "stat": None, "at": time.time()}
registry.REGISTRY.pop("read_file", None)
r_unknown = dispatch.run("read_file", {"path": "ghost.txt"})
chk("未知工具不返陈旧缓存", r_unknown["cached"] is False, r_unknown)
chk("未知工具交后端闸门报错", r_unknown["ok"] is False, r_unknown)
chk("未知工具归参数类（KeyError）", r_unknown["kind"] == errors.PARAM, r_unknown)
# 恢复假工具，避免影响后续段
reg_fake("read_file", fake_read)
# 还原开头的短超时配置，后续超时段仍按 0.1s 判定。
dispatch.configure({"tools": {"scheduler": {"cache": True, "retry": True,
                                            "timeout": {"read": 0.1, "write": 120, "exec": 120}}}})

# ---------- 4. 超时（注入后端） ----------
print("— 工具等到上限归类超时 —")


def backend_slow(name, args):
    time.sleep(0.3)
    return "跑完了"


dispatch.clear_cache()
r = dispatch.run("read_file", {"path": "x.txt"}, backend=backend_slow)
chk("超时判失败", r["ok"] is False)
chk("超时类别", r["kind"] == errors.TIMEOUT, r["kind"])

# ---------- 4a. 工具级超时优先于 mode 档位 ----------
print("— 工具级超时覆盖调度档位 —")


def backend_slow_long(name, args):
    time.sleep(0.3)
    return "长超时回来"


reg_fake_to("img_gen", backend_slow_long, mode="exec", timeout=1.0)
dispatch.clear_cache()
r = dispatch.run("img_gen", {"prompt": "x"}, backend=backend_slow_long)
chk("工具级长超时放行", r["ok"] and "长超时" in r["output"], r)


def backend_slow_short(name, args):
    time.sleep(0.3)
    return "不该回来"


reg_fake_to("short_to", backend_slow_short, mode="exec", timeout=0.1)
r = dispatch.run("short_to", {}, backend=backend_slow_short)
chk("工具级短超时掐断", r["ok"] is False and r["kind"] == errors.TIMEOUT, r)

# 没给工具级：exec 档回退到配置档位（这里 120s，后端睡 0.3s 应成功）
reg_fake_to("no_to", backend_slow_short, mode="exec", timeout=None)
r = dispatch.run("no_to", {}, backend=backend_slow_short)
chk("缺省回退档位", r["ok"], r)

# ---------- 4b. 挂起等人工具不套调度限时 ----------
print("— ask_user 等人超过 read 档限时也不被掐 —")
# read 档限时仍是 0.1s；ask_user 属于 _NO_DEADLINE，后端睡 0.3s 也得完整返回，
# 不能被 30s/0.1s 的只读超时当成超时丢弃（真机上提问等人被 30s 截胡的回归）。
calls["n"] = 0


def backend_ask(name, args):
    calls["n"] += 1
    time.sleep(0.3)
    return "用户选择了：A. 覆盖旧文件（推荐）"


dispatch.clear_cache()
r = dispatch.run("ask_user", {"question": "选哪个？", "options": ["A", "B"]},
                 backend=backend_ask)
chk("等人工具不被调度限时掐断", r["ok"] and "用户选择了" in r["output"], r)
chk("等人工具返回耗时超过 read 限时", r["elapsed"] >= 0.3, r["elapsed"])
chk("等人工具不算超时类", r["kind"] != errors.TIMEOUT, r["kind"])

# ---------- 5. 克制重试（注入后端） ----------
print("— 瞬时网络错重试一次，第二次成功 —")
state = {"n": 0}


def backend_flaky(name, args):
    state["n"] += 1
    if state["n"] == 1:
        raise ConnectionError("连接被拒绝")
    return "第二次连上了"


dispatch.clear_cache()
r = dispatch.run("list_dir", {"path": "."}, backend=backend_flaky)
chk("重试后成功", r["ok"] and r["output"] == "第二次连上了", r)
chk("后端跑了两次（重试 1 次）", state["n"] == 2, state["n"])

print("— 参数错不重试 —")
state["n"] = 0


def backend_param(name, args):
    state["n"] += 1
    raise ValueError("缺少必填参数")


dispatch.clear_cache()
r = dispatch.run("list_dir", {"path": "."}, backend=backend_param)
chk("参数错判失败", r["ok"] is False and r["kind"] == errors.PARAM, r)
chk("参数错只跑一次", state["n"] == 1, state["n"])

print("— 关掉重试后网络错也不重试 —")
dispatch.configure({"tools": {"scheduler": {"retry": False, "cache": True,
                                            "timeout": {"read": 30, "write": 120, "exec": 120}}}})
state["n"] = 0
dispatch.clear_cache()
r = dispatch.run("list_dir", {"path": "."}, backend=backend_flaky)
chk("重试关：网络错失败", r["ok"] is False and r["kind"] == errors.NETWORK, r)
chk("重试关：后端只跑一次", state["n"] == 1, state["n"])
dispatch.configure({"tools": {"scheduler": {"retry": True, "cache": True,
                                            "timeout": {"read": 30, "write": 120, "exec": 120}}}})

print("— 连续两次网络错耗尽重试 —")
state["n"] = 0


def backend_net_down(name, args):
    state["n"] += 1
    raise ConnectionError("连接被拒绝，第二次也连不上")


dispatch.clear_cache()
r = dispatch.run("list_dir", {"path": "."}, backend=backend_net_down)
chk("耗尽重试仍失败", r["ok"] is False, r)
chk("后端跑满两次（重试 1 次）", state["n"] == 2, state["n"])
chk("kind 保留网络类", r["kind"] == errors.NETWORK, r)

print("— 路径不存在时缓存失效重跑 —")
calls["n"] = 0
ghost = tmp / "no_such_file.txt"
dispatch.clear_cache()
dispatch.run("read_file", {"path": str(ghost)})
chk("首次不存在也入缓存占位", calls["n"] == 1, calls["n"])
# 文件仍不存在：stat=None 条目按无路径口径算新鲜，不重复报错重跑；
# 落地后再跑，mtime/size 出现变化触发失效重跑。
ghost.write_text("后来建好了", encoding="utf-8")
time.sleep(0.02)
dispatch.run("read_file", {"path": str(ghost)})
chk("文件落地后缓存失效重跑", calls["n"] == 2, calls["n"])

print(f"\n调度层测试 {OK}/{OK + BAD}" + ("：通过" if BAD == 0 else "：有失败"))
sys.exit(0 if BAD == 0 else 1)
