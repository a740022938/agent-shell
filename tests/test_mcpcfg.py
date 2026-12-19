"""MCP 配置层测试：校验 / 规范化 / 增删改名 / 权限表 / 探测。

界面只是壳，真正怕出错的是这一层——写错一个键，整台 server 就静默不加载。
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import mcpcfg  # noqa: E402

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


print("— 校验 —")
good = {"command": "python.exe", "args": ["a.py"], "mode": "read", "timeout": 60}
chk("正常配置通过", mcpcfg.validate("demo", good) == "", mcpcfg.validate("demo", good))
chk("名字不能空", "名字不能为空" in mcpcfg.validate("", good))
chk("名字不能带空格", "只能" in mcpcfg.validate("my server", good))
chk("名字不能带斜杠", "只能" in mcpcfg.validate("a/b", good))
chk("名字太长也不行", "只能" in mcpcfg.validate("x" * 40, good))
chk("点横杠下划线都行", mcpcfg.validate("my.srv-1_a", good) == "")
chk("命令不能空", "命令不能为空" in mcpcfg.validate("d", {"command": "  "}))
chk("默认权限要合法", "默认权限" in mcpcfg.validate("d", dict(good, mode="admin")))
chk("超时得是数字", "数字" in mcpcfg.validate("d", dict(good, timeout="好久")))
chk("超时不能太大", "1～3600" in mcpcfg.validate("d", dict(good, timeout=99999)))
chk("超时不能是负数", "1～3600" in mcpcfg.validate("d", dict(good, timeout=-5)))
chk("工具权限写错要报",
    "权限写错了" in mcpcfg.validate("d", dict(good, tool_modes={"x": "跑"})))
chk("工具权限对就行",
    mcpcfg.validate("d", dict(good, tool_modes={"x": "write"})) == "")
chk("参数得是列表", "一行一个" in mcpcfg.validate("d", dict(good, args="a.py")))
chk("allow 得是列表", "allow" in mcpcfg.validate("d", dict(good, allow="t1")))

print("— 规范化 —")
c = mcpcfg.clean({"command": " p.exe ", "args": [" a ", "", "  ", "b"],
                  "mode": "乱写", "timeout": "90", "enabled": 0,
                  "tool_modes": {"x": "write", "y": "错的"}, "desc": "  说 明  "})
chk("命令去空白", c["command"] == "p.exe", c)
chk("参数去空行", c["args"] == ["a", "b"], c)
chk("非法权限回落只读", c["mode"] == "read", c)
chk("超时转成整数", c["timeout"] == 90, c)
chk("enabled 转 bool", c["enabled"] is False, c)
chk("坏的工具权限被丢掉", c["tool_modes"] == {"x": "write"}, c)
chk("说明去空白", c["desc"] == "说 明", c)
chk("空的可选字段不写进去", "cwd" not in c and "env" not in c, c)
chk("超时溢出会被夹住",
    mcpcfg.clean({"command": "x", "timeout": 99999})["timeout"] == 3600)
chk("扩展字段原样保留",
    mcpcfg.clean({"command": "x", "custom": 1}).get("custom") == 1)

print("— 增删改名 —")
cfg = {"mcp": {"servers": {"a": {"command": "x"}, "b": {"command": "y"}}}}
mcpcfg.put(cfg, "a", {"command": "z", "mode": "write"})
chk("put 覆盖同名", cfg["mcp"]["servers"]["a"]["command"] == "z")
chk("put 会顺手规范化", cfg["mcp"]["servers"]["a"]["mode"] == "write")
mcpcfg.put(cfg, "c", {"command": "w"})
chk("put 新增", "c" in cfg["mcp"]["servers"])
mcpcfg.drop(cfg, "b")
chk("drop 删掉", "b" not in cfg["mcp"]["servers"])
mcpcfg.rename(cfg, "a", "aa")
chk("rename 换键", "aa" in cfg["mcp"]["servers"] and "a" not in cfg["mcp"]["servers"])
chk("rename 内容跟着走", cfg["mcp"]["servers"]["aa"]["command"] == "z")
mcpcfg.rename(cfg, "不存在", "x")
chk("rename 不存在不动", "不存在" not in cfg["mcp"]["servers"])
chk("servers_of 空配置也给 dict", mcpcfg.servers_of({}) == {})
chk("servers_of 坏值也不炸", mcpcfg.servers_of({"mcp": {"servers": "xx"}}) == {})
chk("new_name 避开重名", mcpcfg.new_name(["server", "server2"]) == "server3",
    mcpcfg.new_name(["server", "server2"]))

print("— 列表摘要 —")
s = mcpcfg.summary({"command": "D:\\a\\python.exe", "mode": "write",
                    "tool_modes": {"x": "write", "y": "read"}})
chk("摘要显示程序名", "python.exe" in s, s)
chk("摘要显示档位", "标准" in s, s)
chk("摘要显示单独提权数", "2 个" in s, s)
chk("停用的会说停用", "已停用" in mcpcfg.summary({"enabled": False}), )
chk("没命令也说得清", "没配命令" in mcpcfg.summary({}), mcpcfg.summary({}))

print("— 权限表 —")
spec = {"mode": "read", "tool_modes": {"click": "write"}}
tools = [{"name": "open", "description": "打开"}, {"name": "click", "description": "点"}]
rows = mcpcfg.tool_modes_table(spec, tools)
chk("按默认档填", dict((n, m) for n, m, _ in rows)["open"] == "read")
chk("个别提权保住", dict((n, m) for n, m, _ in rows)["click"] == "write")
chk("说明带出来", rows[0][2] == "打开")
rows2 = mcpcfg.tool_modes_table(spec, None)
chk("没探测时只列配过的", [n for n, _, _ in rows2] == ["click"], rows2)

spec2 = {"mode": "read"}
mcpcfg.apply_tool_modes(spec2, [("a", "read", ""), ("b", "write", "")])
chk("和默认一样的就不记", spec2["tool_modes"] == {"b": "write"}, spec2)
mcpcfg.apply_tool_modes(spec2, [("b", "read", "")])
chk("改回默认就把记录删掉", spec2["tool_modes"] == {}, spec2)

print("— 探测 —")
spec = {"command": sys.executable,
        "args": [str(ROOT / "mcp" / "demo_server.py")], "timeout": 30}
tools, err = mcpcfg.discover("demo", spec, ROOT / "data" / "logs")
chk("能探测到 demo 工具", not err and len(tools) >= 1, (err, tools))
chk("探测结果带名字", tools and tools[0].get("name"), tools[:1])
bad_tools, bad_err = mcpcfg.discover("nope", {"command": str(ROOT / "nope.exe")},
                                     ROOT / "data" / "logs")
chk("起不来的不抛异常", bad_tools == [] and bad_err, bad_err)

print()
print(f"MCP 配置测试 {ok}/{ok + fail}" + ("" if not fail else f"，失败：{fails}"))
sys.exit(0 if not fail else 1)
