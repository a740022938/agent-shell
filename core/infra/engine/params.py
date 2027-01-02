# -*- coding: utf-8 -*-
"""引擎可调参数：manifest 里那段 `params`，以及「值 → 命令行」的拼装（S7m-2c-3）。

**为什么要这一段。** 2c-1 下载、2c-2 切版之后，引擎能装能换，但「上下文多大、
几层给显卡」还锁在 manifest 的 `args` 里——用户想改只能去翻 json，翻错了就是
一个起不来的黑窗。LocModel 那边每个引擎一页参数表单，改完点「保存并重启」，
这条路是对的：**参数是数据，界面照着数据长**。

于是 manifest 多一段：

    "params": [
      {"key": "ctx", "label": "上下文", "type": "int", "arg": "-c",
       "default": 32768, "min": 512, "max": 262144, "step": 512,
       "suffix": "tokens", "hint": "显存不够先降这个"},
      {"key": "flash", "type": "bool", "arg": "-fa", "default": true},
      {"key": "kv", "type": "choice", "arg": "-ctk", "also": ["-ctv"],
       "options": [{"value": "f16", "label": "f16"}, {"value": "q8_0", "label": "q8_0"}]},
      {"key": "extra", "label": "额外参数", "type": "args"}
    ]

`args` 是「这版固定要带的」，`params` 是「用户可以改的」，两段各管一段。
拼命令行时基础参数在前、可调参数在后——llama.cpp 认后写的，先写死的就压住了。

**安全边界不变**：这里只做字符串拼装，不执行任何东西；`args` 类型那一段也只
按空格/引号切词，不做 shell 展开（`$(...)` 之类原样当普通字符）。
"""
from __future__ import annotations

from dataclasses import dataclass

TYPES = ("int", "float", "bool", "choice", "text", "args", "model")


class ParamError(ValueError):
    """params 段写错了（缺 key、type 不认识、选项没给……）。"""


@dataclass(frozen=True)
class Param:
    key: str
    label: str = ""
    type: str = "text"
    arg: str = ""
    also: tuple = ()            # 同一个值再喂给第二个开关（如 -ctk / -ctv）
    default: object = None
    minimum: float = None
    maximum: float = None
    step: float = None
    suffix: str = ""
    hint: str = ""
    options: tuple = ()         # ((value, label), ...)
    skip_zero: bool = False     # 值为 0 时不拼这一项（`--n-cpu-moe 0` 会把稠密模型带崩）
    group: str = ""             # 参数页上的分组标题；换组就多一条分隔线

    def brief(self) -> dict:
        return {"key": self.key, "label": self.label or self.key,
                "type": self.type, "arg": self.arg, "default": self.default,
                "min": self.minimum, "max": self.maximum, "step": self.step,
                "suffix": self.suffix, "hint": self.hint,
                "skip_zero": self.skip_zero, "group": self.group,
                "options": [{"value": v, "label": t} for v, t in self.options]}

    def is_open(self) -> bool:
        """这一项用户真能改（args 那类自由输入也算）。"""
        return self.type in TYPES


def _num(v, name):
    try:
        return float(v)
    except (TypeError, ValueError):
        raise ParamError(f"{name}：{v!r} 不是数字") from None


def _options(raw, name):
    if not isinstance(raw, list) or not raw:
        raise ParamError(f"{name}：choice 得给 options（非空列表）")
    out = []
    for it in raw:
        if isinstance(it, dict):
            v = str(it.get("value") or "").strip()
            t = str(it.get("label") or v).strip()
        else:
            v = str(it or "").strip()
            t = v
        if not v:
            raise ParamError(f"{name}：options 里有一项没 value")
        out.append((v, t))
    return tuple(out)


