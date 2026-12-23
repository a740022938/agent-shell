"""数据出图：把表格数据画成柱状 / 折线 / 饼图 PNG（matplotlib 本地，离线）。

现有 `doc_write` 能写 Excel，但数据停在格子里；这一条把一组数画成能直接贴进
报告 / PPT 的图。三类最常用：
  - bar  柱状：比大小，多系列分组并排
  - line 折线：看趋势
  - pie  饼图：看占比（只用单一系列）

中文走系统雅黑 / 黑体，单独设了 axes 负号，避免中文变方框、负号变方块。
图落成本地 PNG，不调外部服务、不花钱。
"""
from __future__ import annotations

from pathlib import Path

from ...readers import size_text
from ..registry import resolve, tool
from . import fs as _fs
from .office import _num

# 纯色板：多系列时按顺序取，不至于每次都是默认那几条撞色
_PALETTE = ["#4C78A8", "#F58518", "#54A24B", "#E45756", "#72B7B2", "#B279A2"]


def _series_list(series, values, series_name: str) -> list[dict]:
    """归一成 [{"name": str, "values": [数字...]}]。

    兼容两种喂法：多系列给 series=[{name, values}]；单系列直接给 values 列表。
    """
    out: list[dict] = []
    if isinstance(series, list) and series:
        for i, s in enumerate(series):
            if isinstance(s, dict):
                vals = [_num(v) for v in (s.get("values") or [])]
                out.append({"name": str(s.get("name") or f"系列{i + 1}"), "values": vals})
            elif isinstance(s, (list, tuple)):
                out.append({"name": f"系列{i + 1}", "values": [_num(v) for v in s]})
    elif isinstance(values, list) and values:
        out.append({"name": series_name or "数值", "values": [_num(v) for v in values]})
    return out


def _draw(chart_type: str, labels: list[str], series: list[dict],
          title: str, x_label: str, y_label: str, width: float, height: float,
          dpi: int) -> Path:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "SimSun"]
    plt.rcParams["axes.unicode_minus"] = False

    fig, ax = plt.subplots(figsize=(width, height), dpi=dpi)
    x = list(range(len(labels)))

    if chart_type == "pie":
        # 饼图只用第一个系列
        vals = series[0]["values"]
        ax.pie(vals, labels=labels, autopct="%1.1f%%", startangle=90,
               colors=_PALETTE[:len(vals)], textprops={"fontsize": 10})
        ax.axis("equal")
    elif chart_type == "bar":
        n = len(series)
        width_bar = 0.8 / max(n, 1)
        for i, s in enumerate(series):
            offset = (i - (n - 1) / 2) * width_bar
            bars = ax.bar([p + offset for p in x], s["values"], width_bar,
                          label=s["name"], color=_PALETTE[i % len(_PALETTE)])
            for b, v in zip(bars, s["values"]):
                if isinstance(v, (int, float)):
                    ax.text(b.get_x() + b.get_width() / 2, b.get_height(),
                            str(v), ha="center", va="bottom", fontsize=8)
        ax.set_xticks(x)
        ax.set_xticklabels(labels)
    else:  # line
        for i, s in enumerate(series):
            ax.plot(x, s["values"], marker="o", label=s["name"],
                    color=_PALETTE[i % len(_PALETTE)])
        ax.set_xticks(x)
        ax.set_xticklabels(labels)

    if title:
        ax.set_title(title, fontsize=14, fontweight="bold")
    if x_label and chart_type != "pie":
        ax.set_xlabel(x_label)
    if y_label and chart_type != "pie":
        ax.set_ylabel(y_label)
    if len(series) > 1 or chart_type != "pie":
        ax.legend(fontsize=9)
    if chart_type != "pie":
        ax.grid(axis="y", linestyle="--", alpha=0.3)
        ax.spines[["top", "right"]].set_visible(False)

    fig.tight_layout()
    return fig


