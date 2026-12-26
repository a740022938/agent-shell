"""工具注册表：定义、注册、路径沙箱、统一调用入口。

所有工具（内置的、你写在 tools/ 下的）最终都注册进同一张表，
上层只认 call() / schemas()，不关心工具从哪来。

权限分三档，工具自己也分三类（mode）：
    只读 read   → 允许 read
    标准 standard → 允许 read + write（写前有备份）
    完全 full   → 允许 read + write + exec（不再逐次审批）
工具声明 mode="exec"（等价老写法 danger=True）时，只有 standard 及以上才可用，
且 standard 档下每次执行都要人工确认。
"""
import os
from pathlib import Path

from .validate import validate

REGISTRY: dict = {}
WORK_DIR = Path.cwd()
SHELL_ALLOWED = False
DISABLED: set = set()
# 懒加载：只下发这些组，其余挂起。None = 全量下发（老行为，测试和界面照旧）。
# 69 个工具的说明书本身就是 15.7K token，占 57K 窗口的 27.5%，而且每轮请求
# 都要重新预填充一遍——本地 35B 慢，有一截就慢在这里。
ACTIVE_GROUPS = None
# 元工具永远下发：否则模型手上没有「把别的组挂上来」这个动作，全挂起就等于瞎了
ALWAYS_GROUPS = {"meta"}
# 厂房锁：这一轮点名的组真的调不到（enable_group 也揽不回来），给业务系统插头用。
DENY_GROUPS: set = set()
ACCESS = "standard"          # read / standard / full
SETTINGS: dict = {}          # 工具自己的配置段（web 等），configure 时现取
EXTRA_ROOTS: list = []       # 工作目录之外还允许碰的目录（下载夹等），configure 时现取
# 会话级临时放行：模型经用户当场授权加进来的目录，只活在本次进程里，
# 不写 config.json，重启/重开即失效；configure() 重新加载长期名单时不重置它。
SESSION_ROOTS: list = []
ASK_HANDLER = None           # agent 每轮挂上：模型要问用户时走这个回调
PROGRESS = None              # agent 每轮挂上：工具执行中上报进度，界面上要看得到

# 每一档允许哪些 mode
ALLOWED_MODES = {
    "read": ("read",),
    "standard": ("read", "write", "exec"),
    "full": ("read", "write", "exec"),
}

ACCESS_LABELS = {
    "read": "只读",
    "standard": "标准",
    "full": "完全",
}

ACCESS_HINTS = {
    "read": "只能看不能改：列目录、读文件、问你需要选什么",
    "standard": "能改文件（改前自动备份），跑命令要先问你",
    "full": "全部放行，跑命令也不再问你——只适合你盯着的时候。"
            "注意：这档管的是「能不能做」，不管「能在哪儿做」，"
            "能碰哪些目录仍由工作目录 + 额外目录决定",
}


class Tool:
    def __init__(self, name, description, parameters, func,
                 danger=False, group="general", mode="read", meta=None,
                 par=False, timeout=None):
        self.name = name
        self.description = description
        self.parameters = parameters
        self.func = func
        self.danger = danger or mode == "exec"
        self.mode = "exec" if danger else mode      # read / write / exec
        self.group = group          # 界面分组用：fs / shell / image / media / mcp:<名字>
        self.meta = meta or {}      # 远端工具记着它本来的名字，报错时要还原
        # 工具级超时（秒）。None = 走调度层按 mode 分档；出图 / 长任务这类
        # 显式给一个更长的，免得被 write/exec 档 120s 先掐断。
        self.timeout = timeout
        # 并发安全：true 表示这个工具是纯读、不碰界面、不写共享状态，
        # 模型一次发好几个时可以并发跑（见 core.agent.MAX_PAR）。
        # mode=read 本身不够——ask_user / update_plan / remember 也是 read 档，
        # 但一个要挂起等人、一个改面板、一个写记忆文件，并发跑就串味了。
        self.par = bool(par)

    def schema(self) -> dict:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }

    def blocked_reason(self):
        if self.name in DISABLED:
            return f"工具 {self.name} 已在配置里禁用"
        if self.mode == "exec" and not SHELL_ALLOWED:
            return f"危险工具 {self.name} 未放行（config.json → enable_shell）"
        if self.mode not in ALLOWED_MODES.get(ACCESS, ("read",)):
            return (f"当前访问权限是「{ACCESS_LABELS.get(ACCESS, ACCESS)}」，"
                    f"不允许 {self.mode} 类操作（{self.name}）")
        return None


def tool(name, description, parameters, danger=False, group="general",
         mode="read", par=False, timeout=None):
    def deco(fn):
        if name in REGISTRY:
            raise ValueError(f"工具名重复：{name}")
        REGISTRY[name] = Tool(name, description, parameters, fn, danger, group,
                              mode, par=par, timeout=timeout)
        return fn

    return deco


