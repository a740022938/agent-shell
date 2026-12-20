"""多媒体工具箱的转接器 —— 一个 MCP 插头，把工具箱 12 个功能摆给 Agent 用。

为什么是这一层而不是改工具箱：
    工具箱的每个功能页最后都落成「一个脚本 + 一串命令行参数」，
    `features/<名>.py` 里的 SPEC 声明了脚本在哪、参数叫什么、哪些必填。
    `pro_plugin.argv()` 负责把 SPEC 编译成命令行。
    所以「接进来」不需要工具箱改一个字节——只要照着 SPEC 再拼一次 argv。

为什么用工具箱自己的 venv 跑本文件：
    SPEC 里有些默认值是模块顶层算出来的（配音的默认音色要扫一遍 examples/），
    静态解析拿不到。得真 import。而 import 又要 pro_paths 在 sys.path 上。
    所以本文件不归 agent-shell 的 venv 管，归工具箱的 3.13 管——
    它只做「读表 + 起子进程」，真正干活的是子进程，依赖还是各管各的。

为什么不能直接 import pro_plugin 复用 argv()：
    它顶层 `from PySide6 import ...`。为了拼几个字符串把整个 Qt 拖进
    一个 stdio 进程里，启动就慢两秒，还多一堆用不上的依赖。
    所以下面 _argv() 是**照抄规则重写**的——规则只有六条，抄比引入便宜。
    规则要是变了（features/_模板.py 会记），这里得跟着改，别指望自动同步。

协议：stdio，每行一个 JSON-RPC 2.0。stdout 只放协议消息，日志走 stderr。

启动（agent-shell 的 config.json → mcp.servers.media）：
    E:\\AI\\工具箱Pro\\venv\\Scripts\\python.exe D:\\agent-shell\\mcp\\media_server.py
"""
import importlib.util
import json
import os
import re
import subprocess
import sys
import time

TOOLBOX = os.environ.get("TOOLBOX_PRO", r"E:\AI\工具箱Pro")

# 功能 key → (MCP 工具名, 大概要多久, 给人看的补充)
# 名字必须是 ASCII：MCP 的工具名模型要拿去当函数名用。
# 「大概要多久」写进描述里，模型看到才会先跟用户打招呼再动手。
NAMES = {
    "配音":        ("tts_speak",        "几十秒",  "给一段台词出一段 wav 旁白"),
    "音乐生成":    ("music_make",       "约 1 分钟", "按文字描述生成一段音乐"),
    "图片超清":    ("image_upscale",    "几分钟",  "单张图片放大提清"),
    "图片降噪":    ("image_denoise",    "几十秒",  "去颗粒，1:1 不放大"),
    "裁边框":      ("image_trim",       "几秒",    "自动裁掉四周白边"),
    "视频超分":    ("video_upscale",    "十分钟起", "视频逐帧超分，很慢"),
    "视频压缩":    ("video_compress",   "视片长",  "压体积，画质尽量保住"),
    "视频透明底":  ("video_matte",      "视片长",  "抠人像出透明底视频"),
    "视频综合增强": ("video_enhance",   "十几分钟", "超分 + 修脸 + 提清一条龙"),
    "综合增强":    ("image_enhance",    "几分钟",  "图片的超分 + 修脸组合"),
    "两段式精修":  ("image_refine",     "十几分钟", "先粗修再精修两遍"),
    "批量处理":    ("batch_run",        "看内容",  "一条流程套一批参数"),
    "引擎对测":    ("engine_bench",     "几分钟",  "对比两个引擎谁出得好（开发用）"),
}

SKIP_DEV = True          # 默认不把「开发用」的页暴露给模型


def log(*a):
    print(*a, file=sys.stderr, flush=True)


# ---------------------------------------------------------------- 读表

