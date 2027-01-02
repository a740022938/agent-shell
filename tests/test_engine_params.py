"""引擎可调参数 + 总览（S7m-2c-3）：界面照 manifest 长表单，值拼进命令行。

验七件事：
    1. `params.parse` 按顺序读出每一项，坏段指名道姓地拒（缺 key / key 重 /
       type 不认识 / choice 没 options / 默认值不在选项里）；
    2. `coerce` 把脏值拦在门外：越界夹住、脏数字回默认、不认识的选项回默认；
    3. `build_args` 的拼法：基础参数在前、bool 关掉整条不写、choice 喂两个开关、
       args 那格按空格/引号切词且 **Windows 反斜杠不能被吃掉**（这是真会起不来的坑）；
    4. 真清单（llama-server.json）读得出 params，`command_with` 带上改过的值；
    5. 调过的值存在 `engines/<name>/params.json`，读坏了按「全默认」；
    6. `EngineProcess.command` 优先用激活指针那版 + manager 里存的参数；
    7. 总览：`parse_dir` 只按第一个连字符切、`fmt_size` 三档、`describe` 的
       已装/当前/版本表/占用合计。
"""
import json
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.infra.engine import manifest as mf          # noqa: E402
from core.infra.engine import models as md            # noqa: E402
from core.infra.engine import overview as ov          # noqa: E402
from core.infra.engine import params as pm            # noqa: E402
from core.infra.engine.manager import EngineManager   # noqa: E402
from core.infra.engine.registry import Registry      # noqa: E402
from core.infra.engine.runtime import EngineProcess   # noqa: E402

checks = []


def chk(name, ok, detail=""):
    checks.append(bool(ok))
    print(("  OK  " if ok else "  FAIL") + f" {name}" + (f" — {detail}" if detail else ""))


RAW = [
    {"key": "ctx", "label": "上下文", "type": "int", "arg": "-c",
     "default": 32768, "min": 512, "max": 262144, "step": 512, "suffix": "tokens"},
    {"key": "flash", "label": "Flash Attn", "type": "bool", "arg": "-fa", "default": True},
    {"key": "kv", "label": "KV 缓存", "type": "choice", "arg": "-ctk", "also": ["-ctv"],
     "default": "f16",
     "options": [{"value": "f16", "label": "f16"}, {"value": "q8_0", "label": "q8_0"}]},
    {"key": "cfg", "label": "强度", "type": "float", "arg": "--cfg-scale",
     "default": 7.0, "min": 1.0, "max": 30.0, "step": 0.5},
    {"key": "extra", "label": "额外参数", "type": "args"},
]

print("— 读 params 段 —")
ps = pm.parse(RAW, owner="demo")
chk("按顺序读出每一项", [p.key for p in ps] == ["ctx", "flash", "kv", "cfg", "extra"],
    [p.key for p in ps])
chk("int 的默认与上下限", ps[0].default == 32768 and ps[0].maximum == 262144)
chk("choice 的选项", [v for v, _ in ps[2].options] == ["f16", "q8_0"])
chk("also 读进来", ps[2].also == ("-ctv",))
chk("没有 params 段就是空", pm.parse(None) == ())

bad_cases = [
    ([{"label": "没 key"}], "缺 key"),
    ([{"key": "a", "type": "int"}, {"key": "a"}], "重了"),
    ([{"key": "a", "type": "weird"}], "type 只能是"),
    ([{"key": "a", "type": "choice"}], "options"),
    ([{"key": "a", "type": "choice", "default": "zz",
       "options": [{"value": "f16"}]}], "不在 options 里"),
    ([{"key": "a", "also": "x"}], "also 必须是列表"),
    ([{"key": "a", "type": "int", "default": "abc"}], "不是数字"),
]
for raw, want in bad_cases:
    try:
        pm.parse(raw, owner="demo")
        ok, got = False, "没报错"
    except pm.ParamError as e:
        ok, got = want in str(e), str(e)
    chk(f"坏段要拒：{want}", ok, got)

print("\n— 脏值进不了命令行 —")
chk("默认值表", pm.defaults(ps) == {"ctx": 32768, "flash": True, "kv": "f16",
                                    "cfg": 7.0, "extra": ""})
chk("越界夹到上限", pm.coerce(ps[0], 10 ** 9) == 262144)
chk("越界夹到下限", pm.coerce(ps[0], 1) == 512)
chk("脏数字回默认", pm.coerce(ps[0], "abc") == 32768)
chk("不认识的选项回默认", pm.coerce(ps[2], "zzz") == "f16")
chk("bool 认字符串", pm.coerce(ps[1], "false") is False and pm.coerce(ps[1], "开") is True)
chk("normalize 补齐缺项", pm.normalize(ps, {"ctx": 8192})["flash"] is True)

