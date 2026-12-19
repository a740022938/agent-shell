# tools/ —— 自定义工具目录

这个目录下的每个 `.py` 文件都会被自动加载，函数上写 `@tool` 装饰器就是一项新能力。
**不需要改框架任何代码，重启即生效。**

```
tools/
├─ _example.py     模板（下划线开头，不会被加载，复制改名即用）
├─ image/          预留：降噪、超分、抠图、修复
├─ media/          预留：视频、音频
└─ 任意分类/你的工具.py
```

## 最小写法

```python
from core.tools import tool

@tool(
    "工具名",                        # 模型看到的函数名，英文短词最好
    "一句话说明什么时候该用它",        # 模型靠这句决定调不调，比参数说明更重要
    {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "参数说明"}
        },
        "required": ["path"],
    },
    danger=False,                    # True 表示默认禁用，需在设置里放行
    group="fs",                      # 界面分组：fs / shell / text / image / media
)
def my_tool(path: str) -> str:
    return "结果字符串，模型只能看到文字"
```

## 约定

- **返回值必须是字符串**。要传结构化数据就 `json.dumps` 成文本。
- **描述写「什么时候用」**，不要写「怎么实现」——模型是按场景选的，不是按实现选的。
- 文件路径一律用 `from core.tools import resolve` 解析，越界会自动拒绝，不用自己判边界。
- 需要跑外部程序（如 `图像工具.py`）就用 `subprocess`，把 stdout 尾部返回给模型即可。
- 单个文件写坏不影响其它工具，启动时状态栏会提示「N 个工具加载失败」。
