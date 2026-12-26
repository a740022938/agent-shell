# 插头：beer（虚拟酿酒车间）

把虚拟酒厂后端（FastAPI，默认 `127.0.0.1:8000`）的接口包成一组成人话工具，
壳里的 AI 拿它当「酿酒员工」：看锅、看该测哪几个窗口、看能不能出厂。
**只读**，不碰界面、不直连库、不写任何东西。

## 注册方式

配置文件 `config/config.json`（不进库，里面有 api_key），在 `mcp.servers` 下加一段：

```json
"beer": {
  "enabled": true,
  "mode": "read",
  "timeout": 60,
  "command": "D:\\agent-shell\\venv\\Scripts\\python.exe",
  "args": ["D:\\agent-shell\\mcp\\beer_server.py"],
  "desc": "虚拟酿酒车间 Beer：看锅、看该测什么、看能不能出厂（只读，10 个工具）"
}
```

改完要重启壳（或在「插头」页点保存）才读到——壳只在启动/重连时读配置。

## 环境变量

| 变量 | 默认 | 用途 |
| --- | --- | --- |
| `BEER_API` | `http://127.0.0.1:8000` | 酒厂后端地址，端口只有一个来源：后端配置 |
| `BEER_TIMEOUT` | `15` | 单次 HTTP 超时（插头自身 `timeout` 是另一层，60s） |
| `BEER_TOKEN` | 空 | 预留：后端开登录后填令牌 |

本机回环**必须绕过系统代理**（`ProxyHandler({})`），否则会被 Clash 之类劫持成 503。

## 10 个工具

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

## 场景预挂（免得多走一步）

`core/presets.py` 里加了 `brewing`（虚拟酿酒车间）场景：一句带酒味的话
（酿酒 / 酒厂 / 批次 / 发酵 / 糖化 / 出罐 / 出库 / 这锅 …）就会把 `mcp:beer`
先挂到模型手上，省掉「想起来 enable_group」那一步。带「按酿酒来」可强制改档。

## 自检

```powershell
.\venv\Scripts\python.exe mcp\beer_server.py --selftest
```

会把每个工具按当前库跑一遍；后端没起时会逐条报连接失败（那是后端的事，不是插头坏了）。
