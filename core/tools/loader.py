"""工具加载器。

- 内置工具：core/tools/builtin/*.py
- 自定义工具：tools/ 下任意层级 *.py（子目录即分类，如 tools/image/）

单个文件坏掉只记错误、不影响其它工具，界面启动时汇总提示。
"""
import importlib
import importlib.util
import sys
from pathlib import Path

from .. import config

_LOADED: set = set()


def load_builtin() -> list:
    errors = []
    pkg_dir = Path(__file__).resolve().parent / "builtin"
    for f in sorted(pkg_dir.glob("*.py")):
        if f.name.startswith("_"):
            continue
        try:
            importlib.import_module(f"core.tools.builtin.{f.stem}")
        except Exception as e:
            errors.append(f"builtin/{f.name}: {type(e).__name__}: {e}")
    return errors


def load_user_tools(root: Path = None) -> list:
    root = root or config.TOOLS_DIR
    errors = []
    if not root.is_dir():
        return errors
    for f in sorted(root.rglob("*.py")):
        rel = f.relative_to(root)
        if f.name.startswith("_"):
            continue
        if any(p.startswith(("_", ".")) for p in rel.parts[:-1]):
            continue
        key = str(f.resolve())
        if key in _LOADED:          # 重复加载会撞名，直接跳过
            continue
        _LOADED.add(key)
        mod_name = "user_tools_" + "_".join(rel.with_suffix("").parts)
        try:
            spec = importlib.util.spec_from_file_location(mod_name, f)
            mod = importlib.util.module_from_spec(spec)
            sys.modules[mod_name] = mod
            spec.loader.exec_module(mod)
        except Exception as e:
            errors.append(f"{rel}: {type(e).__name__}: {e}")
    return errors


def load_all() -> dict:
    return {"builtin": load_builtin(), "user": load_user_tools()}
