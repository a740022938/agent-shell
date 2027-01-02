"""引擎 manifest 与注册表测试（S7m / E1、E2）。

验五件事：
    1. 一份合法 manifest 读出来是什么、占位符（`${ROOT}`/`${MODELS}`）真被换掉；
    2. 写错了要**指名道姓**地拒：缺 name、kind/stop 不认识、port 越界、args 不是列表；
    3. 坏一份不拖垮一桌：坏 json 记进 errors，其余照常加载；
    4. 重名当场拒（两份同名会让「起哪台」变猜谜）；
    5. `order()` 按 deps 排先起谁，成环时指出环在哪 —— 这条是 supervisor 逆序关停的前提。
    6. 老 API 没丢：`core.infra.engine.health / is_local_url / managed` 仍从这里出
       （engine.py 变包之后，调用方一行没改）。
"""
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.infra import engine  # noqa: E402
from core.infra.engine import manifest as mf  # noqa: E402
from core.infra.engine.registry import Registry  # noqa: E402

checks = []


def chk(name, ok, detail=""):
    checks.append(bool(ok))
    print(("  OK  " if ok else "  FAIL") + f" {name}" + (f" — {detail}" if detail else ""))


tmp = Path(tempfile.mkdtemp(prefix="engine-"))

# ---------- 1. 合法 manifest ----------
raw = {
    "name": "demo-llm", "label": "演示", "kind": "llm",
    "exe": "${ROOT}/engines/x.exe",
    "args": ["-m", "${MODELS}/m.gguf", "--port", "9001"],
    "port": 9001, "health": "/health", "cwd": "${ROOT}", "deps": [], "stop": "kill",
    "env": {"TMP": "${ROOT}/tmp"},
}
m = mf.Manifest.loads(raw, path="demo.json", root=tmp, models=tmp / "models")
chk("读出名字与标签", m.name == "demo-llm" and m.label == "演示")
chk("${ROOT} 被换掉", str(tmp) in m.exe, m.exe)
chk("${MODELS} 被换掉", str(tmp / "models") in m.args[1], m.args[1])
chk("端口是整数", m.port == 9001)
chk("命令行拼得对", m.command()[:2] == [m.exe, "-m"], str(m.command()[:2]))
chk("健康地址按端口拼", m.url() == "http://127.0.0.1:9001")
chk("brief 不说谎（managed 看有没有 exe）", m.brief()["managed"] is True)

m2 = mf.Manifest.loads({"name": "manual", "exe": ""}, root=tmp)
chk("没 exe = 归别人起", m2.command() == [] and m2.brief()["managed"] is False)
chk("没写端口就不瞎猜", m2.url() == "")

# ---------- 2. 写错要指名 ----------
for bad, why in (
    ({}, "既没 name 也没文件名可推"),
    ({"name": "a", "kind": "talk"}, "kind 不认识"),
    ({"name": "a", "stop": "reboot"}, "stop 不认识"),
    ({"name": "a", "port": 99999}, "端口越界"),
    ({"name": "a", "port": "abc"}, "端口不是整数"),
    ({"name": "a", "args": "--x"}, "args 不是列表"),
    ({"name": "a", "deps": "b"}, "deps 不是列表"),
):
    try:
        mf.Manifest.loads(bad, path="" if not bad.get("name") and not bad else "bad.json", root=tmp)
        ok = False
        msg = "没报错"
    except mf.ManifestError as e:
        ok = True
        msg = str(e)
    chk(f"拒收：{why}", ok, msg[:40])

# ---------- 3/4. 注册表 ----------
folder = tmp / "manifests"
folder.mkdir()
(folder / "ok1.json").write_text(json.dumps(
    {"name": "one", "port": 1, "deps": []}), encoding="utf-8")
(folder / "ok2.json").write_text(json.dumps(
    {"name": "two", "port": 2, "deps": ["one"]}), encoding="utf-8")
(folder / "dup.json").write_text(json.dumps({"name": "one", "port": 3}), encoding="utf-8")
(folder / "broken.json").write_text("{ 这不是 json", encoding="utf-8")
(folder / "badkind.json").write_text(json.dumps(
    {"name": "three", "kind": "talk"}), encoding="utf-8")

