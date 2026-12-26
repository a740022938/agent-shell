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
import re

# 每个场景：认路的词 + 要挂的组。词组写得宽一点没关系（认错只多一步），
# 但组必须真实存在——组名写错等于白挂，测试里有一条专门卡这个。
SCENES = (
    {
        "key": "desk",
        "name": "桌面操作",
        "groups": ("desktop", "ui"),
        "kw": ("屏幕", "窗口", "点一下", "点开", "点击", "双击", "右键", "鼠标", "打字", "输入框",
               "键盘", "快捷键", "按钮", "菜单", "图标", "截图", "记事本", "资源管理器", "微信",
               "界面", "接管", "桌面", "拖", "滚", "关闭窗口", "最小化", "剪贴板", "控件",
               "窗口列表", "粘贴", "光标"),
    },
    {
        "key": "file",
        "name": "文件与文档",
        "groups": ("doc",),
        "kw": ("文件", "文件夹", "目录", "改名", "归档", "压缩", "解压", "zip", "整理", "复制",
               "移动", "删", "docx", "xlsx", "pptx", "pdf", "word", "excel", "表格", "文档",
               "合同", "报价单", "简历", "发票", "报告", "读一下", "写个", "备份", "路径",
               "翻译", "总结", "润色", "改稿", "摘要", "列清单", "清单", "恢复", "回退",
               "查找内容", "行数", "快捷方式", "压缩包", "ppt", "演示文稿", "幻灯片", "汇报",
               "演讲", "课件"),
    },
    {
        "key": "av",
        "name": "音视频",
        "groups": ("av", "mcp:media"),
        "kw": ("视频", "音频", "抽帧", "转写", "字幕", "帧率", "转录", "录音", "剪辑", "转码",
               "mp3", "mp4", "wav", "mov", "gif", "码率", "时长", "音轨", "格式转换", "换个格式",
               "配音", "配乐", "音乐", "音效", "放大", "超分", "海报", "编码", "声道", "采样率", "截帧",
               "元信息", "分辨率", "压缩视频", "抠像", "透明底", "视频增强"),
    },
    {
        "key": "web",
        "name": "联网查资料",
        "groups": ("web", "mcp:freedl"),
        "kw": ("搜", "搜索", "查一下", "查查", "网页", "网址", "链接", "官网", "新闻", "最新",
               "价格", "行情", "天气", "百科", "什么意思", "http", "知乎", "百度", "攻略", "教程",
               "下载", "请求", "接口调用", "正文", "资料", "信息", "模型文件", "下载模型", "资源包"),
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
               "依赖", "安装", "编译", "报错信息", "日志", "接口", "api", "sql", "git", "正则",
               "打包", "可执行文件", "exe", "代码片段", "运行代码"),
    },
    {
        "key": "flow",
        "name": "流程录制回放",
        "groups": ("flow", "desktop"),
        "kw": ("流程", "回放", "录制", "每次都这样", "重复做", "批处理界面", "自动化这个",
               "复用", "批量跑", "操作序列", "步骤序列"),
    },
    {
        "key": "job",
        "name": "后台长任务",
        "groups": ("job", "shell"),
        "kw": ("后台", "盯着", "跑完告诉我", "轮询", "等它跑完", "一直看着", "定时",
               "等待事件", "后台任务", "任务状态", "到点", "盯梢", "每天", "几点", "周期",
               "每隔", "日程", "整点", "定时任务"),
    },
    {
        "key": "memory",
        "name": "记忆偏好",
        "groups": ("memory",),
        "kw": ("记住", "以后都", "别忘", "上次说", "我之前", "我的偏好", "习惯", "默认用",
               "旧会话", "以前的对话", "项目卡", "项目档案", "删掉记忆", "整理记忆"),
    },
    {
        "key": "image",
        "name": "本地出图",
        "groups": ("image", "mcp:media"),
        "kw": ("画图", "出图", "生成图", "配图", "插画", "头像", "壁纸", "画一张", "生成一张",
               "文生图", "改图", "重绘", "图片生成", "画个", "海报图", "封面图", "生成图片",
               "裁切", "裁剪", "水印", "拼图", "拼接", "打码", "马赛克", "模糊图片", "图片处理",
               "图表", "柱状图", "折线图", "饼图", "走势图", "占比图", "数据图", "画个图",
               "超清", "提清", "放大图片", "降噪", "颗粒", "修图", "图片增强", "精修", "裁边框"),
    },
    {
        "key": "system",
        "name": "本机状况",
        "groups": ("system", "shell", "mcp:disk"),
        "kw": ("配置", "内存", "显卡", "cpu", "磁盘", "硬件", "系统", "开机", "装了没", "版本",
               "主板", "显存", "卸载", "装软件", "安装", "装上", "装个", "部署", "本机状况",
               "软件", "磁盘清理", "垃圾", "空间不足", "瘦身", "占用空间", "清缓存"),
    },
    {
        # 外挂的酿酒车间（Beer 插头）。认这条的场景不是省 token，
        # 而是别让「看锅」这件事每次都要模型自己想起 enable_group 才做得到：
        # 一句话里带酒味，工具就先在手上。
        "key": "brewing",
        "name": "虚拟酿酒车间",
        "groups": ("mcp:beer",),
        "kw": ("酿酒", "酿造", "酒厂", "啤酒", "精酿", "beer", "批次", "发酵", "糖化", "煮沸",
               "麦汁", "麦芽", "酒花", "酵母", "投料", "洗糟", "出罐", "出库", "碳化", "成品酒",
               "残糖", "发酵度", "收得率", "比重", "这锅", "看锅", "配方版本"),
    },
)

