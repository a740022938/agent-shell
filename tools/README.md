# tools/ —— 进程内薄封装插件目录

这个目录下的每个 `.py` 文件都会被自动加载，函数上写 `@tool` 装饰器就是一项新能力。
**不需要改框架任何代码，重启即生效。**

```
tools/
├─ _example.py     模板（下划线开头，不会被加载，复制改名即用）
├─ image/          图像类：出图、降噪、超分、抠图、修复（imagegen.py 已在此）
├─ media/          音视频类：转写、配音、音乐、视频处理
└─ 任意分类/你的工具.py
```

## 一、两条插件路线，先选对

外部能力接进来有两条路，按「它是不是独立应用」选：

| | 进程内薄封装（本目录 `tools/`） | MCP 子进程插头（`config.json → mcp.servers`） |
|---|---|---|
| 适用 | 起一次子进程、跑完就退的轻量封装（如调 sd-shell cli 出图） | 有自己目录 / venv / 常驻服务、可独立启停的应用（工具箱 Pro、下载器、浏览器） |
| 隔离 | 只 `subprocess` 起外部进程，**不 import 外部代码** | 独立 stdio 子进程，握手 → 列工具 → 调用 |
| 工具名 | 自定义英文短词 | `mcp__<server>__<tool>`，由框架自动拼 |
| 配置 | 无需配置，放文件即加载 | 在 `mcp.servers` 里登记 command/args/env/cwd/timeout，`enabled=false` 即拔下 |
| 落点 | `tools/<分类>/` | 配置项 + 对应 `mcp/<server>_server.py` 转接器 |

> 被主体反复调用的本地适配层（ffmpeg/ffprobe、本地 ASR/TTS）留在 `core/`，不拆到插件——
> 规模小、拆出去回归风险大。判断标准见 `docs/施工方案-外部应用插件化.md`。

## 二、最小写法

```python
import sys
from pathlib import Path

# 插件在 tools/<分类>/ 下，项目根是上两级；插进 sys.path 才能用绝对导入
ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.tools import resolve, tool   # 绝对导入，不要用相对导入（插件不在 core 包里）


@tool(
    "my_tool",                       # 模型看到的函数名，英文短词最好
    "一句话说明什么时候该用它。",      # 模型靠这句决定调不调，比参数说明更重要
    {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "参数说明"},
        },
        "required": ["path"],
    },
    group="fs",                      # 界面分组，见下表
    mode="read",                     # read / write / exec
    timeout=None,                    # 工具级超时（秒）；None 走调度层按 mode 分档
)
def my_tool(path: str) -> str:
    f = resolve(path)               # 路径越界自动抛 PermissionError，框架转成错误回执
    return "结果字符串，模型只能看到文字"
```

## 三、`@tool` 字段

| 字段 | 取值 | 说明 |
|---|---|---|
| `name` | 英文短词 | 工具名；内置重名会直接报错，远端同名覆盖 |
| `description` | 一句话 | 写「什么时候用」，别写「怎么实现」——模型按场景选，不按实现选 |
| `parameters` | JSON Schema | 参数表；必填项写进 `required` |
| `group` | `fs / shell / text / image / media / code / system …`；远端是 `mcp:<名>` | 场景分组下发用，组名必须真实存在 |
| `mode` | `read`（默认）/ `write` / `exec` | read 只读任何档可用；write 改文件标准档起；exec 跑命令，标准档每次人工确认 |
| `danger` | `True / False` | `True` 等同 `mode="exec"`，默认禁用需放行 |
| `par` | `True / False` | 是否并发安全：纯读、不碰界面、不写共享状态才给 `True` |
| `timeout` | 秒数 / `None` | 出图、打包、压视频这类长任务显式给长一点（如 600），别被 exec 档 120s 先掐断；`None` 回退到 mode 档位 |

## 四、约定与边界

- **返回值必须是字符串**。要传结构化数据就 `json.dumps` 成文本；产物图/音走 `attach` 仓库，别把大 base64 塞正文。
- **文件路径一律 `resolve` 解析**，越界框架自动拒绝，不用自己判边界。
- **外部进程隔离**：只 `subprocess` 起外部程序（带独立 venv / 独立目录），不 import 它的代码；跑完进程退出、释放显存/内存，不做常驻 server。
- **链路不在位要返回人话**：外部引擎 / venv / 入口文件缺失时，先探一下再返回一句说明（如「本地出图链路不在位：找不到 …」），别让它抛堆栈给模型。
- **判不准往「会改东西」倒**：只读 / 空转判定拿不准时，宁可少省几步，也别误伤真干活的命令。
- **单文件写坏不影响其它工具**：加载失败会汇总到状态栏「N 个工具加载失败」，其余照常。

## 五、加载规则（loader）

- 扫 `tools/` 下所有层级 `*.py`；**下划线或点开头**的文件、目录都跳过（`_example.py` 本身不加载）。
- 子目录即分类，目录名不参与工具名。
- 重复加载同名工具会被跳过；内置工具先占名，别和内置重名。

## 六、新增一项外部能力的步骤

1. **定路线**：独立应用 / 常驻服务 → 走 MCP（第七节）；单次子进程封装 → 走本目录。
2. **建文件**：复制 `_example.py`，落到对应分类目录；改 `@tool` 名、描述、参数、group、mode。
3. **隔离链路**：外部程序路径 / venv 写在插件内部，`core/` 主体不感知外部目录；换引擎只改这一个文件。
4. **降级**：引擎不在位时返回人话，不起进程。
5. **补测试**：仿 `tests/test_imagegen.py`——不真起引擎，桩掉子进程，验注册、参数拼装、闸门拦截、降级回执。
6. **回归**：跑 `tests/regress.ps1`（不带 `-Cloud`，不烧线上余额），绿了再提交。

## 七、MCP 插头登记（独立应用）

在 `config.json → mcp.servers.<名>` 里登记：

```json
"media": {
  "command": "E:\\AI\\工具箱Pro\\venv\\Scripts\\python.exe",
  "args": ["D:\\agent-shell\\mcp\\media_server.py"],
  "cwd": "E:\\AI\\工具箱Pro",
  "enabled": true, "mode": "write", "timeout": 3600,
  "tool_modes": {"browser_click": "write"}
}
```

- `enabled=false` 即拔下：不握手、不注册、不进提示词组。
- 握手 / 列工具失败只记错误、不崩主循环，失败进程会被清理。
- 转接器在 `mcp/<名>_server.py`：读表拼命令行，真正干活的是外部子进程。
- 场景分组（`core/presets.py`）里把 `mcp:<名>` 并进对应场景，模型才会在对的活里看见它。
