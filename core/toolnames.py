"""工具的中文说法：只给界面看，模型那边一个字都不改。

工具名是 API 合同的一部分（`mcp__browser__click` 这种长名不能改成中文），
但人看界面时一屏英文确实费劲。所以单独一张对照表，中文只活在界面上。

三层回落：
1. 手写表：短、准、能一行放下
2. 工具自己的描述第一句：内置和 browser server 的 desc 本来就是中文写的
3. 都没有就留空，界面只显示英文名（不硬造）

键的写法：本地工具直接用全名；MCP 工具用 `server:工具名`，
因为注册进 REGISTRY 的是 `mcp__server__工具名`，剥起来不如直接查表。
"""

ZH = {
    # ---- 内置 ----
    "ask_user": "让你选",
    "authorize_path": "目录授权",
    "find_files": "找文件",
    "list_dir": "列目录",
    "lnk_target": "解快捷方式",
    "read_file": "读文件",
    "write_file": "写文件",
    "restore_file": "回退文件",
    "edit_file": "改片段",
    "doc_write": "写文档",
    "doc_patch": "改文档",
    "ppt_write": "生成 PPT",
    "ppt_patch": "改 PPT",
    "pdf_patch": "改 PDF",
    "zip_pack": "打包",
    "zip_extract": "解压",
    "media_probe": "媒体信息",
    "video_frames": "抽帧",
    "audio_text": "转写",
    "tts_speak": "配音",
    "convert_media": "格式转换",
    "desk_step": "动手",
    "fs_batch": "批量整理",
    "grep": "搜内容",
    "update_plan": "更新计划",
    "run_shell": "跑命令",
    "run_python": "跑 Python",
    "package_exe": "编译 exe",
    "count_lines": "数行数",
    "web_search": "联网搜索",
    "fetch_page": "读网页",
    "http_request": "发请求",
    "download_file": "下文件",
    # ---- 桌面操作（core/tools/builtin/desktop.py）----
    "list_windows": "看窗口",
    "focus_window": "切窗口",
    "screen_shot": "截屏",
    "click_text": "点文字",
    "mouse_act": "动鼠标",
    "key_input": "敲键盘",
    "read_clipboard": "读剪贴板",
    "write_clipboard": "写剪贴板",
    # ---- 操作流程（core/tools/builtin/flows.py）----
    "flow_list": "看流程",
    "flow_save": "存流程",
    "flow_run": "跑流程",
    "flow_delete": "删流程",
    # ---- 控件树（core/tools/builtin/ui.py）----
    "ui_tree": "看控件",
    "ui_click": "点控件",
    "ui_read": "读控件",
    "ui_type": "填控件",
    "ui_value": "读输入框",
    "flow_batch": "批量跑",
    # ---- 后台任务（core/tools/builtin/jobs.py）----
    "job_flow": "定时跑流程",
    "job_watch": "盯梢",
    "job_wait": "等事件跑动作",
    "job_run": "后台跑命令",
    "job_tail": "看跑到哪了",
    "job_list": "看任务",
    "job_remove": "删任务",
    "install_app": "装软件",
    "uninstall_app": "卸软件",
    # ---- 跨会话记忆（core/tools/builtin/memory.py）----
    "remember": "记一条",
    "recall": "翻记忆",
    "forget": "删记忆",
    # ---- 项目档案（core/tools/builtin/projects.py）----
    "save_project": "存项目卡",
    "load_project": "查项目卡",
    "list_projects": "列项目卡",
    # ---- 旧会话（core/tools/builtin/history.py）----
    "find_sessions": "翻旧会话",
    "read_session": "读旧会话",
    # ---- 元信息（core/tools/builtin/catalog.py）----
    "list_tools": "看工具",
    "enable_group": "挂工具组",
    "tidy_memory": "整记忆",
    # ---- 系统状态（core/tools/builtin/system.py）----
    "system_report": "系统报告",
    # ---- 本地出图（core/tools/builtin/imagegen.py）----
    "image_generate": "文生图",
    "image_edit": "图生图改",
    "image_ops": "图片处理",
    "chart_make": "出图表",
    # ---- 浏览器（mcp/browser_server.py）----
    "browser:open": "打开网址",
    "browser:read": "读正文",
    "browser:links": "列链接",
    "browser:click": "点一下",
    "browser:fill": "填表单",
    "browser:shot": "截个图",
    "browser:back": "后退",
    "browser:tabs": "看标签",
    "browser:switch_tab": "切标签",
    "browser:close_tab": "关标签",
    "browser:download": "下载文件",
    "browser:downloads": "看下载夹",
    "browser:upload": "上传文件",
    "browser:js": "跑 JS",
    "browser:note_site": "记站点",
    "browser:site_notes": "看站点笔记",
    "browser:search": "搜一下",
    "browser:follow_link": "跟链接",
    "browser:fill_submit": "填表提交",
    # ---- 样例 server（mcp/demo_server.py）----
    "demo:sys_info": "系统信息",
    "demo:disk_free": "磁盘余量",
    "demo:now": "当前时间",
}


def zh(name: str, description: str = "") -> str:
    """给一个注册名，返回它的中文短说法（可能为空串）。"""
    hit = ZH.get(name)
    if hit:
        return hit
    if name.startswith("mcp__"):
        parts = name.split("__")
        if len(parts) >= 3:
            hit = ZH.get(f"{parts[1]}:{parts[2]}")
            if hit:
                return hit
    # 回落：描述的第一句，砍掉括号里的补充说明
    first = (description or "").split("。")[0].split(".")[0].strip()
    first = first.split("（")[0].strip()
    return first[:12]


def label(name: str, description: str = "") -> str:
    """界面上一行该显示的样子：`list_dir  列目录`。中文拿不到就只给英文名。"""
    text = zh(name, description)
    return f"{name}  {text}" if text else name


GROUPS = {
    "ask": "提问",
    "code": "代码",
    "desktop": "桌面",
    "ui": "控件",
    "flow": "流程",
    "job": "任务",
    "fs": "文件",
    "av": "音视频",
    "doc": "文档",
    "plan": "计划",
    "shell": "命令",
    "text": "文本",
    "memory": "记忆",
    "meta": "元信息",
    "web": "联网",
    "image": "出图",
    "browser": "浏览器",
    "demo": "样例",
    "media": "多媒体",
    "freedl": "下载",
    "disk": "磁盘清理",
    "system": "系统",
}


def group(gname: str) -> str:
    """分组标题的中文：`fs  文件` / `MCP · 浏览器（browser）`。

    英文名留着——报错、日志、配置里全是英文，看得见才对得上。
    """
    if gname.startswith("mcp:"):
        server = gname[4:]
        zh_name = GROUPS.get(server)
        return f"MCP · {zh_name}（{server}）" if zh_name else f"MCP · {server}"
    zh_name = GROUPS.get(gname)
    return f"{gname}  {zh_name}" if zh_name else gname


def group_brief(gname: str, names, limit: int = 6) -> str:
    """一行说清一组挂起的工具：`【桌面】截屏、点文字、动鼠标 等 8 个`。

    只报中文名、不报英文名——这一段是给模型「知道有这回事」用的，
    真要调的时候它会先 enable_group 把整组揽过来，那时才需要英文名。
    """
    if gname.startswith("mcp:"):
        server = gname[4:]
        title = f"MCP·{GROUPS.get(server, server)}"
    else:
        title = GROUPS.get(gname, gname)
    picks = [zh(n) or n for n in names[:limit]]
    tail = f" 等 {len(names)} 个" if len(names) > limit else f"（{len(names)} 个）"
    return f"【{title}】{'、'.join(picks)}{tail}"

