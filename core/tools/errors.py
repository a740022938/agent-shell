"""工具失败分类：把一次工具失败归到可处置的类别，调度层据此决定重试 / 缓存 / 提示。

只做归类，不给换手指令（那是 handoff.py 的活）；两层各管一段。

六个类别：
    param       参数错：缺必填、类型不符、JSON 解析失败、未知工具名——改参数才可能成
    permission  权限/越界：目录不在放行名单、被拒访问、危险工具未放行——重试没用
    not_found   目标不存在：文件 / 控件 / 命令找不到——先确认存在再动手
    timeout     超时：工具等到上限没回来——可缩小范围再来一次
    network     网络：连接被拒 / 5xx / DNS 不通——瞬时抖动，可短退避重试
    runtime     其余：程序自己崩了、未预期异常——不自动重试，交回模型判断

判定顺序：先认异常类型，认不出再按错误文本关键词兜底；都认不出归 runtime。
纯函数，不碰注册表、不发事件，方便单测。
"""
import errno
import json
import socket

# 类别常量（日志 / 界面 / 调度按名字对齐，别改字符串）
PARAM = "param"
PERMISSION = "permission"
NOT_FOUND = "not_found"
TIMEOUT = "timeout"
NETWORK = "network"
RUNTIME = "runtime"

# 允许自动重试的类别：只有瞬时抖动才值得再来一次。
# 参数错 / 权限错 / 找不到文件 / 程序崩了，重试只会再撞同一堵墙。
RETRYABLE = {TIMEOUT, NETWORK}

# 每类一句人话说明（给日志和界面看，不回灌给模型）
KIND_LABEL = {
    PARAM: "参数错误",
    PERMISSION: "权限或越界",
    NOT_FOUND: "目标不存在",
    TIMEOUT: "超时",
    NETWORK: "网络问题",
    RUNTIME: "程序错误",
}

# 文本关键词 → 类别（小写子串即可）。越具体越靠前，先命中先给。
_TEXT_RULES = [
    (PERMISSION, (
        "路径越界", "不在工作目录", "不在允许", "permissionerror", "拒绝访问",
        "access is denied", "0x80070005", "未放行", "disabled",
    )),
    (NOT_FOUND, (
        "filenotfound", "no such file", "找不到文件", "找不到路径", "找不到控件",
        "找不到文本", "找不到命令", "does not exist", "系统找不到指定的", "element not found",
        "no element", "没有找到", "命令不存在", "commandnotfound", "不是内部或外部命令",
        "cannot find", "cannot open", "unable to find",
    )),
    (TIMEOUT, (
        "timed out", "timeout", "超时", "等待响应超时", "timeoutexpired",
    )),
    (NETWORK, (
        "502", "503", "504", "connection refused", "连接被拒绝", "无法连接",
        "connection error", "connectionreset", "connectionaborted",
        "name or service not known", "dns", "socket timeout", "urlerror",
        "connectionclosed", "remote end closed", "broken pipe", "管道断开",
    )),
    (PARAM, (
        "缺少必填参数", "类型应为", "取值须是", "参数校验未通过", "未知工具",
        "arguments 必须是", "json 解析", "extra data",
    )),
]


def classify(exc=None, text: str = "") -> tuple[str, str]:
    """归到一个类别。返回 (kind, 中文标签)。

    exc   抛上来的异常对象；text  已经拼成文本的错误说明（兜底匹配用）。
    两个都给时，类型判定优先；类型拿不准再走文本关键词。
    """
    kind = _by_type(exc)
    if kind is None:
        kind = _by_text(text)
    if kind is None:
        kind = RUNTIME
    return kind, KIND_LABEL[kind]


def _by_type(exc) -> str | None:
    if exc is None:
        return None
    if isinstance(exc, (KeyError,)):
        return PARAM
    # 读文件编码错不是调用方参数问题，归程序错（不重试，行为安全）；
    # 必须排在 ValueError 分支之前，否则会被误归 PARAM。
    if isinstance(exc, UnicodeDecodeError):
        return RUNTIME
    if isinstance(exc, (ValueError, TypeError, json.JSONDecodeError)):
        return PARAM
    if isinstance(exc, PermissionError):
        return PERMISSION
    if isinstance(exc, FileNotFoundError) or isinstance(exc, NotADirectoryError):
        return NOT_FOUND
    # IsADirectoryError 是 OSError 子类：把目录当文件访问，对象口径不符，先确认目标。
    # 必须排在下面的 OSError errno 分支之前，否则会被兜底成 None。
    if isinstance(exc, IsADirectoryError):
        return NOT_FOUND
    # 注：Python 里 socket.timeout 就是内置 TimeoutError 的别名（同一对象），
    # 类型层无法区分，统一按 TIMEOUT 口径；文本兜底再按关键词细分。
    if isinstance(exc, TimeoutError):
        return TIMEOUT
    # subprocess.TimeoutExpired 不是 TimeoutError 的子类，单独认
    if exc.__class__.__name__ == "TimeoutExpired":
        return TIMEOUT
    # subprocess.CalledProcessError：命令自身退出码非 0，属程序/命令错，不重试。
    # 按类名判，对齐 TimeoutExpired 写法，不引入 subprocess 硬依赖。
    if exc.__class__.__name__ == "CalledProcessError":
        return RUNTIME
    if isinstance(exc, ConnectionError):
        # BrokenPipeError 是 ConnectionError 子类：管道/连接被断开，偏瞬时抖动，
        # 按 network 口径可短退避重试，与现有网络错一致。
        return NETWORK
    if isinstance(exc, socket.gaierror):
        return NETWORK
    # FileExistsError：目标已存在 / 写冲突，非瞬时，不重试。
    # 同样是 OSError 子类，排在 errno 分支之前显式归类。
    if isinstance(exc, FileExistsError):
        return RUNTIME
    # OSError 按 errno 细分：EPERM/EACCES 归权限，ENOENT 归找不到
    if isinstance(exc, OSError):
        if exc.errno in (errno.EPERM, errno.EACCES):
            return PERMISSION
        if exc.errno == errno.ENOENT:
            return NOT_FOUND
        return None
    return None


def _by_text(text: str) -> str | None:
    low = (text or "").lower()
    if not low:
        return None
    for kind, keys in _TEXT_RULES:
        if any(k in low for k in keys):
            return kind
    return None


def is_retryable(kind: str) -> bool:
    """这个类别值不值得自动重试。"""
    return kind in RETRYABLE
