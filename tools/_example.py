"""工具模板。复制本文件、改掉下划线开头即可生效。

下划线开头的文件不会被自动加载，所以这份模板本身不会污染工具表。

mode 决定这个工具受哪档权限管：
    "read"（默认）只读，任何权限档都能用
    "write"        会改文件，只读档下消失，标准档起可用
    "exec"         会跑命令，等同于 danger=True，标准档下每次要人工确认
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.tools import resolve, tool  # noqa: E402


@tool(
    "example",
    "示例工具：读取一个文件的前若干行。只在需要看文件开头时使用。",
    {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "文件路径，相对路径以工作目录为基准"},
            "lines": {"type": "integer", "description": "读多少行，默认 5"},
        },
        "required": ["path"],
    },
    group="text",
    mode="read",
)
def example(path: str, lines: int = 5) -> str:
    f = resolve(path)          # 越界会直接抛 PermissionError，由框架捕获转成错误消息
    if not f.is_file():
        return f"文件不存在：{f}"
    head = []
    with f.open("r", encoding="utf-8", errors="replace") as fh:
        for i, line in enumerate(fh):
            if i >= lines:
                break
            head.append(line.rstrip("\n"))
    return "\n".join(head) or "(空文件)"
