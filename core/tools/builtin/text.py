"""文本统计类工具。"""
from ..registry import resolve, tool


@tool(
    "count_lines",
    "统计一个文本文件的行数，用来快速判断文件规模，避免盲目整读。",
    {
        "type": "object",
        "properties": {"path": {"type": "string", "description": "文件路径"}},
        "required": ["path"],
    },
    group="text",
    par=True,
)
def count_lines(path: str) -> str:
    f = resolve(path)
    if not f.is_file():
        return f"文件不存在：{f}"
    n = 0
    with f.open("rb") as fh:
        for _ in fh:
            n += 1
    return f"{f} 共 {n} 行"