def load_specs():
    """扫 toolbox 的 features/，返回 {key: spec}。坏页跳过，不影响别的。"""
    if not os.path.isdir(os.path.join(TOOLBOX, "features")):
        raise RuntimeError(f"找不到工具箱：{TOOLBOX}\\features\n"
                           f"用环境变量 TOOLBOX_PRO 指过去，或者改本文件顶部 TOOLBOX")
    sys.path.insert(0, TOOLBOX)
    import features as feat_pkg                 # noqa: PLC0415  必须在 sys.path 之后
    specs = feat_pkg.load_all(os.path.join(TOOLBOX, "features"),
                              log=lambda s: log(s))
    if SKIP_DEV:
        specs = {k: s for k, s in specs.items() if not s.get("dev")}
    return specs


def _py():
    """工具箱自己的解释器：3.13，装了 PySide6 和全部依赖。"""
    p = os.path.join(TOOLBOX, "venv", "Scripts", "python.exe")
    return p if os.path.exists(p) else sys.executable


# ---------------------------------------------------------------- SPEC → schema

_TYPE = {"int": "integer", "float": "number", "bool": "boolean",
         "choice": "string", "text": "string", "texts": "string",
         "file": "string", "folder": "string", "path": "string"}


def _schema(spec):
    """把一个 SPEC 的参数表翻译成 MCP 的 inputSchema。

    只翻译模型用得上的：名称、类型、取值、必填、说明。
    min/max/step 这些给控件用的约束也带上——模型看得见就不会填个离谱的数。
    """
    props, need = {}, []
    for p in spec.get("params") or []:
        name = p.get("name")
        if not name:
            continue
        typ = p.get("type", "text")
        js = {"type": _TYPE.get(typ, "string")}
        js["description"] = " / ".join(x for x in (p.get("label"), p.get("tip")) if x)
        if typ == "choice":
            vals = [v for _label, v in (p.get("choices") or [])]
            # 值短才塞 enum。配音的"音色"取值是 examples 下的绝对路径，
            # 十几个盘符塞进 schema 又占上下文又没法选——模型还得原样背一串路径。
            # 这种留给它自由填：不填就走脚本自己的默认音色，那才是正常用法。
            def _plain(v):
                s = str(v)
                # 短、又不是路径（音色那种 examples\voice_01.wav），才适合当枚举
                return len(s) <= 24 and "\\" not in s and ":" not in s and "/" not in s
            if vals and all(_plain(v) for v in vals):
                js["enum"] = vals
            else:
                labels = [str(lab) for lab, _v in (p.get("choices") or [])][:8]
                if labels:
                    js["description"] += ("（可选：" + "、".join(labels) + "…；"
                                          "不填用默认）")
        if typ in ("int", "float"):
            if p.get("min") is not None:
                js["minimum"] = p["min"]
            if p.get("max") is not None:
                js["maximum"] = p["max"]
        if typ in ("file", "folder"):
            js["description"] += "（绝对路径）"
        props[name] = js
        # bool 永远不必填：不勾就是不传这个开关
        if p.get("required") and typ != "bool":
            need.append(name)

    if spec.get("inputs") == "files":
        props["paths"] = {"type": "array", "items": {"type": "string"},
                          "description": "要处理的文件绝对路径，可以给多个"}
        need.append("paths")
    return {"type": "object", "properties": props, "required": need}


def _tool_of(key, spec):
    tool_name, cost, extra = NAMES.get(key, (_slug(key), "", ""))
    desc = f"[多媒体工具箱·{key}] {spec.get('desc') or extra}"[:600]
    desc += f"\n【耗时】{cost or '不确定'}。超过一两分钟的活，先说一声再动手。"
    desc += f"\n【退出码】0 成功 / 1 部分失败 / 2 参数或环境错 / 3 处理崩了 / 130 被中断"
    return {"name": tool_name, "description": desc, "inputSchema": _schema(spec)}


def _slug(key):
    """没有英文名时兜底：中文逐字转拼音太重，退成 plug_<序号> 由人补表。"""
    return "plug_" + "".join(f"{ord(c):x}" for c in key)[:12]


# ---------------------------------------------------------------- argv 编译

