# main_window 单体拆分施工方案 · v0.1

> 依据：2026-12-23 逐行摸过 `D:\agent-shell\ui\main_window.py`（2181 行 / 123 方法）的实际代码，不是凭印象。
> 锚点：`v65-拆壳前基线`（HEAD `7b3813c`，本地脚本全绿，工作区干净）。
> 边界：**只拆视图层物理文件，内核一行不动**；视图只经 `ui/controller.py` 门面碰 Agent / Runtime / Session。

---

## 一、目标（一句话）

把唯一未拆的大单体 `main_window.py` 按内聚簇分到 `ui/window/` 下专职模块，
让每个文件只管一件事；`MainWindow` 类、公开方法名、模块级导出、信号槽接线全部保持不变，
做到「搬位置、不改行为」，每簇搬完都可独立回归。

## 二、为什么这么拆（现状摸底）

### 2.1 现状

- `ui/main_window.py` 2181 行，是 ui 目录下唯一没分层的大文件；其余 `dialogs/ panels/ widgets/ sidebar/ theme/ controller/ worker/ autonomous_worker` 都已成专职模块。
- 门面（U1）已收口：窗口侧几乎全走 `self.ctl.<方法>`，全文件只有一处直接赋 `self.agent.emit = self.worker.event.emit`（Worker 接线，按门面约定保留）。
- 状态字段分五类：内核/门面引用、配置与会话元数据、探针态（served/health/last_call/last_error）、右栏与提示位态、面板控件实例、定时器/托盘。

### 2.2 已核清、不可破的测试契约（拆完必须仍满足）

1. `from ui.main_window import MainWindow` / `import ui.main_window as MW`：模块与类名必须留在 `main_window`。
2. `MainWindow._on_event(w, ...)`、`MainWindow._on_job_done(FakeSelf(), ...)`、`MainWindow._send.__get__(w, MainWindow)`：方法必须仍可从 `MainWindow` 类解析（mixin 继承链 MRO 可满足）。
3. `from ui.main_window import MIN_CENTER_W, MAX_W, RIGHT_W, _tiny`：模块级常量/工具函数必须在 `main_window` 命名空间可见（新模块定义、`main_window` re-export）。
4. 测试 `mock.patch("ui.main_window.config.save", ...)` / `mock.patch("ui.main_window.theme.detect", ...)`：打的是共享模块对象上的属性，跨模块仍生效，mixin 方案不破坏。
5. 测试直接访问 `w.split`、`w.chat`、`w.input`、`w.think_box`、`w.status` 等控件实例：这些属性仍由 `MainWindow.__init__`/`_build_*` 挂到实例上，不变。

## 三、技术路线：mixin 分文件，不做真分层重画

### 3.1 为什么不上真分层

真分层（控制器/视图/状态分离、控件归属重画、信号槽重新接线）改动面太大，114+ 本地回归扛不住，也超出本轮「减负」的目标。
本轮只做**物理分文件**：每个簇一个 mixin 类，方法定义在新文件，逻辑上仍 `self.<控件>` / `self.<状态>` 访问窗口实例；
`MainWindow(CommonMixin, NotesMixin, ProbesMixin, ..., QMainWindow)`，方法经 MRO 解析到对应 mixin。

### 3.2 守两条

- **行为零改动**：搬位置不改逻辑、不改文案、不改控件名、不改默认值。
- **不预留空架子**：不抽抽象基类、不写插件管理器/注册装饰器/空接口/`**kwargs` 兜底（沿用既定约定）。

### 3.3 信号归属

类级 `Signal`（`web_ready / mcp_ready / served_ready / health_ready / job_done`）**仍定义在 `MainWindow` 类**（Qt 信号挂在 QObject 派生类最稳）；各 mixin 方法只 `self.<信号>.emit(...)`，不在 mixin 里声明信号。

## 四、模块边界（落点 `ui/window/`）