reg = Registry(folder).load(root=tmp, models=tmp / "models")
chk("好的一份不丢", reg.names() == ["one", "two"], str(reg.names()))
chk("坏 json 记进账", any("不是合法 JSON" in e for e in reg.errors()), str(reg.errors()[:1]))
chk("坏字段记进账", any("kind 只能" in e for e in reg.errors()), str(reg.errors()))
chk("重名当场拒", any("重了" in e for e in reg.errors()), str(reg.errors()))
chk("errors 说清是哪份文件",
      all(any(f in e for f in ("broken.json", "badkind.json", "dup.json", "ok1.json"))
          for e in reg.errors()), str(reg.errors()))
chk("按名字取", reg.get("two") is not None and reg.get("two").manifest.port == 2)
chk("取不到给 None", reg.get("没有") is None)
chk("brief 带运行态字段", all("state" in b for b in reg.brief()))

# ---------- 5. 依赖顺序 ----------
chk("deps 排先起谁", reg.order(["two", "one"]) == ["one", "two"], str(reg.order(["two", "one"])))
try:
    reg.order(["three"])
    ok = False
except KeyError as e:
    ok = "没有这台引擎" in str(e)
chk("名单里有不认识的直接说", ok)
(folder / "cyc1.json").write_text(json.dumps({"name": "c1", "deps": ["c2"]}), encoding="utf-8")
(folder / "cyc2.json").write_text(json.dumps({"name": "c2", "deps": ["c1"]}), encoding="utf-8")
reg.reload()
try:
    reg.order(["c1", "c2"])
    ok = False
    detail = ""
except ValueError as e:
    ok = "成环" in str(e)
    detail = str(e)
chk("成环指出环在哪", ok, detail)

# ---------- 6. 现役两台侧车与老 API ----------
builtin = Registry().load()
# #73（2027-01-03）Strata 也进内置清单了，所以现在四份。
chk("仓库里四份声明都读得进",
    builtin.names() == ["comfyui", "llama-server", "sd-server", "strata"], str(builtin.names()))
chk("仓库声明没有错账", builtin.errors() == [], str(builtin.errors()))
sd = builtin.get("sd-server")
# 2c-10 真装真跑之后改的事实：sd.cpp 出图自己就够了（400a530 实测起→请求→出图全程
# 不需要 llama-server 在旁边），所以 deps 从 [] 走，不再挂「等大模型先起」这条假依赖。
chk("sd-server 不声明假依赖（出图自己就够）", sd.manifest.deps == (), str(sd.manifest.deps))
chk("仓库声明的顺序能排出来（没有依赖也要按名字排稳）",
    builtin.order() == ["comfyui", "llama-server", "sd-server", "strata"], str(builtin.order()))
chk("老 API 还在（health/is_local_url/managed）",
    callable(engine.health) and callable(engine.is_local_url) and callable(engine.managed))
chk("本机地址判定没变", engine.is_local_url("http://127.0.0.1:8686/v1") is True
    and engine.is_local_url("https://api.example.com/v1") is False)

# ---------- 7. comfyui 的参数真能被它自己的 argparse 吃下（S7m-2c-13） ----------
# 这一条是被真坑逼出来的：清单里先写了 --width/--height（ComfyUI 根本不支持），
# 真起会 unrecognized arguments 秒退；preview 又写成 CamelCase（它只认小写）。
# 只读 manifest 看不出这类错，只有拿它自己的 parser 过一遍才知道。
cm = builtin.get("comfyui")
src = ROOT / "engines" / "comfyui" / "src" / "ComfyUI"
if cm and (src / "comfy" / "cli_args.py").is_file():
    import subprocess
    from core.infra.engine import params as pm
    tail = pm.build_args(cm.manifest.params, {}, list(cm.manifest.args))
    probe = ("import sys; sys.argv=%r; import comfy.options as o; "
             "o.enable_args_parsing(); import comfy.cli_args as c; "
             "print(c.args.port)" % (["main.py"] + tail))
    r = subprocess.run([sys.executable, "-c", probe], cwd=str(src),
                       capture_output=True, text=True)
    chk("comfyui 参数被它自己的 argparse 接受", r.returncode == 0,
        (r.stderr or "").strip().splitlines()[-1] if r.returncode else "退出码 0")
    chk("它认的端口就是清单写的 8189", (r.stdout or "").strip() == "8189",
        (r.stdout or "").strip())
else:
    chk("comfyui 源码不在本机，跳过参数真验（不算失败）", True)

ok = all(checks)
print(f"\n引擎 manifest 测试 {sum(checks)}/{len(checks)}:", "通过" if ok else "失败")
sys.exit(0 if ok else 1)