def clean_path(v):
    """路径去引号：资源管理器「复制为路径」会带英文双引号。"""
    s = str(v or "").strip()
    for _ in range(3):
        t = s.strip('"').strip("'").strip()
        if t == s:
            break
        s = t
    return s


def _argv(spec, args):
    """照 pro_plugin.argv() 的六条规则拼命令行（不 import 那个文件，见文件头）。

    1. 相对脚本路径以 SPEC 文件所在目录为基准
    2. flag 默认 --参数名（下划线转短横线），SPEC 可显式写 arg="--xxx"
    3. bool：真就传这个开关；negate=True 则反过来（假才传）
    4. file/folder 路径去引号
    5. 空值：required 抛错，不 required 就跳过
    6. inputs=files 时，把 paths 追加在最后
    """
    script = spec.get("script") or ""
    if not os.path.isabs(script):
        script = os.path.normpath(
            os.path.join(os.path.dirname(spec.get("_file") or ""), script))
    if not os.path.exists(script):
        raise ValueError(f"功能脚本不存在：{script}")

    out = [script]
    for p in spec.get("params") or []:
        name = p.get("name")
        if not name:
            continue
        v = args.get(name)
        flag = p.get("arg") or "--" + name.replace("_", "-")
        if p.get("type") == "bool":
            v = bool(v)
            if v and not p.get("negate"):
                out.append(flag)
            elif not v and p.get("negate"):
                out.append(flag)
            continue
        if v is None or v == "":
            if p.get("required"):
                raise ValueError(f"「{p.get('label') or name}」是必填的，没给")
            # derive="out"：输出名留空时按输入文件推一个（工具箱里的老规矩）
            if p.get("derive") == "out" and args.get("in"):
                stem, ext = os.path.splitext(str(args["in"]))
                v = stem + (p.get("suffix") or "-out") + (p.get("ext") or ext or ".mp4")
            else:
                continue
        if p.get("type") in ("file", "folder", "path") and isinstance(v, str):
            v = clean_path(v)
        out.extend([flag, str(v)])

    if spec.get("inputs") == "files":
        paths = [clean_path(x) for x in (args.get("paths") or []) if str(x).strip()]
        if not paths:
            raise ValueError("这个功能要输入文件：给 paths 一个或多个绝对路径")
        out.extend(paths)
    return out


# ---------------------------------------------------------------- 真跑

PRODUCT = "产物："          # 工具箱约定的产物行，但实际不止一种写法（见 RE_PRODUCT）

# 工具箱里产物行的前缀其实不统一：官方协议是「产物：」，可裁边框等几个脚本
# 打的是「成片：」，批量链路打「产出：」「输出：」。宽着认，认完还要验文件在不在，
# 这样「输出：检测到 3 个边框」这种非路径的行不会被当成产物。
RE_PRODUCT = re.compile(r"^\s*(?:产物|成片|产出|输出)\s*[：:]\s*(.+?)\s*$")
_EXT = (r"(?:png|jpe?g|webp|bmp|tiff?|gif"
        r"|mp4|mov|mkv|avi|webm"
        r"|wav|mp3|m4a|flac|ogg|aac)")
# 「成片：D:\x\y.png（0.0 MB）」——路径后面还挂个体积注，按扩展名截断
RE_PATH = re.compile(r"^(.*?\.(?:%s))" % _EXT, re.I)


def _products(lines):
    """从输出里捞产物绝对路径：认多种前缀，且必须真实存在。"""
    out = []
    for ln in lines:
        m = RE_PRODUCT.match(ln)
        if not m:
            continue
        cand = m.group(1).strip().strip('"').strip("'")
        g = RE_PATH.match(cand)
        if g:
            cand = g.group(1)
        if os.path.isfile(cand) and cand not in out:
            out.append(cand)
    return out