def register_remote(name, description, parameters, func,
                    mode="read", group="mcp", meta=None, timeout=None) -> None:
    """注册远端（MCP）工具。它和本地工具走同一张表、同一套权限闸门。

    重连会重注册，所以同名直接覆盖，不报错。
    """
    REGISTRY[name] = Tool(name, description, parameters, func,
                          group=group, mode=mode, meta=meta, timeout=timeout)


def configure(cfg: dict) -> None:
    global WORK_DIR, SHELL_ALLOWED, DISABLED, ACCESS, SETTINGS, EXTRA_ROOTS
    WORK_DIR = Path(cfg.get("work_dir") or Path.cwd()).resolve()
    SHELL_ALLOWED = bool(cfg.get("enable_shell"))
    # 停用清单按服务商分档：本地那档可以关掉一堆，云端那档全开。
    # 老结构（一份 list）也认，不至于让没迁移的调用方用不成。
    raw = (cfg.get("tools") or {}).get("disabled")
    if isinstance(raw, dict):
        DISABLED = set(raw.get(cfg.get("provider") or "local") or [])
    else:
        DISABLED = set(raw or [])
    SETTINGS = dict(cfg.get("web") or {})
    # 例外目录：浏览器的下载夹在 data 下，不进这个名单模型就读不到自己刚下的文件
    roots = []
    for x in cfg.get("extra_roots") or []:
        try:
            roots.append(Path(os.path.expandvars(str(x))).expanduser().resolve())
        except Exception:                    # noqa: BLE001
            pass
    EXTRA_ROOTS = roots
    a = cfg.get("access") or "standard"
    ACCESS = a if a in ALLOWED_MODES else "standard"
    # 调度层（超时 / 缓存 / 重试）跟着同一份配置走；延迟导入避免循环依赖。
    try:
        from . import dispatch
        dispatch.configure(cfg)
    except Exception:                    # noqa: BLE001
        pass


def set_access(level: str) -> str:
    """界面实时切档，不用重启。返回实际生效的档位。"""
    global ACCESS
    ACCESS = level if level in ALLOWED_MODES else "standard"
    return ACCESS


def _norm_root(path_str: str) -> Path | None:
    """归一化一个授权目录：展开环境变量 / 用户目录，解析成绝对路径。

    解析失败或路径不存在（只是个文件）返回 None——授权目录只认已存在的文件夹。
    """
    try:
        p = Path(os.path.expandvars(str(path_str))).expanduser().resolve()
    except Exception:                    # noqa: BLE001
        return None
    if not p.is_dir():
        return None
    return p


def list_roots() -> list[str]:
    """当前放行的额外目录（长期名单 + 会话临时放行，去重保序）。"""
    out, seen = [], set()
    for r in list(EXTRA_ROOTS) + list(SESSION_ROOTS):
        key = str(r)
        if key not in seen:
            seen.add(key)
            out.append(key)
    return out


def grant_root(path_str: str) -> tuple[bool, str]:
    """把一个目录加进会话临时放行名单（内存，不写配置）。

    返回 (是否新增, 说明)。已在名单里返回 (False, 原话)；非法路径返回 (False, 原因)。
    重启或重开会话后失效，长期放行仍要去 设置 → 额外目录 加。
    """
    p = _norm_root(path_str)
    if p is None:
        return False, f"路径不存在或不是文件夹，没放行：{path_str}"
    target = str(p)
    for r in EXTRA_ROOTS + SESSION_ROOTS:
        if str(r) == target:
            return False, f"已经在放行名单里：{target}"
    # 工作目录本身也不必重复加
    if str(WORK_DIR) == target:
        return False, "工作目录本来就放行，不用再加。"
    SESSION_ROOTS.append(p)
    return True, f"本次会话临时放行：{target}（重启/重开后失效，不写进设置）"


def revoke_root(path_str: str) -> tuple[bool, str]:
    """从会话临时放行名单移除（长期名单不动，那是用户在设置里配的）。"""
    p = _norm_root(path_str)
    target = str(p) if p else str(path_str).strip()
    before = len(SESSION_ROOTS)
    kept = [r for r in SESSION_ROOTS if str(r) != target and str(r) != str(path_str).strip()]
    SESSION_ROOTS[:] = kept
    if len(kept) == before:
        return False, f"本次会话名单里没有这个目录：{target or path_str}"
    return True, f"已移除本次会话临时放行：{target}"


def resolve(path_str: str) -> Path:
    """相对路径按工作目录解析；越界直接拒绝（文件类工具的公共闸门）。
    「越界」以 WORK_DIR 为准，例外目录（长期名单 EXTRA_ROOTS + 会话临时放行
    SESSION_ROOTS）同样放行——浏览器的下载夹就是这样，否则模型下完文件读不了自己下的东西。"""
    p = Path(os.path.expandvars(str(path_str))).expanduser()
    if not p.is_absolute():
        p = WORK_DIR / p
    p = p.resolve()
    roots = [WORK_DIR] + list(EXTRA_ROOTS) + list(SESSION_ROOTS)
    for r in roots:
        if p == r or r in p.parents:
            return p
    # 报错要给出路：模型会把这句话原样转述，用户才知道去哪儿加目录
    raise PermissionError(
        f"路径越界，不在工作目录内：{p}"
        f"（要让它能碰这个位置，请到 设置 → 额外目录 里加上；"
        f"注意「完全」权限只放开能不能做，不放开能碰哪些目录）")