def parse(raw, owner: str = "") -> tuple:
    """把 manifest 的 params 段读成 Param 列表。坏一处就报出来，别静默跳过。"""
    if raw is None:
        return ()
    if not isinstance(raw, list):
        raise ParamError(f"{owner}：params 必须是列表")
    out, seen = [], set()
    for i, it in enumerate(raw):
        if not isinstance(it, dict):
            raise ParamError(f"{owner}：params[{i}] 不是对象")
        key = str(it.get("key") or "").strip()
        if not key:
            raise ParamError(f"{owner}：params[{i}] 缺 key")
        if key in seen:
            raise ParamError(f"{owner}：params 里 key {key!r} 重了")
        seen.add(key)
        typ = str(it.get("type") or "text").strip()
        if typ not in TYPES:
            raise ParamError(f"{owner}：{key} 的 type 只能是 {'/'.join(TYPES)}，"
                             f"给的是 {typ!r}")
        extra = it.get("also") or []
        if not isinstance(extra, list):
            raise ParamError(f"{owner}：{key} 的 also 必须是列表")
        default = it.get("default")
        grp = str(it.get("group") or "")
        if typ == "int":
            default = int(_num(default if default is not None else 0, f"{owner}.{key}"))
        elif typ == "float":
            default = _num(default if default is not None else 0.0, f"{owner}.{key}")
        elif typ == "bool":
            default = bool(default)
        elif typ == "choice":
            opts = _options(it.get("options"), f"{owner}.{key}")
            vals = [v for v, _ in opts]
            if default is None:
                default = vals[0]
            default = str(default)
            if default not in vals:
                raise ParamError(f"{owner}：{key} 的默认值 {default!r} 不在 options 里")
            out.append(Param(key=key, label=str(it.get("label") or key), type=typ,
                             arg=str(it.get("arg") or "").strip(),
                             also=tuple(str(a) for a in extra), default=default,
                             suffix=str(it.get("suffix") or ""),
                             hint=str(it.get("hint") or ""), options=opts, group=grp))
            continue
        elif typ == "args":
            out.append(Param(key=key, label=str(it.get("label") or key), type=typ,
                             default=str(default or ""),
                             hint=str(it.get("hint") or ""), group=grp))
            continue
        out.append(Param(
            key=key, label=str(it.get("label") or key), type=typ,
            arg=str(it.get("arg") or "").strip(),
            also=tuple(str(a) for a in extra), default=default,
            minimum=None if it.get("min") is None else _num(it["min"], f"{owner}.{key}"),
            maximum=None if it.get("max") is None else _num(it["max"], f"{owner}.{key}"),
            step=None if it.get("step") is None else _num(it["step"], f"{owner}.{key}"),
            suffix=str(it.get("suffix") or ""), hint=str(it.get("hint") or ""),
            skip_zero=bool(it.get("skip_zero")), group=grp))
    return tuple(out)


def defaults(params) -> dict:
    """一套默认值（「恢复默认」就是回到这个）。"""
    return {p.key: p.default for p in params or ()}


def coerce(p: Param, value):
    """把界面/配置文件里的值规整成这一项的类型。认不出就回默认，别让脏值进命令行。"""
    if p.type == "bool":
        if isinstance(value, str):
            return value.strip().lower() in ("1", "true", "on", "yes", "开")
        return bool(value)
    if p.type in ("int", "float"):
        try:
            v = float(value)
        except (TypeError, ValueError):
            return p.default
        if p.type == "int":
            v = int(round(v))
        if p.minimum is not None:
            v = max(p.minimum, v)
        if p.maximum is not None:
            v = min(p.maximum, v)
        return int(v) if p.type == "int" else float(v)
    if p.type == "choice":
        v = str(value if value is not None else "").strip()
        vals = [x for x, _ in p.options]
        return v if v in vals else p.default
    if p.type == "args":
        return str(value or "")
    return str(value if value is not None else "")


def normalize(params, values) -> dict:
    """整份值表过一遍 coerce，缺的补默认（存盘/起进程前都走它）。"""
    vals = dict(values or {})
    out = {}
    for p in params or ():
        out[p.key] = coerce(p, vals.get(p.key, p.default))
    return out


def split_args(text: str) -> list:
    """把「额外参数」那一格切成 argv：只认空白和双引号，不做 shell 展开。

    不用 shlex：Windows 路径里的反斜杠在 posix 模式下会被当转义吃掉
    （`D:\\AI-Models\\x.gguf` 出来就少了几根），那是真会起不来的坑。
    """
    out, cur, quoted = [], "", False
    for ch in str(text or ""):
        if ch == '"':
            quoted = not quoted
            continue
        if ch.isspace() and not quoted:
            if cur:
                out.append(cur)
                cur = ""
            continue
        cur += ch
    if cur:
        out.append(cur)
    return out


