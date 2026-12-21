"""断网时的后手：别只回一句"连不上"，把"还能怎么干"一并说清。

用户的机器常常会断网（或者说，网不稳）。断了以后壳里那一屏如果只有
`urllib.error.URLError: <urlopen error [Errno 11001] getaddrinfo failed>`，
用户得到的信息是"坏了"，而不是"你现在该点哪儿"。

这里做两件事：
  ① 把异常里那串英文认成三种人话——没网 / 服务没起 / 太慢；
  ② 顺手探一下本机那几台（8686 llama.cpp、8080 Strata）在不在，在就告诉用户
     "切过去就能不靠网接着干"，不在就说清"得先把启动器点起来"。

只在**出错那一刻**探，不预热、不后台轮询——正常干活时一秒钟都不多花。
"""
# 报错文本里出现这些，基本就是"网断了"。11001/10051 是 Windows 的 DNS 失败码，
# getaddrinfo 是 Linux/macOS 与 Python 对自己说的同一件事。
OFFLINE_WORDS = (
    "getaddrinfo", "name or service not known", "nodename nor servname",
    "temporary failure in name resolution", "11001", "10051", "10050",
    "no address associated", "network is unreachable", "网络不可达",
)
# 端口没人应答：对云端是地址写错，对本机就是"服务没起"。
REFUSED_WORDS = ("connection refused", "10061", "actively refused", "拒绝", "refused")
SLOW_WORDS = ("timed out", "timeout", "10060", "超时")


def classify(reason) -> str:
    """把一串英文的失败原因归成四类：offline / refused / slow / other。"""
    t = str(reason or "").lower()
    if any(w.lower() in t for w in OFFLINE_WORDS):
        return "offline"
    if any(w.lower() in t for w in REFUSED_WORDS):
        return "refused"
    if any(w.lower() in t for w in SLOW_WORDS):
        return "slow"
    return "other"


_SICK = {
    "offline": "域名解析不动，这会儿多半是没网",
    "refused": "那头端口没有应答（服务没起，或者地址写错了）",
    "slow": "半天没回话（网络慢，或者模型还在预热）",
    "other": "一时连不上",
}


def _local_others(cfg: dict, used: str) -> list:
    """除当前这台以外的本机后端（只认 127.0.0.1 / localhost 这类地址）。"""
    from . import engine

    out = []
    for name in (cfg.get("providers") or {}):
        if name == used:
            continue
        url = (cfg["providers"][name] or {}).get("base_url") or ""
        if engine.is_local_url(url):
            out.append((name, (cfg["providers"][name] or {}).get("label") or name, url))
    return out


def hint(cfg: dict, used: str, reason, url: str = "") -> str:
    """一句话说清"为什么连不上"，再给一条能立刻走的路。

    `url` 是当前这台的地址，进来只为把话说全；`reason` 是异常原文——
    认得出来的（没网 / 没起 / 太慢）就不把它原样甩给用户，认不出来的才带上，
    免得"未知的毛病"被我们用人话一包就查不下去了。
    """
    kind = classify(reason)
    provs = cfg.get("providers") or {}
    label = (provs.get(used) or {}).get("label") or used
    where = f"（{url}）" if url else ""
    if kind == "other":
        say = f"连不上 {label}{where}：{reason}。检查网络或接口地址。"
    else:
        say = f"连不上 {label}{where}：{_SICK[kind]}。"
    if kind == "offline" and used != "local":
        say += "云端要网，断了就换本机那条路。"

    from . import engine

    ups, downs = [], []
    for name, lab, url in _local_others(cfg, used):
        st = engine.health(url, timeout=1.2)
        state = (st or {}).get("state")
        if state in ("ok", "loading"):
            more = "（还在加载模型，问它会等一会儿）" if state == "loading" else ""
            ups.append(f"「{lab}」起着{more}")
        else:
            downs.append(f"「{lab}」没起")
    if ups:
        say += ("后手：本机 " + "、".join(ups) + "——到设置里把服务商切过去，"
                "就能不靠网接着干。")
    elif downs:
        say += ("后手：本机" + "、".join(downs) +
                "。桌面那个「启动器」点一下会自己加载模型，起好了再切过去。")
    return say
