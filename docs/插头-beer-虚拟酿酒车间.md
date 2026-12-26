# 插头：beer（虚拟酿酒车间）

把虚拟酒厂后端（FastAPI，默认 `127.0.0.1:8000`）的接口包成一组成人话工具，
壳里的 AI 拿它当「酿酒员工」：看锅、看该测哪几个窗口、看能不能出厂、弄配方草稿，
也能为三闸口（投料/出罐/出库）提申请单。**不直连库、不改程序**：一切写操作过后端接口，
过三闸口要人点头，发布配方仍归人。

## 注册方式

配置文件 `config/config.json`（不进库，里面有 api_key），在 `mcp.servers` 下加一段：

```json
"beer": {
  "enabled": true,
  "mode": "write",
  "timeout": 60,
  "command": "D:\\agent-shell\\venv\\Scripts\\python.exe",
  "args": ["D:\\agent-shell\\mcp\\beer_server.py"],
  "env": {
    "BEER_AI_USER": "assistant",
    "BEER_AI_PASSWORD": "<正式库里 assistant 账号的口令>"
  },
  "desc": "虚拟酿酒车间 Beer：看锅、看该测什么、看能不能出厂，也能替三闸口提申请单（16 个工具；批准权在人）"
}
```

改完要重启壳（或在「插头」页点保存）才读到——壳只在启动/重连时读配置。

## 环境变量

| 变量 | 默认 | 用途 |
| --- | --- | --- |
| `BEER_API` | `http://127.0.0.1:8000` | 酒厂后端地址，端口只有一个来源：后端配置 |
| `BEER_TIMEOUT` | `15` | 单次 HTTP 超时（插头自身 `timeout` 是另一层，60s） |
| `BEER_AI_USER` | `assistant` | AI 账号名，角色必须是 assistant（只能提申请 + 弄配方草稿） |
| `BEER_AI_PASSWORD` | 空 | 不配只能看，提不了申请也改不了配方 |

本机回环**必须绕过系统代理**（`ProxyHandler({})`），否则会被 Clash 之类劫持成 503。
令牌只在进程内缓存，401 自动重登一次，不落盘。

## 16 个工具

| 工具 | 说人话 |
| --- | --- |
| `plant_status` | 整个酒厂现在什么情况：后端在跑吗、正式库还是演示库、几支批次、多少待补测 |
| `list_batches` | 列出最近几支批次：编号、酒名、状态、容量、待补测窗口数 |
| `batch_overview` | 某一锅的现状：状态、配方版本、走过哪些阶段、最近流水、下一步 |
| `batch_next_steps` | 这一锅眼下要做的事：配方闸口、工艺下一步、要量哪几个窗口、碳化登记 |
| `release_checklist` | 能不能出厂、首锅验收还差什么，逐条说缺口 |
| `batch_cost` | 花了多少钱：物料/能耗/包装三段小计、合计、每升、还差几项单价 |
| `list_recipes` | 配方目录：按酒族列版本、在用还是草稿、容量 |
| `measurement_queue` | 全厂还差哪些实测：哪一锅、量什么、间隔多久、反算哪个常数 |
| `finished_goods` | 成品仓：进了多少、出了多少、在库多少 |
| `constants_summary` | 常数台账：哪些还是参考值、各管什么 |
| `pending_actions` | 有哪几张申请单等人点头（AI 自己批不了） |
| `request_action` | 替三闸口提申请单：投料 / 出罐 / 出库 |
| `create_recipe` | 建一支新酒的草稿（新酒族），可拿现有配方当模板借配料 |
| `clone_recipe` | 把在用版本克隆成下一版草稿——改配方的正道，原版不动 |
| `set_recipe_grains` | 整表改草稿的麦芽单（已发布版本会被后端 409 拦） |
| `set_recipe_materials` | 整表改草稿的酒花酵母（同上） |

## 三闸口与配方：AI 到哪儿为止

| 动作 | AI 能不能做 | 落在哪 |
| --- | --- | --- |
| 看锅 / 看成本 / 看能不能出厂 | 能 | 只读接口 |
| 投料 / 出罐 / 出库 | **只能提申请单** | `pending_actions` + `request_action`，等人在工程台「待确认」页点头 |
| 自己批自己的申请 | 不能（403） | `assistant` 角色没有 approve / reject |
| 建配方 / 克隆下一版 / 改草稿配料 | 能 | 全落在 draft 上 |
| 发布配方（决定下一锅用哪版） | 不能（403） | 只在人的界面 |
| 改常数 / 改价 / 建账号 / 删批次 | 不能（403） | 只在人的界面 |

## 厂房锁：这一轮不给文件、命令行、代码

`core/presets.py` 认到「酿酒车间」场景时，`core/agent.py` 会调
`registry.set_deny(presets.BREWING_LOCK)`，锁掉 `fs / shell / code / doc / desktop /
flow / job / system` 这几组：**这一轮真的调不到，`enable_group` 也揽不回来**，
挂起清单里也不会出现（免得模型以为能唤回来）。

为什么非锁不可：应用层角色矩阵再严，只要 AI 手里有文件写和命令行，它就能
`sqlite3 data\brewery.db` 直接改表，或者改掉 `access.py` 把闸口取消掉——闸口就成了摆设。
锁在这一层，"给使用权不给拆房权"才是真的。

用户接下来要看文件/改代码时，另起一轮说个别的活即可，锁只在当前这一轮有效。

## 场景预挂（免得多走一步）

`core/presets.py` 里加了 `brewing`（虚拟酿酒车间）场景：一句带酒味的话
（酿酒 / 酒厂 / 批次 / 发酵 / 糖化 / 出罐 / 出库 / 这锅 …）就会把 `mcp:beer`
先挂到模型手上，省掉「想起来 enable_group」那一步。带「按酿酒来」可强制改档。

## 自检

```powershell
.\venv\Scripts\python.exe mcp\beer_server.py --selftest
```

会把每个只读工具按当前库跑一遍（`request_action` / 四个配方写工具跳过，免得在真库留单子或草稿）；
后端没起时会逐条报连接失败（那是后端的事，不是插头坏了）。
