"""这一轮先挂哪几组工具——看用户这句话像什么活。

为什么要它：工具已经 102 件（内置 62 + MCP 40）。全平铺给模型，光「想想该用哪个」
就吃掉注意力和 token；云模型扛得住，本机 35B 不一定。真正的手段不是再做工具，
而是**少让它看见**。

这里只做一件事：从用户原话里认出场景，先挂 3~5 组，其余照旧挂起；
缺什么模型自己 `enable_group` 揽回来（认错场景只是多一步，不会做不成）。

两条硬尺子：
  1. **只做加法不做减法**：`meta` / `ask` / `plan` 永远在（元工具不在，模型就没法把挂起的组唤回来）；
  2. **认得准比认得多值钱**：命中就用场景组，一个都没命中就退回老的基础组（LAZY_BASE），
     别硬猜——猜错等于把一个用不上的组塞进去，还挤掉了本该在场的。
"""

# 每个场景：认路的词 + 要挂的组。词组写得宽一点没关系（认错只多一步），
# 但组必须真实存在——组名写错等于白挂，测试里有一条专门卡这个。
SCENES = (
    {
        "key": "desk",
        "name": "桌面操作",
        "groups": ("desktop", "ui"),
        "kw": ("屏幕", "窗口", "点一下", "点开", "点击", "双击", "右键", "鼠标", "打字", "输入框",
               "键盘", "快捷键", "按钮", "菜单", "图标", "截图", "记事本", "资源管理器", "微信",
               "界面", "接管", "桌面", "拖", "滚", "关闭窗口", "最小化"),
    },
    {
        "key": "file",
        "name": "文件与文档",
        "groups": ("fs",),
        "kw": ("文件", "文件夹", "目录", "改名", "归档", "压缩", "解压", "zip", "整理", "复制",
               "移动", "删", "docx", "xlsx", "pptx", "pdf", "word", "excel", "表格", "文档",
               "合同", "报价单", "简历", "发票", "报告", "读一下", "写个", "备份", "路径"),
    },
    {
        "key": "av",
        "name": "音视频",
        "groups": ("fs",),
        "kw": ("视频", "音频", "抽帧", "转写", "字幕", "帧率", "转录", "录音", "剪辑", "转码",
               "mp3", "mp4", "wav", "mov", "gif", "码率", "时长", "音轨", "格式转换", "换个格式"),
    },
    {
        "key": "web",
        "name": "联网查资料",
        "groups": ("web",),
        "kw": ("搜", "搜索", "查一下", "查查", "网页", "网址", "链接", "官网", "新闻", "最新",
               "价格", "行情", "天气", "百科", "什么意思", "http"),
    },
    {
        "key": "browser",
        "name": "浏览器操作",
        "groups": ("web", "mcp:browser"),
        "kw": ("网页上", "登录", "填表", "表单", "下单", "购物车", "标签页", "浏览器", "打开这个链接",
               "收藏到", "点这个链接"),
    },
    {
        "key": "code",
        "name": "写代码跑命令",
        "groups": ("code", "shell"),
        "kw": ("python", "脚本", "代码", "报错", "调试", "重构", "函数", "命令行", "终端", "pip",
               "依赖", "安装", "编译", "报错信息", "日志", "接口", "api", "sql", "git"),
    },
    {
        "key": "flow",
        "name": "流程录制回放",
        "groups": ("flow", "desktop"),
        "kw": ("流程", "回放", "录制", "每次都这样", "重复做", "批处理界面", "自动化这个"),
    },
    {
        "key": "job",
        "name": "后台长任务",
        "groups": ("job", "shell"),
        "kw": ("后台", "盯着", "跑完告诉我", "轮询", "等它跑完", "一直看着", "定时"),
    },
    {
        "key": "memory",
        "name": "记忆偏好",
        "groups": ("memory",),
        "kw": ("记住", "以后都", "别忘", "上次说", "我之前", "我的偏好", "习惯", "默认用"),
    },
    {
        "key": "system",
        "name": "本机状况",
        "groups": ("system", "shell"),
        "kw": ("配置", "内存", "显卡", "cpu", "磁盘", "硬件", "系统", "开机", "装了没", "版本"),
    },
)