| 新文件 | 簇 | 归入的方法（按摸底行号） |
|---|---|---|
| `controls.py` | 内嵌控件 + 常量/工具 | `_ColBox / _FitScroll / _Composer`；`RIGHT_W / MAX_W / MIN_CENTER_W / _TAIL / _human_size / _tiny / ACCESS_ITEMS / THINK_ITEMS` |
| `common.py` | 共用小工具 | `_active`（配置读当前端点）、`_is_local`（端点判本地） |
| `notes.py` | 提示位 + 配置落盘 | `_note / _save_cfg / _clear_note` |
| `probes.py` | 后台预热 / 探活 | `_warm_mcp / _on_mcp_ready / _warm_web / _on_web_ready / _probe_served / _on_served / _served_text / _model_text / _probe_health / _on_health` |
| `tray.py` | 托盘 / 通知 / 退出 | `_setup_tray / _tray_activated / _show_from_tray / _notify_cfg / _push_notification / _quit_app` |
| `status.py` | 顶栏 / 状态条 / 运行信息 / 任务面板 | `_sync_bar / _sync_topbar / _lamp_for / _show_step / _refresh_status / _update_info / _jobs_text / _on_job_done / _task_stamp_now / _poll_tasks / _on_tasks_changed / _sync_task_badge / _ctx_text` |
| `rightpane.py` | 右栏进度⇄预览 / 宽度 / 计划适配 | `_sync_plan_badge / _show_progress / _back_to_preview / _preview_artifact / _widen_right / _remember_width / _reset_right_width / eventFilter / _fit_plan_view / _apply_plan_fit` |
| `modelmenu.py` | 模型/服务商/权限切换 / 外观 | `_model_menu / _build_model_menu / _pick_external / _on_think_changed / _pick_model / _after_switch / _on_access_changed / _on_scheme_changed / _repaint_theme / _pick_theme / _theme_menu / showEvent / changeEvent` |
| `settings.py` | 设置弹窗 / 工具开关 / MCP 重连 | `_settings / _mcp_manage / _open_settings / _reload_mcp / _on_tool_toggle / _on_tools_bulk` |
| `sessions.py` | 会话管理 / 重置 / 元数据 / 侧栏刷新 | `_busy / _reset_view / _reset_input_drafts / _reset_preview / _save_session / _touch_meta / _refresh_sidebar / _new_session / _switch_session / _delete_session` |
| `attach.py` | 附件 / 粘贴 / 拖拽 | `_on_image_pasted / _add_att / _del_att / _render_atts / _att_chip / _on_files_dropped / dragEnterEvent / dropEvent` |
| `runner.py` | 发送 / 执行线程 / 重发编辑 / 停止收尾 / 输入自增高 / 自治 | `ask_about_job / _send / _send_text / _spawn_worker / _on_run_btn / _set_busy_ui / _pickup_run / _cut_from_user / _retry / _edit / _fit_input / _stop / _on_finished / _start_autonomous / _ask_acceptance / _on_auto_finished` |
| `events.py` | 事件分发 / 审批 / 提问 / 授权弹层 | `_on_event / _ask_approval / _on_answer / _ask_grant` |

### 留在 `main_window.py`

`__init__ / apply_config / _window_size / _build_ui / _build_sidebar / _build_center / _build_bar / _build_panels / _sync_bottom_col / resizeEvent / closeEvent`，加上类级信号与 `main()`。

## 五、迁移顺序（每步一道闸，可回退）

1. **controls.py**：纯控件/常量/工具搬运，零行为风险；`main_window` re-export。跑 composer/rightwidth/topbar/theme 相关离线脚本。
2. 按依赖从低到高搬 mixin：`common → notes → probes → tray → status → rightpane → modelmenu → settings → sessions → attach → runner → events`。
3. 每搬一簇：`venv\Scripts\python.exe tests\<对应脚本>.py` 核对，再视情况跑一次本地全量回归。
4. 收尾：全量本地回归（`tests\regress.ps1`，先 `git checkout -- data/flows`），核对不红；更新架构文档；提交并打 tag。

## 六、预留口子（沿用既定约定）

- 事件契约只加字段不删；门面方法名稳定，视图只调门面。
- 右栏 Panel 可插拔；工具分组/服务商/护栏数值走配置段；颜色一律 palette 取、不硬编码。
- 新簇仍可继续从 `main_window` 往外搬，边界口子保留。

## 七、不做项（本轮明确不碰）

- 不重画前端、不换框架（Electron/TS 壳等拒绝项沿用）。
- 不拆子 Agent、不做并发/排队、不多模型并行投票。
- 不打包 exe（二期搁置）。
- 不为凑分层抽抽象基类/空接口/工厂桩。

---

## 八、落地结果（2026-12-23 封板）

- `main_window.py` 由 **2181 行 → 473 行**；`ui/window/` 共 13 个模块（含空 `__init__`），最大 `runner.py` 217 行、`status.py` 214 行、`modelmenu.py` 195 行。
- 继承链：`MainWindow(CommonMixin, NoteMixin, ProbesMixin, TrayMixin, StatusMixin, RightPaneMixin, ModelMenuMixin, SettingsMixin, SessionMixin, RunnerMixin, AttachMixin, EventsMixin, QMainWindow)`。
- 全量本地回归 `tests/regress.ps1`：**114 脚本全绿**（217s），内核一行未动。

### 踩到并记下的一个坑

测试用 `MW.AgentWorker = lambda *a, **k: _NoThread()` 把执行线程打桩成假线程。拆分前 `_spawn_worker` 在 `main_window` 内，运行时查本模块命名空间，命中替换；拆到 `runner.py` 后查的是 runner 模块全局，**替换不再生效**，真线程起来、`_busy()` 变真，第二次发送被忙态拦下（`test_attach` 3 条连锁失败）。

修法：worker 构造抽回 `main_window._build_worker(agent)`，`runner._spawn_worker` 调 `self._build_worker(...)`；`AgentWorker` 类 import 留在 `main_window` 命名空间以命中打桩。**凡是「测试打模块级类/函数」的隔离桩，被打桩的构造点必须留在该模块内。**
