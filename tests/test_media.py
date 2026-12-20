"""转接器（mcp/media_server.py）的逻辑测试：SPEC→schema、SPEC→argv、产物行识别。

不连真工具箱——这三个函数是纯逻辑，喂假 SPEC 就能验。
真机能不能列出 10 个工具，由 scripts/try_media_plug.py 那一支负责。
"""
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "mcp"))
sys.path.insert(0, str(ROOT))

import media_server as M  # noqa: E402

ok = fail = 0
fails = []


def chk(name, cond, extra=""):
    global ok, fail
    if cond:
        ok += 1
        print("  ok  " + name)
    else:
        fail += 1
        fails.append(name)
        print("  FAIL " + name + (f"  {extra}" if extra else ""))


TMP = tempfile.mkdtemp(prefix="mediatest-")
SCRIPT = os.path.join(TMP, "干活.py")
Path(SCRIPT).write_text("# 假脚本\n", encoding="utf-8")
FEATURE = os.path.join(TMP, "feature.py")          # SPEC 文件位置（相对脚本以它为基准）

print("— SPEC → inputSchema —")
spec = {
    "_file": FEATURE,
    "script": "干活.py",
    "params": [
        {"name": "src", "type": "file", "label": "输入", "required": True},
        {"name": "n", "type": "int", "label": "张数", "min": 1, "max": 20},
        {"name": "fast", "type": "bool", "label": "快一点", "required": True},
        {"name": "kind", "type": "choice", "label": "类型",
         "choices": [["自动", "auto"], ["黑边", "black"]]},
        {"name": "tone", "type": "choice", "label": "音色",
         "choices": [["一号", r"E:\a\voice_01.wav"], ["二号", r"E:\a\voice_02.wav"]]},
    ],
}
s = M._schema(spec)
props, need = s["properties"], s["required"]
chk("int 翻成 integer", props["n"]["type"] == "integer", props["n"])
chk("最小值带过去", props["n"].get("minimum") == 1, props["n"])
chk("bool 翻成 boolean", props["fast"]["type"] == "boolean")
chk("bool 再标必填也不进 required", "fast" not in need, need)
chk("必填只剩真必填", need == ["src"], need)
chk("路径参数自带「绝对路径」提示", "绝对路径" in props["src"]["description"],
    props["src"]["description"])
chk("短取值给 enum", props["kind"].get("enum") == ["auto", "black"], props["kind"])
chk("长路径取值不给 enum（留给模型自由填）", "enum" not in props["tone"],
    props["tone"])
chk("长路径取值在说明里点出可选项", "一号" in props["tone"]["description"],
    props["tone"]["description"])

s2 = M._schema({"_file": FEATURE, "inputs": "files",
                "params": [{"name": "more", "type": "bool"}]})
chk("inputs=files 长出 paths 数组",
    s2["properties"]["paths"]["type"] == "array", s2["properties"].get("paths"))
chk("paths 是必填", "paths" in s2["required"], s2["required"])

print("— SPEC → argv —")
args = M._argv(spec, {"src": '"D:\\pic\\a.png"', "n": 3, "fast": False,
                      "kind": "auto", "tone": ""})
chk("相对脚本以 SPEC 所在目录为基准", args[0] == SCRIPT, args[:1])
chk("文件名参数的引号被剥掉", "D:\\pic\\a.png" in args, args)
chk("数字转成字符串", args[args.index("--n") + 1] == "3", args)
chk("bool 假就不传这个开关", "--fast" not in args, args)
chk("留空的非必填跳过", "--tone" not in args, args)
chk("choice 照值传", args[args.index("--kind") + 1] == "auto", args)

args2 = M._argv(spec, {"src": "x.png", "fast": True})
chk("bool 真就传开关", "--fast" in args2, args2)

neg = {"_file": FEATURE, "script": "干活.py",
       "params": [{"name": "keep", "type": "bool", "negate": True}]}
chk("negate：假才传", "--keep" in M._argv(neg, {"keep": False}))
chk("negate：真不传", "--keep" not in M._argv(neg, {"keep": True}))

argov = {"_file": FEATURE, "script": "干活.py",
         "params": [{"name": "o", "type": "text", "arg": "-o"}]}
chk("arg 字段覆盖默认 flag", "-o" in M._argv(argov, {"o": "v"}), M._argv(argov, {"o": "v"}))

files = {"_file": FEATURE, "script": "干活.py", "inputs": "files", "params": []}
a3 = M._argv(files, {"paths": ["a.png", "b.png"]})
chk("inputs=files 追加所有路径", a3[1:] == ["a.png", "b.png"], a3)

try:
    M._argv(spec, {})
    chk("必填没给要抛错", False, "没抛")
except ValueError as e:
    chk("必填没给要抛错", "必填" in str(e), str(e))

try:
    M._argv(files, {"paths": []})
    chk("files 模式空路径要抛错", False, "没抛")
except ValueError as e:
    chk("files 模式空路径要抛错", "paths" in str(e), str(e))

print("— 产物行识别 —")
made = Path(TMP) / "成品.png"
made.write_bytes(b"x")
made2 = Path(TMP) / "音频.wav"
made2.write_bytes(b"x")
lines = [
    "» 保存结果",
    f"产物：{made}",
    f"成片：{made}（0.4 MB）",                       # 带体积注
    f"输出：{made2}",
    "输出：检测到 3 个边框",                          # 不是路径，不能认
    "产物：D:\\不\\存在\\的.png",                     # 不存在，不能认
    " 产物:  " + str(made2),                        # 半角冒号 + 前导空白
]
got = M._products(lines)
chk("认「产物：」", str(made) in got, got)
chk("认「成片：」并剥掉体积注", got.count(str(made)) == 1, got)
chk("认「输出：」", str(made2) in got, got)
chk("不认非路径的「输出：」", not any("检测到" in g for g in got), got)
chk("不认不存在的文件", not any("不存在" in g for g in got), got)
chk("去重（同一产物写两次只留一条）", len(got) == 2, got)

print("— 工具名与描述 —")
t = M._tool_of("配音", {"desc": "念台词", "params": []})
chk("配音有英文名", t["name"] == "tts_speak", t["name"])
chk("名字是 ASCII（模型要当函数名用）", t["name"].isascii(), t["name"])
chk("描述里点明耗时", "几十秒" in t["description"], t["description"][:80])
chk("描述里带目录前缀，一眼知道出处",
    t["description"].startswith("[多媒体工具箱·配音]"), t["description"][:40])
t2 = M._tool_of("没登记的页", {"desc": "x", "params": []})
chk("没登英文名的页有兜底名", t2["name"].startswith("plug_"), t2["name"])

print()
print(f"转接器测试 {ok}/{ok + fail}" + ("" if not fail else f"，失败：{fails}"))
sys.exit(0 if not fail else 1)
