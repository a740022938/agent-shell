"""项目档案工具：save_project 写一张卡，load_project 查，list_projects 列清单。

跟跨会话记忆（remember / recall）分工：
- 记忆记零散结论：用户偏好、某次决策、踩过的坑怎么绕；
- 项目卡记这个项目本身：路径、技术栈、启动方式、关键文件、已知坑、未决问题。
开工时当前工作目录命中的那张卡已经自动带上，load_project 是给「翻别的项目卡」用的。
"""
from ... import projects
from ..registry import tool

_FIELDS_SCHEMA = {
    "stack": {"type": "string", "description": "技术栈 / 依赖，如 Python 3.13、PySide6、纯标准库内核"},
    "entry": {"type": "string", "description": "启动方式 / 入口命令，如 venv\\Scripts\\python.exe app.py、启动.bat"},
    "files": {"type": "string", "description": "重要代码文件，路径之间用顿号隔开"},
    "pitfalls": {"type": "string", "description": "已知坑 / 死路，如本机直连 github.com:443 不通"},
    "open_issues": {"type": "string", "description": "尚未解决的问题 / 待定项"},
    "last_change": {"type": "string", "description": "最近一次改动是什么，一句话"},
}


@tool(
    "save_project",
    "把一个项目的固定信息存成项目卡。该记：项目路径、技术栈和依赖、启动方式、"
    "重要代码文件、已知坑、未决问题。不该记：这次对话里说过的话、临时文件内容、"
    "一次性输出。字段级合并——只改你这次填了的项，没填的保留原样。",
    {
        "type": "object",
        "properties": {
            "name": {"type": "string", "description": "项目名，如 agent-shell；没给就从路径末尾目录取"},
            "path": {"type": "string", "description": "项目根目录绝对路径"},
            **_FIELDS_SCHEMA,
        },
    },
    group="memory",
    mode="write",
)
def save_project(name: str = "", path: str = "", stack: str = "", entry: str = "",
                 files: str = "", pitfalls: str = "", open_issues: str = "",
                 last_change: str = "") -> str:
    return projects.save(name=name, path=path, stack=stack, entry=entry, files=files,
                         pitfalls=pitfalls, open_issues=open_issues, last_change=last_change)


@tool(
    "load_project",
    "查一张项目卡。开工时当前目录的那张已经自动带上，这个是给「翻别的项目」"
    "「确认以前给这个项目记过什么」用的。按名字子串或路径前缀找。",
    {
        "type": "object",
        "properties": {
            "query": {"type": "string", "description": "项目名关键词，如 工具箱、agent-shell"},
            "path": {"type": "string", "description": "项目路径，给了就按路径匹配"},
        },
    },
    group="memory",
    mode="read",
    par=True,
)
def load_project(query: str = "", path: str = "") -> str:
    return projects.load(query=query, path=path)


@tool(
    "list_projects",
    "列出档案里存过的所有项目名和一句话概况。",
    {
        "type": "object",
        "properties": {},
    },
    group="memory",
    mode="read",
    par=True,
)
def list_projects() -> str:
    rows = projects.list_rows()
    if not rows:
        return "项目档案还是空的。"
    lines = [f"共 {len(rows)} 个项目："]
    for r in rows:
        line = f"- {r['name']}"
        if r["path"]:
            line += f"（{r['path']}）"
        if r["gist"]:
            line += f" · {r['gist']}"
        lines.append(line)
    return "\n".join(lines)