@tool(
    "chart_make",
    "把一组数据画成图表 PNG（matplotlib 本地离线，中文不乱码）。chart_type 选 bar 柱状 / line 折线 / pie 饼图。"
    "labels 是类别名（如月份、产品）；数据给 series=[{\"name\":\"甲\",\"values\":[10,20]}] 多系列，"
    "或单系列直接给 values=[10,20]、series_name 可省。饼图只用单系列。"
    "可给 title、x_label、y_label、width/height（英寸）、dpi；out 不给就落在工作目录、按标题命名。",
    {
        "type": "object",
        "properties": {
            "chart_type": {"type": "string", "enum": ["bar", "line", "pie"],
                           "description": "图表类型：柱状 / 折线 / 饼图"},
            "title": {"type": "string", "description": "图表标题"},
            "labels": {"type": "array", "items": {"type": "string"},
                       "description": "类别名列表（x 轴 / 饼图标签）"},
            "series": {"type": "array", "description": "多系列：[{\"name\":...,\"values\":[...]}]",
                       "items": {"type": "object", "properties": {
                           "name": {"type": "string"},
                           "values": {"type": "array", "items": {}}}}},
            "values": {"type": "array", "items": {}, "description": "单系列数值（与 series 二选一）"},
            "series_name": {"type": "string", "description": "单系列名，可省"},
            "x_label": {"type": "string", "description": "x 轴标题，饼图忽略"},
            "y_label": {"type": "string", "description": "y 轴标题，饼图忽略"},
            "width": {"type": "number", "description": "图宽英寸，默认 8"},
            "height": {"type": "number", "description": "图高英寸，默认 5"},
            "dpi": {"type": "integer", "description": "分辨率，默认 150"},
            "out": {"type": "string", "description": "输出 PNG 路径，可省"},
        },
        "required": ["chart_type", "labels"],
    },
    group="image",
    mode="write",
)
def chart_make(chart_type: str, labels: list, series=None, values=None,
               series_name: str = "", title: str = "", x_label: str = "",
               y_label: str = "", width: float = 8, height: float = 5,
               dpi: int = 150, out: str = "") -> str:
    chart_type = (chart_type or "").strip()
    if chart_type not in ("bar", "line", "pie"):
        return "chart_type 只能是 bar / line / pie"
    labels = [str(x) for x in (labels or [])]
    if not labels:
        return "labels 不能为空：给类别名列表（如月份、产品）"

    series_data = _series_list(series, values, series_name)
    if not series_data:
        return "没有数据：给 series（多系列）或 values（单系列数值）"
    for s in series_data:
        if len(s["values"]) != len(labels):
            return (f"系列「{s['name']}」数值个数 {len(s['values'])} 和类别数 {len(labels)} "
                    "对不上，一一对应才能画")

    if out.strip():
        out_path = resolve(out)
    else:
        stem = (title or chart_type).strip() or "chart"
        out_path = resolve(f"{stem}.png")
    out_path.parent.mkdir(parents=True, exist_ok=True)

    try:
        fig = _draw(chart_type, labels, series_data, title, x_label, y_label,
                    max(3.0, float(width)), max(3.0, float(height)), max(72, int(dpi)))
        bak = _fs._backup(out_path)
        fig.savefig(str(out_path), bbox_inches="tight")
        import matplotlib.pyplot as plt
        plt.close(fig)
    except ImportError as e:
        return f"本机缺依赖（{e.name}），图表做不了；可先用 run_python 装：pip install {e.name}"
    except Exception as e:                    # noqa: BLE001
        return f"画图失败了：{type(e).__name__}: {e}"

    size = out_path.stat().st_size if out_path.exists() else 0
    head = f"已生成 {chart_type} 图 → {out_path}（{size_text(size)}）"
    body = head + f"\n  {len(labels)} 个类别、{len(series_data)} 个系列"
    if bak:
        body += f"\n  原文件已备份（批次 {Path(bak).relative_to(_fs.BACKUP_ROOT).parts[0]}）"
    return body
