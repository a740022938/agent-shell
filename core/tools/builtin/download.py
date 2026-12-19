"""下文件工具：把 core/download.py 的结果说成人话。

和 http_request 的分界要跟模型讲清：**看答复**用 http_request（正文给模型读），
**搬文件**用 download_file（几个 G 也照搬、断了能接）。模型分不清这两个会拿
http_request 去拖模型权重，那 4MB 截断会把它坑得莫名其妙。
"""
from __future__ import annotations

from ... import download as dl
from ..registry import report, resolve, tool


@tool(
    "download_file",
    "把一个文件从网上下到本地，支持断点续传（断了重跑会接着下，不从头来），"
    "下载过程中会实时报进度。用来下模型权重、安装包、数据集、压缩包这类大文件。"
    "只是要看接口返回的内容，用 http_request，别用这个。",
    {
        "type": "object",
        "properties": {
            "url": {"type": "string",
                    "description": "文件直链，必须带 http:// 或 https://"},
            "save_to": {"type": "string",
                        "description": "存到哪儿（相对路径按工作目录算）。"
                                       "父目录会自动建；已有同名文件会被替换"},
            "expected_mb": {"type": "number",
                            "description": "这个文件应该多大（MB）。给了就会在下完后核对，"
                                           "对不上判失败并保留 .part。不确定就别填"},
            "timeout": {"type": "number",
                        "description": "单次连接等多久算超时（秒），默认 60。"
                                       "别用总时长——大文件本来就要下很久"},
            "retries": {"type": "number",
                        "description": "断了自动再试几次，默认 3。每次从已下的位置接着下"},
            "allow_insecure": {"type": "boolean",
                               "description": "跳过 https 证书校验（自签证书的内网服务才用），默认不跳"},
        },
        "required": ["url", "save_to"],
    },
    group="web",
    mode="write",
)
def download_file(url: str, save_to: str, expected_mb: float = 0, timeout: float = 60,
                  retries: int = 3, allow_insecure: bool = False) -> str:
    dst = resolve(save_to)
    expected = int(float(expected_mb) * 1024 * 1024) if expected_mb else 0

    def tick(done: int, total: int, note: str) -> None:
        if note:
            report("download_file", done, total, note)
            return
        if total:
            pct = done * 100.0 / total
            report("download_file", done, total,
                   f"下载中 {pct:.0f}% · {dl.human(done)} / {dl.human(total)}")
        else:
            report("download_file", done, 0, f"下载中 {dl.human(done)}（总大小未知）")

    try:
        r = dl.download(url, dst, expected_bytes=expected, timeout=float(timeout),
                        retries=int(retries), allow_insecure=bool(allow_insecure),
                        progress=tick)
    except dl.DownloadError as e:
        return f"没下成：{e}"
    except PermissionError as e:
        return str(e)

    if not r["ok"]:
        return (f"没下成：{r['error']}\n"
                f"已经下的部分留在 {r['part']}（{dl.human(r['size'])}），"
                f"再跑一次同样命令会接着下。")

    lines = [f"下完了：{r['path']}",
             f"{dl.human(r['size'])}，用了 {r['seconds']:.1f} 秒，"
             f"平均 {dl.human(r['speed'])}/s"]
    if r["resumed_from"]:
        lines.append(f"这次是从 {dl.human(r['resumed_from'])} 处接着下的（前面那段早就有了）")
    if r["attempts"] > 1:
        lines.append(f"中途断了 {r['attempts'] - 1} 次，自动接上了")
    if expected:
        lines.append(f"大小核对：{dl.human(r['size'])}，和你要的 {dl.human(expected)} 一致")
    return "\n".join(lines)
