"""K2 工具入参校验：必填 / 类型 / 枚举，脏参数拦在进函数之前。"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.tools import registry as treg  # noqa: E402
from core.tools.validate import validate  # noqa: E402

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


PARAMS = {
    "type": "object",
    "properties": {
        "path": {"type": "string", "description": "路径"},
        "limit": {"type": "integer", "description": "条数"},
        "mode": {"type": "string", "enum": ["read", "write"]},
        "flag": {"type": "boolean"},
        "items": {"type": "array"},
        "meta": {"type": "object"},
    },
    "required": ["path"],
}

print("入参校验测试")

# 1 必填缺失
errs = validate(PARAMS, {"limit": 5})
check("缺必填报缺", any("path" in e for e in errs), str(errs))

# 2 必填给 None 也算缺
errs = validate(PARAMS, {"path": None})
check("必填空值也算缺", any("path" in e for e in errs), str(errs))

# 2b 可选参数显式 None 视为未提供，放行不报错
errs = validate(PARAMS, {"path": "x", "limit": None, "mode": None, "flag": None})
check("可选空值放行", errs == [], str(errs))

# 3 类型不符
errs = validate(PARAMS, {"path": ["a"]})
check("字符串收到数组报错", any("path" in e for e in errs), str(errs))
errs = validate(PARAMS, {"path": "x", "limit": True})
check("整数收到布尔报错", any("limit" in e for e in errs), str(errs))
# 可选参数传错类型仍拦（None 放行不波及正常校验）
errs = validate(PARAMS, {"path": "x", "limit": "abc"})
check("整数串不可转仍报错", any("limit" in e for e in errs), str(errs))

# 4 数字串宽松转
args = {"path": "x", "limit": "12"}
errs = validate(PARAMS, args)
check("数字串转成整数", errs == [] and args["limit"] == 12, str(errs))

# 5 枚举越界 / 合法
errs = validate(PARAMS, {"path": "x", "mode": "delete"})
check("枚举越界报错", any("mode" in e for e in errs), str(errs))
errs = validate(PARAMS, {"path": "x", "mode": "write"})
check("合法枚举通过", errs == [], str(errs))

# 6 多余参数不拦
errs = validate(PARAMS, {"path": "x", "zzz": 1})
check("多余参数放行", errs == [], str(errs))

# 6b 布尔 / 数组 / 对象严格判（不做类型宽松转换）
errs = validate(PARAMS, {"path": "x", "flag": "yes"})
check("布尔收到字符串报错", any("flag" in e for e in errs), str(errs))
errs = validate(PARAMS, {"path": "x", "items": "not-list"})
check("数组收到字符串报错", any("items" in e for e in errs), str(errs))
errs = validate(PARAMS, {"path": "x", "meta": ["a"]})
check("对象收到数组报错", any("meta" in e for e in errs), str(errs))
errs = validate(PARAMS, {"path": "x", "items": ["a", "b"], "meta": {"k": 1},
                         "flag": True})
check("数组/对象/布尔合法通过", errs == [], str(errs))

# 7 空说明书
check("空说明书不报错", validate({}, {"a": 1}) == [])

# 8 链路：注册临时工具，call 先校验再进函数
def _fake(path, limit=10, mode="read", flag=False):
    return f"ok {path} {limit} {mode} {flag}"

treg.REGISTRY["_k2_fake"] = treg.Tool("_k2_fake", "测试", PARAMS, _fake)
try:
    try:
        treg.call("_k2_fake", {"limit": 3})
        check("call 缺参被拦", False)
    except ValueError as e:
        check("call 缺参被拦", "path" in str(e), str(e))

    try:
        treg.call("_k2_fake", {"path": "d:\\x", "mode": "delete"})
        check("call 枚举越界被拦", False)
    except ValueError as e:
        check("call 枚举越界被拦", "mode" in str(e), str(e))

    out = treg.call("_k2_fake", {"path": "d:\\x", "limit": "7", "mode": "write"})
    check("合法参数进函数", "d:\\x" in out and "7" in out, out)
finally:
    treg.REGISTRY.pop("_k2_fake", None)

print(f"\n入参校验测试 {ok}/{ok + fail}: " + ("通过" if not fail else "有失败"))
sys.exit(1 if fail else 0)