# 场景命中时永远在的几组：元工具（挂组 / 列工具）、问用户、写计划、基础文件。
# 基础文件（读 / 写 / 改 / 列目录）几乎每轮都用，常驻；其余组用到再说。
BASIC = ("meta", "ask", "plan", "fs")

# 厂房锁：命中「虚拟酿酒车间」时，这几组不是挂起，是真锁上（enable_group 也揽不回来）。
# 理由不是省 token，而是权限：车间有独立的 HTTP 接口和角色矩阵，AI 该走接口；
# 文件、命令行、代码、桌面操作一旦在场，它就能绕过接口直接动数据库和程序本身
# ——「给使用权、不给拆房权」只有在这一层才是真的。
BREWING_LOCK = ("fs", "shell", "code", "doc", "desktop", "flow", "job", "system")


def lock_for(names) -> set:
    """这一轮要不要上厂房锁：命中/指定了酿酒车间就锁，返回要锁的组。"""
    for name in names or ():
        if "酿酒车间" in str(name):
            return set(BREWING_LOCK)
    return set()

# 除底座外，命中任何场景都保留的「执行」组：跑命令、装软件、后台跑脚本。
# 这一组一旦被场景收起，模型手里只剩读写文件，偏偏整理 / 安装 / 排查这类活最
# 需要敲命令——实测会回一句「做不了，只能绕」。它工具不多，常驻代价小。
# 本机状况（system）不常驻：就一个 system_report，问到硬件/内存时场景词会挂上。
ALWAYS_BASE = ("shell",)

# 一轮总共最多挂几组（底座 + 场景组合计）。再多就等于没省——
# 102 件里已经又被放回一大半。外部 MCP 组（媒体/下载器/磁盘）各占一个名额，
# 双场景并命中时要留得出位置，上限相应松到 10。
MAX_GROUPS = 10

# 用户一句话就能改档：「这轮按桌面来」。关键词认错时，这是唯一的兜底，
# 也是「要不要在界面上露场景开关」这个问题的答案——先用嘴说，比先做界面便宜。
ALIAS = {
    "desk": ("桌面", "电脑", "屏幕", "界面", "窗口"),
    "file": ("文件", "文档", "表格", "目录"),
    "av": ("音视频", "视频", "音频", "媒体", "录音"),
    "web": ("联网", "搜索", "网页", "网上"),
    "browser": ("浏览器",),
    "code": ("代码", "程序", "脚本", "python", "命令行"),
    "flow": ("流程", "回放"),
    "job": ("后台", "任务", "定时"),
    "memory": ("记忆", "偏好"),
    "image": ("画图", "出图", "图片", "插画", "配图", "图表"),
    "system": ("系统", "本机", "硬件"),
    "brewing": ("酿酒", "酒厂", "啤酒", "酿造"),
}

# 「按X来 / 用X / 走X / 切到X / 强制X」——只认这类明说要改档的说法，
# 普通句子里的「用文件管理器」不算（那本来就会命中 file 场景，不需要强制）。
FORCE = re.compile(r"(?:按|用|走|切到|切|强制|强行|统一)(?:这个|那个|这些)?"
                   r"\s*([\u4e00-\u9fa5A-Za-z]{1,6}?)\s*(?:来|走|干|办|做)?$|"
                   r"(?:按|用|走|切到|切|强制|强行|统一)(?:这个|那个|这些)?"
                   r"\s*([\u4e00-\u9fa5A-Za-z]{1,6}?)\s*(?:来|走|干|办|做)?[,，。：:、\s]")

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


def forced(text: str) -> list:
    """用户明说要按哪个场景来的时候，返回那几个场景（认不出来回空表）。

    「这轮按桌面来」「用桌面工具」都算。只在带「按 / 用 / 走 / 切到 / 强制」这类
    动词的说法里找，普通句子里顺口带一个词不算——否则「用文件管理器改名」会被
    当成强制切档，反而把别的组挤掉。
    """
    t = (text or "").strip()
    if not t:
        return []
    got = []
    for m in FORCE.finditer(t):
        word = (m.group(1) or m.group(2) or "").strip()
        if not word:
            continue
        low = word.lower()
        for sc in SCENES:
            if sc in got:
                continue
            names = (sc["name"],) + ALIAS.get(sc["key"], ())
            if any(a.lower() in low or low in a.lower() for a in names if a):
                got.append(sc)
                break
    return got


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

    # 用户明说「按桌面来」就按它来，不再猜——强制档只挂它那一组（加底座），
    # 因为这时候"别的组反正还有 enable_group"，多挂只会稀释注意力。
    want = forced(text)
    if want:
        groups = set(BASIC) | set(ALWAYS_BASE)
        names = []
        for sc in want:
            if len(groups | set(sc["groups"])) > MAX_GROUPS:
                continue
            groups.update(sc["groups"])
            names.append("指定·" + sc["name"])
        if custom:                       # 自定义常驻清单照旧并进去
            groups |= set(base)
        return groups, names

    got = hits(text)
    if not got:
        return base, []

    groups = (set(base) if custom else set()) | set(BASIC) | set(ALWAYS_BASE)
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
    if any(n.startswith("指定·") for n in names):
        return f"你指定的 {' / '.join(n.replace('指定·', '') for n in names)} → 挂 {', '.join(sorted(groups))}"
    return f"{' / '.join(names)} → 挂 {', '.join(sorted(groups))}"
