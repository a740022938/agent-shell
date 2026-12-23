"""工具子系统对外的唯一入口。

上层只用这里的名字，不直接碰 registry / loader 内部。
"""
from .loader import load_all, load_builtin, load_user_tools
from .registry import (Tool, call, configure, groups, is_inside, register_remote,
                       resolve, schemas, tool)

__all__ = [
    "Tool", "REGISTRY", "WORK_DIR", "DISABLED",
    "tool", "configure", "resolve", "is_inside", "call", "schemas", "groups",
    "register_remote", "load_all", "load_builtin", "load_user_tools",
]


def __getattr__(name):
    """WORK_DIR / DISABLED 是会变的全局状态，必须每次现取，不能导入时快照。"""
    if name in ("WORK_DIR", "DISABLED", "SHELL_ALLOWED", "REGISTRY", "SETTINGS"):
        from . import registry

        return getattr(registry, name)
    raise AttributeError(name)