_KEY_RE = None


def _is_key(tok: str) -> bool:
    """这段 tok 是不是一个参数名（`-m` / `--vae`）。

    **只认「横线 + 字母开头」**：`-1`（负数）、`0.5`（裸值）、`D:\\x.gguf`（路径）
    都不是参数名。识图这一步决定了「同名覆盖」能不能只动那一个词，所以宁严不宽。
    """
    global _KEY_RE
    if _KEY_RE is None:
        import re
        _KEY_RE = re.compile(r"^-{1,2}[A-Za-z][A-Za-z0-9_\-]*$")
    return bool(_KEY_RE.match(tok or ""))


def override_args(tail, extra) -> list:
    """把 `extra` 里的参数**覆盖**到 `tail` 上：同名的换掉，新名的追加（S7m-2c-13o）。

    同一台 sd-server 要干两件不同的事（出图用 H3 那套、出视频用 LTX-2.3 那套），
    两套的模型/VAE/文本编码器全不一样。manifest 只能写一套，于是启动时临时覆盖：
    `-m`、`--vae`、`--llm` 这类**同名键**换成视频那套，`--embeddings-connectors`、
    `--audio-vae` 这类 manifest 里没有的键**追加**到后面。

    **为什么要删掉旧键的值再追加**，而不是原地替换：`-m a.gguf` 变 `-m b.gguf`
    看着简单，但 `--model` 这类既有 `flag value` 又有 `flag=value` 写法的键，
    原地改容易漏掉它后面的值（例如 `-m` 后面跟了两个参数时就错位了）。整段摘掉再
    统一追加，位置干净，也便于一眼看懂。

    `extra` 里认不出的裸词（前面没有参数名）原样追加，不吞——宁可让引擎自己报错。
    """
    tail = [str(x) for x in (tail or ())]
    extra = [str(x) for x in (extra or ())]
    if not extra:
        return list(tail)

    pairs: list = []                       # [(名字 or None, [值...])]
    cur = None
    for tok in extra:
        if _is_key(tok):
            cur = [tok, []]
            pairs.append(cur)
        elif cur is None:
            pairs.append([None, [tok]])    # 裸词：原样往后放
        else:
            cur[1].append(tok)

    names = {k for k, _ in pairs if k}
    out: list = []
    i = 0
    while i < len(tail):
        tok = tail[i]
        if _is_key(tok) and tok in names:
            i += 1
            while i < len(tail) and not _is_key(tail[i]):
                i += 1
            continue                       # 整段（名字 + 它的值）都摘掉
        out.append(tok)
        i += 1

    for k, vals in pairs:
        if k:
            out.append(k)
        out.extend(vals)
    return out


def build_args(params, values=None, base=()) -> list:
    """基础参数 + 可调参数 → 真正的 argv 尾巴。

    `base` 是 manifest 里写死的那段（排在前面），`params` 拼在后面，
    所以用户在界面上改的值能压住写死的默认。
    """
    vals = normalize(params, values)
    out = [str(a) for a in (base or ())]
    for p in params or ():
        v = vals.get(p.key, p.default)
        if p.type == "bool":
            if v and p.arg:
                out.append(p.arg)
            continue
        if p.type == "args":
            out.extend(split_args(v))
            continue
        if v is None or v == "":
            continue
        if p.skip_zero and v in (0, 0.0):
            # `--n-cpu-moe 0` 对稠密模型是直接崩（"MoE cache requires a MoE model"），
            # 所以「0 就当没这一项」，不许把它拼进去。
            continue
        if p.arg:
            out.append(p.arg)
        out.append(str(v))
        for a in p.also:
            out.extend([a, str(v)])
    return out


__all__ = ["TYPES", "ParamError", "Param", "parse", "defaults", "coerce",
           "normalize", "split_args", "build_args"]
