"""本地服务档位：拼命令、认进程、判就绪、对齐配置。

跑法：& .\\venv\\Scripts\\python.exe tests\\test_llamasrv.py

这里**不起真进程**（起 35B 要五分钟，不能塞进回归）。真机切换另有验收脚本。
这一套守的是容易错又不容易被发现的那几处：参数拼漏、按名字反查档位、
apply 之后四处（model/models/model_ctx/model_caps）漏改一处、中文档位名进日志路径。
"""
import copy
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import config, llamasrv                              # noqa: E402

ok = 0
bad = []


def chk(name, cond, extra=""):
    global ok
    if cond:
        ok += 1
        print(f"  ok  {name}")
    else:
        bad.append(name)
        print(f" FAIL {name}  {extra}")


def fresh():
    cfg = copy.deepcopy(config.DEFAULTS)
    cfg["providers"]["local"]["profiles"] = copy.deepcopy(
        config.PRESETS["local"]["profiles"])
    cfg["context"] = {"max_tokens": 32768, "reserve": 4096, "min_keep": 2}
    return cfg


print("=== 1. 档位清单 ===")
cfg = fresh()
pf = llamasrv.profiles(cfg)
chk("两档都在", set(pf) == {"Qwen4-35B-IQ2XS", "Qwen4-35B"}, str(list(pf)))
chk("IQ2_XS 有 model 路径", "IQ2_XS" in str(pf["Qwen4-35B-IQ2XS"]["model"]))
chk("35B 带 mmproj", "mmproj" in pf["Qwen4-35B"])

print("\n=== 2. 按 model 路径反查档位（兼容老配置） ===")
p8 = pf["Qwen4-35B-IQ2XS"]["model"]
cfg["providers"]["local"]["model"] = p8
name, p = llamasrv.profile(cfg)
chk("反查命中 IQ2_XS", name == "Qwen4-35B-IQ2XS", name)
chk("拿到的就是那份配置", p.get("model") == p8)
cfg["providers"]["local"]["model"] = r"D:\不存在\别的.gguf"
name2, _ = llamasrv.profile(cfg)
chk("认不出来就回空名，不硬猜", name2 == "", name2)

print("\n=== 3. 拼命令：IQ2_XS（主力档）===")
cfg = fresh()
a = llamasrv.build_args(cfg, "Qwen4-35B-IQ2XS")
j = " ".join(a)
chk("-m 是模型全路径", a[a.index("-m") + 1] == p8)
chk("-c 32768", "-c 32768" in j, j)
chk("--reasoning-budget -1（不限，让它想）", "--reasoning-budget -1" in j, j)
chk("MoE 放 CPU：--n-cpu-moe 24", "--n-cpu-moe 24" in j, j)
chk("--port 8686", "--port 8686" in j, j)
chk("--jinja 开着", "--jinja" in j)
chk("没有 mmproj（IQ2_XS 不带视觉）", "--mmproj" not in j)
chk("只有一个 -m", a.count("-m") == 1, str(a.count("-m")))

print("\n=== 4. 拼命令：35B ===")
b = llamasrv.build_args(cfg, "Qwen4-35B")
jb = " ".join(b)
chk("-c 131072", "-c 131072" in jb, jb)
chk("--mmproj 带上", "--mmproj" in jb and "mmproj-F16.gguf" in jb)
chk("MoE 放 CPU：--n-cpu-moe 40", "--n-cpu-moe 40" in jb, jb)
chk("--moe-cache-mib 5120", "--moe-cache-mib 5120" in jb, jb)
chk("--fit off", "--fit off" in jb, jb)
chk("--reasoning auto", "--reasoning auto" in jb, jb)
chk("--reasoning-budget -1（不限，让它想）", "--reasoning-budget -1" in jb, jb)
chk("35B 不带 q4_0 KV（老命令没加，别乱动）", "-ctk" not in jb, jb)

print("\n=== 5. 日志路径：中文档位名也得能落盘 ===")
o, e = llamasrv.log_paths("Qwen4-35B-IQ2XS")
chk("主日志在 logs 下", o.parent.name == "logs" and o.suffix == ".log", str(o))
chk("err 日志分开", e.name.endswith(".err.log"), str(e))
o2, _ = llamasrv.log_paths("带 空格/斜杠的名字")
chk("斜杠被清理掉", "/" not in o2.name and "\\" not in o2.name, o2.name)