def run_spec(key, spec, args):
    """起一个子进程跑这个功能，等它结束。返回 (给模型看的文本, 是否失败)。"""
    argv = _argv(spec, args)                 # 参数不对在这里就抛，不必起进程
    cmd = [_py()] + argv
    log("跑：" + " ".join(cmd)[:400])
    t0 = time.time()
    try:
        p = subprocess.run(
            cmd, cwd=TOOLBOX,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace",
            timeout=None,                     # 超时交给 MCP 客户端那一侧管
        )
        code, body = p.returncode, p.stdout or ""
    except FileNotFoundError as e:
        return f"起不来：{e}", True
    except Exception as e:                    # noqa: BLE001
        return f"{type(e).__name__}: {e}", True

    el = time.time() - t0
    lines = [ln.rstrip() for ln in body.splitlines() if ln.strip()]
    made = _products(lines)
    tail = "\n".join(lines[-12:])

    head = {"0": "成功",
            "1": "跑完了，有一部分失败",
            "2": "参数或环境不对",
            "3": "处理过程中崩了",
            "130": "被中断"}.get(str(code), f"退出码 {code}")
    out = [f"【{key}】{head}，用时 {el:.1f}s"]
    if made:
        out.append("产物（可以直接用绝对路径引用）：")
        out += [f"  {m}" for m in made]
        # 机器标记：agent 那侧靠它把这几个文件变成对话里的卡（图出缩略、音出播放条）。
        # 与 core/artifacts.py 的 MARK 必须一致——这里跑在工具箱的 venv 里，
        # import 不了 agent-shell 的 core，只能靠约定对齐。
        out += [f"__ART__ {m}" for m in made]
    # 没出东西或者出了岔子，才把尾巴贴出来——正常出片时贴日志只是噪声
    if code not in (0, 1) or not made:
        out.append("—— 末尾输出 ——")
        out.append(tail or "（没有输出）")
    return "\n".join(out), code not in (0, 1) or not made


# ---------------------------------------------------------------- 协议

def reply(mid, result=None, error=None):
    msg = {"jsonrpc": "2.0", "id": mid}
    if error is not None:
        msg["error"] = error
    else:
        msg["result"] = result
    sys.stdout.write(json.dumps(msg, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def main():
    for s in (sys.stdin, sys.stdout):
        try:
            s.reconfigure(encoding="utf-8")
        except Exception:                    # noqa: BLE001
            pass

    log(f"media 插头起来了，工具箱：{TOOLBOX}")
    specs = load_specs()
    by_tool = {}
    for key, spec in specs.items():
        t = _tool_of(key, spec)
        by_tool[t["name"]] = (key, spec)
    log(f"挂了 {len(by_tool)} 个工具：" + "、".join(by_tool))

    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue
        mid = msg.get("id")
        method = msg.get("method")
        if method is None:
            continue

        if method == "initialize":
            reply(mid, {
                "protocolVersion": msg.get("params", {}).get("protocolVersion")
                                   or "2025-06-18",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "media", "version": "1.0"},
            })
        elif method == "notifications/initialized":
            continue
        elif method == "ping":
            reply(mid, {})
        elif method == "tools/list":
            reply(mid, {"tools": [t for t in (_tool_of(k, s) for k, s in specs.items())]})
        elif method == "tools/call":
            p = msg.get("params") or {}
            name = p.get("name")
            hit = by_tool.get(name)
            if not hit:
                reply(mid, error={"code": -32602, "message": f"没有这个工具：{name}"})
                continue
            key, spec = hit
            try:
                text, bad = run_spec(key, spec, p.get("arguments") or {})
            except ValueError as e:          # 参数问题：让模型自己改，不算服务器崩
                reply(mid, {"content": [{"type": "text", "text": str(e)}],
                            "isError": True})
            except Exception as e:           # noqa: BLE001
                reply(mid, {"content": [{"type": "text",
                                         "text": f"{type(e).__name__}: {e}"}],
                            "isError": True})
            else:
                reply(mid, {"content": [{"type": "text", "text": text}],
                            "isError": bad})
        else:
            reply(mid, error={"code": -32601, "message": f"不支持的方法：{method}"})


if __name__ == "__main__":
    main()
