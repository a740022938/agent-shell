"""环境最小化 + 执行账本测试。

- clean_env：白名单保留解释器/联网必需项，密钥类不下放；extra 可补充覆盖。
- log_exec：结构化一行落当天日志，随 AGENT_LOG_DIR 改道，完整输出不进日志。

跑法：venv\\Scripts\\python.exe tests\\test_execenv.py
"""
import os
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ROOT = Path(__file__).resolve().parents[1]

from core import execenv, logging as logmod  # noqa: E402
from core import proxy  # noqa: E402

OK = 0
BAD = 0


def chk(name, cond, detail=""):
    global OK, BAD
    if cond:
        OK += 1
        print(f"  ok  {name}")
    else:
        BAD += 1
        print(f"  FAIL {name}  {detail}")


print("— 白名单保留必需项 —")
env = execenv.clean_env()
for k in ("PATH", "SYSTEMROOT", "TEMP", "LOCALAPPDATA", "APPDATA",
          "USERPROFILE", "PSMODULEPATH"):
    chk(f"{k} 保留", k in env)

print("— 密钥类不下放 —")
secret_vars = {
    "DEEPSEEK_API_KEY": "sk-xxxx",
    "OPENAI_TOKEN": "tok-xxxx",
    "DB_SECRET": "sec-xxxx",
    "MY_PASSWORD": "pw-xxxx",
    "ANTHROPIC_APIKEY": "ak-xxxx",
    "AUTH_HEADER": "basic x",
}
restore = {k: os.environ.get(k) for k in secret_vars}
for k, v in secret_vars.items():
    os.environ[k] = v
try:
    env = execenv.clean_env()
    for k in secret_vars:
        chk(f"{k} 已剥掉", k not in env)
finally:
    for k, v in restore.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v

print("— 非白名单的普通变量也不传 —")
restore2 = os.environ.get("AGENT_SHELL_TEST_MARKER")
os.environ["AGENT_SHELL_TEST_MARKER"] = "hello"
try:
    env = execenv.clean_env()
    chk("白名单外变量剥离", "AGENT_SHELL_TEST_MARKER" not in env)
finally:
    if restore2 is None:
        os.environ.pop("AGENT_SHELL_TEST_MARKER", None)
    else:
        os.environ["AGENT_SHELL_TEST_MARKER"] = restore2

print("— extra 补充 / 覆盖 —")
env = execenv.clean_env(extra={"PYTHONPATH": "X:\\core", "FOO": None})
chk("extra 带上 PYTHONPATH", env.get("PYTHONPATH") == "X:\\core")
chk("extra 里 None 被忽略", "FOO" not in env)

print("— child_env：最小化 + venv Scripts 前置 —")
import sys as _sys  # noqa: E402
env = execenv.child_env(root=ROOT)
chk("child_env 密钥类同样不下放", "DEEPSEEK_API_KEY" not in env)
scripts = Path(ROOT) / "venv" / "Scripts"
if scripts.is_dir():
    chk("venv Scripts 前置进 PATH", env.get("PATH", "").startswith(str(scripts)),
        env.get("PATH", "")[:60])
    chk("VIRTUAL_ENV 对齐项目 venv", Path(env.get("VIRTUAL_ENV", "")) == Path(ROOT) / "venv",
        env.get("VIRTUAL_ENV"))
else:
    chk("venv 不存在不强加 PATH", True)
# 指不到的 root 不炸、也不瞎拼
env2 = execenv.child_env(root=ROOT / "__nope__")
chk("venv 缺失时 child_env 不炸", isinstance(env2, dict))
chk("venv 缺失不强加 VIRTUAL_ENV", "VIRTUAL_ENV" not in env2, env2)

print("— child_env extra 覆盖白名单值 —")
env3 = execenv.child_env(root=ROOT, extra={"PYTHONPATH": "Y:\\core"})
chk("extra 补非敏感键", env3.get("PYTHONPATH") == "Y:\\core")
# PATH 以 venv Scripts 前置为准（child_env 内部拼），extra 不带 PATH 覆盖
chk("PATH 仍前置 venv Scripts", env3.get("PATH", "").startswith(str(ROOT / "venv" / "Scripts")),
    env3.get("PATH", "")[:40])

print("— child_env 与 clean_env 密钥剥离一致 —")
secret_vars = {"DEEPSEEK_API_KEY": "sk-x", "MY_TOKEN": "tok-x"}
restore_s = {k: os.environ.get(k) for k in secret_vars}
for k, v in secret_vars.items():
    os.environ[k] = v
try:
    env_c = execenv.child_env(root=ROOT)
    for k in secret_vars:
        chk(f"child_env 剥掉 {k}", k not in env_c)
finally:
    for k, v in restore_s.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v

print("— 代理变量：死地址剥掉，活代理透传 —")
# 打桩探测结果，避免测试机上本机 Clash 端口干扰口径
real_detect = proxy.detect
restore3 = {k: os.environ.get(k) for k in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY")}
try:
    # 探测不到活代理 → 环境里的死地址剥掉，子进程走直连
    proxy.detect = lambda force=False: {}
    os.environ["HTTP_PROXY"] = "http://127.0.0.1:59999"
    env = execenv.clean_env()
    chk("死代理剥掉", "HTTP_PROXY" not in env)

    # 探测到活代理 → 按探测结果透传
    proxy.detect = lambda force=False: {"http": "http://127.0.0.1:8765",
                                       "https": "http://127.0.0.1:8765"}
    env = execenv.clean_env()
    chk("活代理透传", env.get("HTTP_PROXY") == "http://127.0.0.1:8765"
        and env.get("HTTPS_PROXY") == "http://127.0.0.1:8765")
finally:
    proxy.detect = real_detect
    for k, v in restore3.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v

print("— log_exec 结构化落日志 —")
tmp = Path(tempfile.mkdtemp(prefix="execlog-"))
os.environ["AGENT_LOG_DIR"] = str(tmp)
try:
    logmod.log_exec("run_python", False, "timeout", 1.25, 2048, False,
                    {"code": "print(1)", "timeout": 5})
    logmod.log_exec("read_file", True, "ok", 0.03, 512, True, {"path": "a.md"})
    today = tmp / f"agent-{time.strftime('%Y%m%d')}.log"
    chk("日志文件落临时目录", today.exists())
    body = today.read_text(encoding="utf-8")
    chk("含 [exec] 账本行", "[exec] run_python FAIL kind=timeout" in body)
    chk("记了耗时/输出字节/缓存", "1.25s out=2048B" in body and "cached" in body)
    chk("缓存命中行带 cached", "read_file OK" in body and "cached" in body)
    chk("参数摘要在账本行", "a.md" in body)
finally:
    os.environ.pop("AGENT_LOG_DIR", None)

print()
print(f"执行环境/账本测试 {OK}/{OK + BAD}" + ("" if not BAD else f"，失败 {BAD}"))
sys.exit(0 if not BAD else 1)