print("\n— 拼命令行 —")
base = ["--host", "127.0.0.1", "-m", "m.gguf"]
tail = pm.build_args(ps, {"ctx": 8192, "flash": False, "kv": "q8_0",
                          "cfg": 3.5, "extra": '--temp 0.7 --alias "a b"'}, base)
chk("基础参数在前", tail[:4] == base, tail[:4])
chk("改过的值压住默认", tail[tail.index("-c") + 1] == "8192")
chk("bool 关掉不写这一条", "-fa" not in tail, tail)
chk("choice 喂给两个开关",
    tail[tail.index("-ctk") + 1] == "q8_0" and tail[tail.index("-ctv") + 1] == "q8_0")
chk("float 原样写", tail[tail.index("--cfg-scale") + 1] == "3.5")
chk("引号里算一个词", "a b" in tail, tail)
chk("没给值的项用默认", "-c" in pm.build_args(ps, {}, base))

print("\n— args 那格的分词（反斜杠不能丢）—")
words = pm.split_args(r'-m "D:\AI-Models\qwen4\a b.gguf" --temp 0.7')
chk("两个引号里的当一个词", words[1] == r"D:\AI-Models\qwen4\a b.gguf", words)
chk("反斜杠原样留着", "D:\\AI-Models" in words[1])
chk("空串切出空表", pm.split_args("   ") == [])

print("\n— 真清单 —")
reg = Registry().load(root=ROOT, models=ROOT / "models")
chk("四份清单都读得进（2027-01-03 起多了内置的 strata）",
    reg.names() == ["comfyui", "llama-server", "sd-server", "strata"], reg.names())
lm = reg.get("llama-server").manifest
chk("llama 有 52 项可调（模型第一、官方 flag 那套全在）", len(lm.params) == 52, len(lm.params))
_groups = [p.group for p in lm.params]
chk("参数页按官方分八组，组是连着的（不来回跳）",
    [g for i, g in enumerate(_groups) if i == 0 or g != _groups[i - 1]]
    == ["模型与装载", "上下文与批处理", "KV 缓存与显存", "采样（服务端默认）",
        "视觉与多模态", "思考与模板", "缓存与服务", "高级"],
    [g for i, g in enumerate(_groups) if i == 0 or g != _groups[i - 1]])
chk("每一项都声明了分组", all(p.group for p in lm.params),
    [p.key for p in lm.params if not p.group])
chk("官方那几个「反向开关」走 no_ 前缀（bool 为真才拼 flag）",
    [(p.key, p.arg) for p in lm.params
     if p.key in ("no_reasoning_preserve", "no_kv_offload", "no_cache_prompt")]
    == [("no_kv_offload", "--no-kv-offload"), ("no_reasoning_preserve", "--no-reasoning-preserve"),
        ("no_cache_prompt", "--no-cache-prompt")])
chk("首项就是模型，走 --model/-m 那一格",
    lm.params[0].key == "model" and lm.params[0].type == "model"
    and lm.params[0].arg == "-m", lm.params[0].brief())
cmd = lm.command_with({"ctx": 8192})
chk("command_with 带上改过的值",
    "-c" in cmd and cmd[cmd.index("-c") + 1] == "8192", cmd[-8:])
# #52：清单不再预设模型名，默认值就是空 —— 空值不拼 -m（build_args 的老规矩：
# 空值整段跳过）。成对拼这件事用「填了值」的那一侧验，别用作者机那个文件名。
chk("清单不预设模型时，命令行里不出现 -m", "-m" not in cmd, cmd[:12])
_cmd2 = lm.command_with({"model": "demo.gguf"})
chk("填了模型就成对拼成 -m demo.gguf",
    "-m" in _cmd2 and _cmd2[_cmd2.index("-m") + 1] == "demo.gguf", _cmd2[:12])
try:
    mf.Manifest.loads({"name": "x", "params": [{"key": "a", "type": "weird"}]})
    ok = False
except mf.ManifestError as e:
    ok = "type 只能是" in str(e)
chk("清单里的坏 params 包成 ManifestError", ok)

print("\n— 调过的值存在引擎目录里 —")
tmp = Path(tempfile.mkdtemp(prefix="engpv-"))
mgr = EngineManager(root=tmp / "engines")
chk("没调过读空", mgr.load_params("llama") == {})
mgr.save_params("llama", {"ctx": 8192, "flash": False})
chk("存下能读回", mgr.load_params("llama") == {"ctx": 8192, "flash": False})
mgr.params_path("llama").write_text("{坏 json", encoding="utf-8")
chk("读坏了按全默认", mgr.load_params("llama") == {})