print("\n=== 6. 进程与端口 ===")
ps = llamasrv.pids()
chk("pids 返回列表", isinstance(ps, list), str(ps))
# 自己开一个临时监听：别指望 8686 恰好开着——服务可能在切换中，测试不能靠环境
import socket                                                   # noqa: E402
_s = socket.socket()
_s.bind(("127.0.0.1", 0))
_live = _s.getsockname()[1]
_s.listen(1)
chk("端口探活：真在听的能探到", llamasrv.port_open(_live) is True, str(_live))
_s.close()
chk("端口探活：没人听的探不到", llamasrv.port_open(9) is False)

print("\n=== 7. status 在服务没起的时候不许报 up ===")
cfg = fresh()
cfg["providers"]["local"]["model"] = p8                          # 让它反查得到档位
cfg["providers"]["local"]["profiles"]["Qwen4-35B-IQ2XS"]["port"] = 9    # 离谱端口：没人听
st = llamasrv.status(cfg)
chk("up=False", st["up"] is False, str(st))
chk("端口取自档位，不是 base_url 里的 8686", st["port"] == 9, str(st["port"]))
chk("不抛异常、字段齐", set(st) >= {"up", "port", "pid", "procs", "error"})

print("\n=== 8. apply：四处必须一起改 ===")
cfg = fresh()
cfg["providers"]["local"]["model"] = "旧的"
cfg["providers"]["local"]["models"] = ["旧的"]
cfg["providers"]["local"]["model_ctx"] = {"旧的": {"max_tokens": 1, "reserve": 1}}
cfg["providers"]["local"]["model_caps"] = {"旧的": {"tools": False, "json": False, "vision": True}}
cfg["providers"]["local"]["no_think"] = False
r = llamasrv.apply(cfg, "Qwen4-35B-IQ2XS")
loc = cfg["providers"]["local"]
chk("apply 成功", r["ok"] is True, str(r))
chk("① model 改了", loc["model"] == p8)
chk("② models 新的排第一", loc["models"][0] == p8 and "旧的" in loc["models"], str(loc["models"]))
chk("③ model_ctx 有 32768", loc["model_ctx"][p8]["max_tokens"] == 32768)
chk("④ model_caps.tools 真", loc["model_caps"][p8]["tools"] is True)
chk("④ model_caps.vision 假（IQ2_XS 无 mmproj）", loc["model_caps"][p8]["vision"] is False)
chk("no_think 跟着档位关（IQ2_XS 要它想）", loc["no_think"] is False)
chk("全局 context 跟着套到 32768", cfg["context"]["max_tokens"] == 32768,
    str(cfg["context"]))

print("\n=== 9. apply 到 35B：能力要换成能看图 ===")
r = llamasrv.apply(cfg, "Qwen4-35B")
loc = cfg["providers"]["local"]
m35 = config.PRESETS["local"]["profiles"]["Qwen4-35B"]["model"]
chk("apply 35B 成功", r["ok"] is True, str(r))
chk("vision 换成真", loc["model_caps"][m35]["vision"] is True)
chk("no_think 换成假（35B 要它想）", loc["no_think"] is False)
chk("context 换到 131072", cfg["context"]["max_tokens"] == 131072, str(cfg["context"]))

print("\n=== 10. 不存在的档位要给拒绝，不是静默通过 ===")
chk("apply 空档位 -> ok=False", llamasrv.apply(fresh(), "")["ok"] is False)
chk("start 空档位 -> 说清有哪些档",
    "没有这个档位" in llamasrv.start(fresh(), "")["detail"])

print("\n=== 11. 模型文件不在要先报，别等起进程才炸 ===")
cfg = fresh()
cfg["providers"]["local"]["profiles"]["Qwen4-35B-IQ2XS"]["model"] = r"D:\不存在\x.gguf"
r = llamasrv.start(cfg, "Qwen4-35B-IQ2XS")
chk("提前拒绝", r["ok"] is False and "不在了" in r["detail"], r.get("detail", ""))

print()
if bad:
    print(f"{ok} 通过 / {len(bad)} 失败")
    for x in bad:
        print("  -", x)
    sys.exit(1)
print(f"本地服务档位测试 {ok}/{ok}")
