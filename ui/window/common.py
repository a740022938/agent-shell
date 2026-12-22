"""主窗口共用小工具：当前端点读取、本地/云端判定。

被探针、状态条、模型菜单、发送链路等多个簇共用，抽到最底层 mixin。
"""
from core import config


class CommonMixin:
    def _active(self) -> dict:
        return config.active(self.cfg)

    @staticmethod
    def _is_local(p: dict) -> bool:
        base = str(p.get("base_url") or "").lower()
        return any(h in base for h in ("127.0.0.1", "localhost", "::1", "0.0.0.0"))