print("\n— 起进程时用的是这一版 + 存下的参数 —")
reg2 = Registry(tmp / "manifests")
(tmp / "manifests").mkdir(parents=True, exist_ok=True)
(tmp / "manifests" / "demo.json").write_text(json.dumps({
    "name": "demo", "label": "演示", "kind": "llm",
    "exe": str(tmp / "nope" / "demo.exe"), "binary": "demo.exe",
    "args": ["--port", "9999"],
    "params": [{"key": "ctx", "type": "int", "arg": "-c", "default": 2048}],
    "port": 9999,
}), encoding="utf-8")
reg2.load(root=tmp, models=tmp / "models")
demo = reg2.get("demo")
proc = EngineProcess(demo, manager=mgr)
chk("没装这一版就起不了", proc.command() is None, proc.command())
ver = mgr.engine_dir("demo") / "b1-cpu"
ver.mkdir(parents=True)
(ver / "demo.exe").write_bytes(b"x")
mgr.activate("demo", "b1", "cpu", "demo.exe")
c = proc.command()
chk("装上就能拼出命令行", bool(c) and c[0].endswith("demo.exe"), c)
chk("默认参数跟在后面", "-c" in c and c[c.index("-c") + 1] == "2048", c)
mgr.save_params("demo", {"ctx": 8192})
chk("改了参数，下次起就用新的",
    proc.command()[proc.command().index("-c") + 1] == "8192", proc.command())
proc.values = {"ctx": 4096}
chk("显式给的值优先于存下的",
    proc.command()[proc.command().index("-c") + 1] == "4096")

print("\n— 浏览：版本表与占用 —")
chk("parse_dir 只按第一个连字符切",
    ov.parse_dir("b13735-cuda-12.4") == ("b13735", "cuda-12.4"), ov.parse_dir("b13735-cuda-12.4"))
chk("不是那形状给空", ov.parse_dir("downloads") == ("", ""))
chk("fmt_size 三档", (ov.fmt_size(0), ov.fmt_size(812 * 1024 ** 2),
                       ov.fmt_size(3.7 * 1024 ** 3)) == ("0 B", "812 MB", "3.7 GB"),
    (ov.fmt_size(0), ov.fmt_size(812 * 1024 ** 2), ov.fmt_size(3.7 * 1024 ** 3)))

d = ov.describe(demo, mgr)
chk("已装", d["installed"] is True)
chk("当前是这个 tag-variant", (d["current"] or {}).get("tag") == "b1")
chk("当前版 exe 在对上", (d["current"] or {}).get("server_ok") is True)
chk("版本表里当前那行标 True", [r["current"] for r in d["versions"]] == [True])
chk("占用合计 = 那一版的大小", d["used"] > 0 and d["used_text"] != "0 B", d["used_text"])

# 再装一版（目录 mtime 设成更新的），表要新→旧
time.sleep(0.02)
ver2 = mgr.engine_dir("demo") / "b2-cpu"
ver2.mkdir(parents=True, exist_ok=True)
(ver2 / "demo.exe").write_bytes(b"yy")
now = time.time()
os.utime(ver2, (now + 5, now + 5))
d2 = ov.describe(demo, mgr)
chk("两版都在表里", len(d2["versions"]) == 2, d2["versions"])
chk("新装的排前面", d2["versions"][0]["tag"] == "b2", [r["dir"] for r in d2["versions"]])
chk("当前还是 b1", [r["tag"] for r in d2["versions"] if r["current"]] == ["b1"])
chk("totals 数得对", ov.totals([d2]) == {"engines": 1, "installed": 1,
                                          "used": d2["used"], "versions": 2},
    ov.totals([d2]))

print()
# 仓库里那份真清单：参数拼出来的命令行得能喂进新版 llama.cpp（2c-7 真装时踩的）
_real = ROOT / "core" / "infra" / "engine" / "manifests" / "llama-server.json"
_MROOTS = [Path(r"D:\AI-Models")]
_mf = mf.load(_real, root=ROOT, models=r"D:\AI-Models")
chk("真清单：模型已经搬进 params（args 里不再硬写 -m）",
    "-m" not in _mf.args and any(p.type == "model" and p.arg == "-m" for p in _mf.params),
    _mf.args)
# #52：清单不再自带模型名，所以这里默认值那一侧应当**一个 .gguf 也没有**；
# 模型由 runtime 在起进程那一刻从扫描结果补（`test_engine_models.py` 验那一侧）。
_vals = dict(pm.defaults(_mf.params))
_args = pm.build_args(_mf.params, _vals, _mf.args)
chk("真清单：-fa 后面跟的是值（b13808 起必须 on/off/auto）",
    (_i := _args.index("-fa") if "-fa" in _args else -1) >= 0
    and _args[_i + 1] in ("on", "off", "auto"), _args)
chk("真清单：不自带任何 .gguf（模型只认扫到的）",
    not any(a.endswith(".gguf") for a in _args),
    [a for a in _args if a.endswith(".gguf")])
chk("真清单：也不带作者机的绝对路径",
    not any("AI-Models" in a or a.startswith("D:") or a.startswith("C:") for a in _args),
    [a for a in _args if a.startswith(("C:", "D:"))])

print()
if not all(checks):
    print(f"有失败（{checks.count(False)} 个）")
    raise SystemExit(1)
print(f"全绿：{len(checks)} 项")
