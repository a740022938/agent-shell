"""工具入参统一校验：模型给的参数先过一道说明书（JSON schema），
缺必填 / 类型不符 / 枚举越界，结构化回灌给模型纠正，而不是带着脏参数进函数崩掉。

只校验「说明书上写了的」约束：
    required  —— 必填键缺没缺
    properties.<键>.type —— 类型对不对
    properties.<键>.enum —— 取值在不在枚举里

没声明的多余参数不拦（OpenAI 兼容口径：忽略即可）。
数字串宽松转：模型常把 ``100`` 写成 ``"100"``，能转就转；布尔 / 数组 / 对象严格判。
"""

_TYPE_CN = {
    "str": "字符串", "int": "整数", "float": "小数", "bool": "布尔",
    "list": "数组", "dict": "对象", "NoneType": "空值",
}


def _kind(value) -> str:
    return _TYPE_CN.get(type(value).__name__, type(value).__name__)


def _coerce(typ: str, value):
    """返回 (转换后的值, 是否可接受)。数字串宽松转，其余按类型严格判。"""
    if typ == "integer":
        if isinstance(value, bool):
            return value, False
        if isinstance(value, int):
            return value, True
        if isinstance(value, float) and value.is_integer():
            return int(value), True
        if isinstance(value, str):
            try:
                return int(value.strip()), True
            except ValueError:
                return value, False
        return value, False
    if typ == "number":
        if isinstance(value, bool):
            return value, False
        if isinstance(value, (int, float)):
            return value, True
        if isinstance(value, str):
            try:
                return float(value.strip()), True
            except ValueError:
                return value, False
        return value, False
    if typ == "boolean":
        return value, isinstance(value, bool)
    if typ == "string":
        return value, isinstance(value, str)
    if typ == "array":
        return value, isinstance(value, list)
    if typ == "object":
        return value, isinstance(value, dict)
    return value, True          # 未声明类型不拦


def validate(parameters: dict, args: dict) -> list[str]:
    """按工具说明书校验入参。返回错误说明列表；空 = 通过。

    数字 / 布尔这类可转换的值会原地写回 ``args``，方便后续直接进函数。
    """
    if not isinstance(parameters, dict):
        return []
    props = parameters.get("properties") or {}
    required = parameters.get("required") or []
    args = args or {}
    errors = []

    for key in required:
        if key not in args or args[key] is None:
            errors.append(f"缺少必填参数「{key}」")

    for key, spec in props.items():
        if key not in args:
            continue
        value = args[key]
        # 可选参数显式给 None 视为「未提供」，跳过类型 / 枚举校验；
        # 必填收到 None 已由上面 required 段拦下，这里不会放行。
        if value is None:
            continue
        typ = spec.get("type")
        if typ:
            coerced, ok = _coerce(typ, value)
            if not ok:
                errors.append(f"参数「{key}」类型应为 {typ}，实际收到 {_kind(value)}")
                continue
            args[key] = coerced
        enum = spec.get("enum")
        if enum and args[key] not in enum:
            errors.append(f"参数「{key}」取值须是 {enum} 之一，实际收到 {args[key]!r}")
    return errors
