"""本机引擎启停的后台线程。

切一次 8B 是十几秒、35B 要一两分钟，直接在主线程里跑会把界面冻住——
连「加载中」几个字都刷不出来，用户只会以为程序死了。

规则和 AgentWorker 一样：子线程只发信号，绝不动控件。

走 `core.engine` 而不是直接摸 llama：界面这一层不知道谁的进程在跑，
换个推理框架只改 engine 里的分支，这个文件不用动。
"""
from PySide6.QtCore import QThread, Signal

from core import config, engine


class SrvWorker(QThread):
    note = Signal(str)          # 进度（"Qwen4-35B 加载中… 30s"）
    done = Signal(dict)         # 结果（ok / detail / log / secs…）

    def __init__(self, cfg: dict, name: str = "", action: str = "switch", parent=None):
        super().__init__(parent)
        self.cfg = cfg
        self.name = name
        self.action = action

    def run(self) -> None:
        try:
            if self.action == "stop":
                r = engine.stop(self.cfg)
                if r.get("ok"):
                    config.save(self.cfg)
            else:
                r = engine.switch(self.cfg, self.name, on_progress=self.note.emit)
                if r.get("ok"):
                    config.save(self.cfg)     # 成功才落盘：失败别把配置文件写坏
        except Exception as e:                # noqa: BLE001
            r = {"ok": False, "detail": f"线程内部异常：{type(e).__name__}: {e}"}
        self.done.emit(r)
