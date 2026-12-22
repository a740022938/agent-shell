"""目录授权工具：把工作目录之外的文件夹临时放行（或移除本次会话的临时放行）。

**为什么要有**：文件类工具默认只碰「工作目录 + 额外目录」，越界直接拒。
以前碰到要读/写桌面、下载夹等位置，只能让人手动去「设置 → 额外目录」加。
这个工具把这件事做成模型可主动调用：先看当前名单，缺哪个目录就申请放行，
用户确认后只在**本次会话**内存生效，不写进配置，重启/重开即失效；
长期放行仍要去 设置 → 额外目录 加。

**边界（别越权）**：
- 这里只放开「能碰哪些目录」，不放开「能不能跑命令」；exec 类工具仍按 ACCESS 档审批。
- 只认已存在的文件夹；文件、不存在的路径直接拒。
- revoke 只撤本次会话的临时放行，不动用户在设置里配的长期名单。

三个动作：
    list   列出当前放行的额外目录（默认动作）
    grant  临时放行一个目录（需用户确认，回执通道在 agent 侧）
    revoke 移除本次会话的一个临时放行
"""
from .. import registry
from ..registry import tool, list_roots, grant_root, revoke_root

PARAMS = {
    "type": "object",
    "properties": {
        "action": {
            "type": "string",
            "description": "list=列出当前放行目录（默认）；grant=新增放行；revoke=移除",
            "enum": ["list", "grant", "revoke"],
        },
        "path": {
            "type": "string",
            "description": "要放行/移除的目录绝对路径；action=list 时留空",
        },
    },
    "required": ["action"],
}


@tool(
    "authorize_path",
    "管理额外放行目录：列出当前可碰的目录，把桌面/下载夹等工作目录之外的文件夹"
    "临时申请放行（仅本次会话有效，重启后失效），或移除本次会话的临时放行。"
    "遇到「路径越界、不在工作目录」这类拒绝时，先调这个工具申请对应目录，"
    "而不是反复换写法重试。注意：这里只放开目录范围，命令执行权限仍由当前档位决定。",
    PARAMS,
    group="fs",
    mode="write",
)
def authorize_path(action: str = "list", path: str = "") -> str:
    act = (action or "list").strip().lower()

    if act == "list":
        roots = list_roots()
        if not roots:
            return ("当前额外放行目录为空（只认工作目录）。"
                    "要读写别处的文件夹，用 grant 申请对应目录（本次会话有效）。")
        return "当前放行的额外目录：\n" + "\n".join(f"- {r}" for r in roots)

    if act == "grant":
        if not str(path).strip():
            return "grant 需要给一个目录路径（path）。"
        ok, msg = grant_root(path)
        return msg

    if act == "revoke":
        if not str(path).strip():
            return "revoke 需要给一个要移除的目录路径（path）。"
        ok, msg = revoke_root(path)
        return msg

    if not str(path).strip():
        return f"动作「{action}」需要给一个目录路径（path）。"
    return f"不认识的动作「{action}」，只认 list / grant / revoke。"