def allowed_roots() -> list[Path]:
    """当前放行的目录根（工作目录 + 长期例外 + 会话临时放行），保序。"""
    return [WORK_DIR] + list(EXTRA_ROOTS) + list(SESSION_ROOTS)


def is_inside(path_str: str) -> bool:
    """路径是否落在放行目录内（不抛异常，给 shell / 命令链路做闸门用）。"""
    try:
        p = Path(os.path.expandvars(str(path_str))).expanduser()
        if not p.is_absolute():
            p = WORK_DIR / p
        p = p.resolve()
    except OSError:
        return False
    for r in allowed_roots():
        if p == r or r in p.parents:
            return True
    return False


def call(name: str, args: dict) -> str:
    t = REGISTRY.get(name)
    if t is None:
        raise KeyError(f"未知工具：{name}")
    if t.group in DENY_GROUPS:
        raise PermissionError(
            f"这一轮是酿酒车间场景，厂房类工具（{t.group}）收着：文件、命令行、代码都不开，"
            "要看文件或改程序请老板单独开一轮。车间里的事走 beer 插头。"
            "**别换别的同类工具再试，也别 enable_group**——重试只会再拿一次这个错，"
            "直接用手里有的工具把用户问的事答完。"
        )
    why = t.blocked_reason()
    if why:
        raise PermissionError(why)
    errs = validate(t.parameters, args)
    if errs:
        raise ValueError("工具参数校验未通过：" + "；".join(errs))
    out = t.func(**(args or {}))
    return out if isinstance(out, str) else str(out)


def report(name: str, done: int = 0, total: int = 0, text: str = "") -> None:
    """工具执行中途报一句进度（下载了多少、装到哪一步）。

    工具是同步阻塞的，模型在等结果、看不到中间过程；这一路是给**人**看的。
    没挂回调（纯脚本跑、测试里）就静默丢弃——进度永远不是必需品。
    """
    cb = PROGRESS
    if cb is None:
        return
    try:
        cb(name, done, total, text)
    except Exception:            # noqa: BLE001
        pass                     # 界面挂了也不许把工具带崩


def set_active(groups) -> None:
    """懒加载开关：只下发这些组的工具。传 None 恢复全量（老行为）。

    ALWAYS_GROUPS 会被并进来——元工具不在，模型就没法把挂起的组唤回来。
    被「厂房锁」（set_deny）点名的组，连 ALWAYS_GROUPS 也算不进去。
    """
    global ACTIVE_GROUPS
    if groups is None:
        ACTIVE_GROUPS = None
        return
    ACTIVE_GROUPS = (set(groups) | ALWAYS_GROUPS) - set(DENY_GROUPS)


def set_deny(groups) -> None:
    """厂房锁：这些组**这一轮**真的调不到，enable_group 也揽不回来。

    给业务系统的「使用权不给拆房权」落地用：AI 在酿酒场景里只需要车间接口，
    文件、命令行、代码这些组一旦在场，它就能绕过接口去改数据库或改程序本身，
    应用层角色矩阵再严也没用。锁的是组，不是单个工具——漏一个工具就等于没锁。
    """
    global DENY_GROUPS
    DENY_GROUPS = set(groups or ())


def deny_groups() -> set:
    return set(DENY_GROUPS)



def active() -> set | None:
    return ACTIVE_GROUPS


def is_active(group: str) -> bool:
    if group in DENY_GROUPS:
        return False                     # 厂房锁优先：全量下发也扣掉
    if ACTIVE_GROUPS is None:
        return True
    return group in ACTIVE_GROUPS


def parked() -> dict:
    """挂起中（没下发）的工具，按组汇总：{组名: [工具名]}。

    给 system prompt 里那句「挂起待激活」用——不说这一句，
    模型会以为手上没有这些能力，直接告诉用户「做不到」。
    被厂房锁点名的组不算「挂起」：它是这轮不许开，写成挂起等于骗模型去 enable_group。
    """
    if ACTIVE_GROUPS is None:
        return {}
    out = {}
    for t in REGISTRY.values():
        if t.group in DENY_GROUPS:
            continue
        if t.blocked_reason() is None and not is_active(t.group):
            out.setdefault(t.group, []).append(t.name)
    return {k: sorted(v) for k, v in out.items()}


def schemas(group: str = None) -> list:
    return [t.schema() for t in REGISTRY.values()
            if t.blocked_reason() is None
            and (group is None or t.group == group)
            and is_active(t.group)]


def groups() -> dict:
    """{组名: [工具名]}，界面按组展示用。"""
    out = {}
    for t in REGISTRY.values():
        out.setdefault(t.group, []).append(t.name)
    return {k: sorted(v) for k, v in out.items()}
