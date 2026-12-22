"""运行日志：按天落文件到 data/logs/，记录工具调用与异常，排障用。"""
import json
import os
import time
from pathlib import Path

from . import config


def log_dir() -> Path:
    """日志往哪个目录写。

    环境变量 `AGENT_LOG_DIR` 优先——回归脚本会把它指到临时目录。
    不这么做的话，测试里那些「故意造出来的假错误」（模型 500、命令失败、
    收尾落盘失败）会跟真运行混进同一份 `agent-YYYYMMDD.log`：
    真出问题时翻日志，半屏是 mock 的账，排障先得扒一遍垃圾。
    """
    env = (os.environ.get("AGENT_LOG_DIR") or "").strip()
    if env:
        p = Path(env)
        p.mkdir(parents=True, exist_ok=True)
        return p
    return config.data_dir("logs")


def log(message: str) -> None:
    path = log_dir() / f"agent-{time.strftime('%Y%m%d')}.log"
    with path.open("a", encoding="utf-8") as f:
        f.write(f"[{time.strftime('%H:%M:%S')}] {message}\n")


def log_exec(name: str, ok: bool, kind: str, elapsed: float,
             out_len: int, cached: bool, args: dict | None = None) -> None:
    """工具执行账本：一行结构化记录，落当天日志（测试期随 AGENT_LOG_DIR 改道）。

    记的是排障用的硬指标：工具名、成败、失败类别、耗时、输出字节数、是否缓存命中、
    参数摘要。完整输出不进日志，免得把敏感内容和大段正文写进文件。
    """
    args_s = json.dumps(args or {}, ensure_ascii=False, sort_keys=True)[:300]
    mark = "OK" if ok else "FAIL"
    cache = " cached" if cached else ""
    line = (f"[exec] {name} {mark} kind={kind} {elapsed:.2f}s "
            f"out={out_len}B{cache} args={args_s}")
    log(line)
