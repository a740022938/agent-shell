"""设置弹窗、工具开关、MCP 重连。

设置对话框确认后回写配置、套窗口、重配工具；插头清单动过才重连 MCP，
省得白拉进程。工具全开/全关一次写盘，不走单条反复 configure。
"""
from PySide6.QtWidgets import QDialog

from core import config, tools
from ui.dialogs.settings import SettingsDialog


class SettingsMixin:
    def _settings(self):
        self._open_settings()

    def _mcp_manage(self):
        """左栏「插头」直达：开设置并跳到插头页（tab 2）。"""
        self._open_settings(tab=2)

    def _open_settings(self, tab: int | None = None):
        dlg = SettingsDialog(self.cfg, self,
                             on_tool_toggle=self._on_tool_toggle,
                             on_tool_bulk=self._on_tools_bulk)
        if tab is not None:
            dlg.tabs.setCurrentIndex(tab)
        if dlg.exec() == QDialog.Accepted:
            self.cfg.update(dlg.values())
            self._save_cfg()
            self.apply_config(self.cfg)
            self.ctl.sync_cfg(self.cfg)
            self._after_switch()            # 套窗口 + 估算比例按新模型重取
            self._refresh_status()
            if getattr(dlg, "mcp_changed", False):   # 插头清单动过才重连，省得白拉进程
                self._reload_mcp()

    def _reload_mcp(self):
        old = getattr(self, "mcp", None)
        self.mcp = None
        if old:
            try:
                old.close()
            except Exception:               # noqa: BLE001
                pass
        # 先把上一轮的 MCP 工具摘掉，删掉的 server 不能留影子
        for name in [n for n, t in list(tools.REGISTRY.items())
                     if t.group.startswith("mcp:")]:
            tools.REGISTRY.pop(name, None)
        self._refresh_status()
        self._warm_mcp()

    def _on_tool_toggle(self, name: str, enabled: bool) -> None:
        disabled = set(config.tool_switch(self.cfg))
        if enabled:
            disabled.discard(name)
        else:
            disabled.add(name)
        config.set_tool_switch(self.cfg, disabled)
        self._save_cfg()
        tools.configure(self.cfg)
        self._refresh_status()

    def _on_tools_bulk(self, disabled) -> None:
        """全开 / 全关：一次写盘。

        走单个 _on_tool_toggle 会写四十多次 config.json——机械盘上能卡半秒，
        而且每写一次都要重新 configure 一遍。
        """
        config.set_tool_switch(self.cfg, set(disabled))
        self._save_cfg()
        tools.configure(self.cfg)
        self._refresh_status()
