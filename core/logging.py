"""运行日志：按天落文件到 data/logs/，记录工具调用与异常，排障用。"""
import time

from . import config


def log(message: str) -> None:
    path = config.data_dir("logs") / f"agent-{time.strftime('%Y%m%d')}.log"
    with path.open("a", encoding="utf-8") as f:
        f.write(f"[{time.strftime('%H:%M:%S')}] {message}\n")