# 场景命中时永远在的三组：元工具（挂组 / 列工具）、问用户、写计划。
# 这三组一共 4 件工具，便宜，但少了任何一件，模型都会「还没动手就卡住」。
BASIC = ("meta", "ask", "plan")

# 一次最多挂几组。再多就等于没省——102 件里已经又被放回一大半。
MAX_GROUPS = 6

# 词组表里出现频率最高的几个虚词，命中了不算（"写个文件"里那个"写个"太宽）
WEAK = ("写个",)


def _text_of(msg) -> str:
    """Session 里一条消息的纯文本（content 可能是多段列表）。"""
    c = (msg or {}).get("content")
    if isinstance(c, str):
        return c
    if isinstance(c, list):
        parts = []
        for it in c:
            if isinstance(it, dict) and it.get("type") == "text":
                parts.append(it.get("text") or "")
            elif isinstance(it, str):
                parts.append(it)
        return " ".join(parts)
    return ""


def ask_text(messages: list, look_back: int = 2) -> str:
    """这一轮在问什么：最近 look_back 句用户原话拼起来。

    为什么不是只看最后一句：用户经常先说「把这个视频抽帧」，再说「嗯，放到桌面」——
    只看最后一句就认不出场景了。往回多看两句，认错也只是多挂一组，代价很小。
    """
    got = []
    for m in reversed(messages or []):
        if (m or {}).get("role") == "user":
            got.append(_text_of(m))
            if len(got) >= max(1, int(look_back)):
                break
    return " ".join(reversed(got))


def hits(text: str) -> list:
    """命中哪些场景，按命中词数从多到少。返回 [(场景, 命中词数), ...]。"""
    t = (text or "").lower()
    if not t.strip():
        return []
    out = []
    for sc in SCENES:
        n = 0
        for k in sc["kw"]:
            if k in WEAK:
                continue
            if k.lower() in t:
                n += 1
        if n:
            out.append((sc, n))
    out.sort(key=lambda x: -x[1])
    return out


def pick(text: str, cfg: dict = None, base=None) -> tuple:
    """定这一轮挂哪几组。返回 (组集合 | None, 场景名列表)。

    None 表示「全量下发」（配置里关掉了懒加载）；场景名列表空着表示没认出来、用的基础组。
    """
    from . import config as _cfg

    cfg = cfg or {}
    lazy = _cfg.lazy_groups(cfg)          # false 时给 None：老行为，全量
    if lazy is None:
        return None, []
    if (cfg.get("tools") or {}).get("scene", True) is False:
        return set(lazy), []
    base = set(lazy) if base is None else set(base)
    # 用户自己写了一份清单（跟内置基础组不一样）：那是「我要常驻这几组」的意思，
    # 场景只能往上加，不能把它顶掉。默认清单才整份换成场景组。
    custom = set(lazy) != set(_cfg.LAZY_BASE)

    got = hits(text)
    if not got:
        return base, []

    groups = (set(base) if custom else set()) | set(BASIC)
    names = []
    for sc, _n in got:
        if len(groups | set(sc["groups"])) > MAX_GROUPS:
            continue                  # 这一组塞进来就超了，跳过，看下一个场景
        groups.update(sc["groups"])
        names.append(sc["name"])
    # 场景组一个都没挂上（组名全写错时才会这样）：退回基础组，别让模型空手
    return (groups if len(groups) > len(BASIC) else base), names


def explain(text: str, cfg: dict = None) -> str:
    """一句话说清这轮为什么挂这些组（给界面 / 日志 / 排查用）。"""
    groups, names = pick(text, cfg)
    if groups is None:
        return "全量下发（配置里关了懒加载）"
    if not names:
        return f"没认出场景，用基础组：{', '.join(sorted(groups))}"
    return f"{' / '.join(names)} → 挂 {', '.join(sorted(groups))}"
