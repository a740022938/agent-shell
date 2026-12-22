"""一件工具：换格式。视频 / 音频 / 图片都能转，规则见 `core/convert.py`。

为什么只给一个工具、而不是「convert_video / convert_audio / convert_image」三个：
  模型这一轮想要什么，看后缀就知道（`to="mp3"` 就是抽音轨），分三个反而要它先判
  「这是视频还是音频」——它判错就白跑一趟。一个工具，后缀即命令。
"""
from ... import convert as _c
from ... import media as _m
from ...readers import size_text
from ..registry import resolve, tool


def _pct(before: int, after: int) -> str:
    if not before:
        return ""
    d = (after - before) / before
    if abs(d) < 0.02:
        return "（体积基本没变）"
    return f"省了 {abs(d) * 100:.0f}%" if d < 0 else f"（比原来大了 {d * 100:.0f}%）"


@tool(
    "convert_media",
    "把文件换成另一种格式："
    "**视频** mp4/mkv/mov/webm/avi/flv 互转、视频转 gif、**视频抽音轨**成 mp3/m4a/wav…；"
    "**音频** mp3/m4a/aac/wav/flac/ogg/opus/wma 互转（换容器、降码率）；"
    "**图片** jpg/png/webp/bmp/tif 互转、压小、缩放。"
    "用户说「转成 mp3」「压小一点」「做成 gif」「图片转 jpg」就用它——别用 run_shell 拼 ffmpeg。"
    "要给用户的成品，out 写成完整目标路径（这样才出产物卡）；quality 三档 high/medium/small，"
    "resize 是按长边缩放到多少像素（0 = 不动尺寸）。",
    {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "源文件路径"},
            "to": {"type": "string", "description": "目标格式，写后缀即可：mp3 / mp4 / gif / jpg / webp…"},
            "out": {"type": "string", "description": "目标文件完整路径，可省（省了就落在源文件旁边）"},
            "quality": {"type": "string", "enum": ["high", "medium", "small"],
                        "description": "质量档：high 清楚但大、medium 默认、small 更小"},
            "resize": {"type": "integer", "description": "长边缩到多少像素，0 = 不改尺寸"},
        },
        "required": ["path", "to"],
    },
    group="av",
    mode="write",
)
def convert_media(path: str, to: str, out: str = "", quality: str = "medium",
                  resize: int = 0) -> str:
    f = resolve(path)
    if not f.is_file():
        return f"文件不存在：{f}"
    ext = _c.norm_ext(to)
    try:
        action = _c.plan(f, ext)
    except ValueError as e:
        return str(e)

    dst = None
    if out:
        try:
            dst = resolve(out)
        except PermissionError as e:
            return str(e)
    try:
        res = _c.convert(f, ext, str(dst) if dst else "", quality, resize)
    except (RuntimeError, ValueError) as e:
        return str(e)

    what = {"video": "重编码", "gif": "转 gif", "audio": "抽音轨" if _c.kind_of(f.suffix.lower()) in
            ("video", "gif") else "换格式", "image": "转图片"}.get(res["action"], "转")
    head = (f"[已转 {f.suffix.lstrip('.').upper() or '?'} → {ext.lstrip('.').upper()} · {what} · "
            f"{size_text(res['before'])} → {size_text(res['after'])} {_pct(res['before'], res['after'])} · "
            f"{res['took']:.1f}s]")
    lines = [head, str(res["dst"])]
    if resize:
        lines.append(f"长边缩到 {int(resize)}px 以内")
    if ext in (".gif", _c.GIF_EXT) and res["action"] == "gif":
        lines.append(f"gif 是 {_c.GIF_FPS}fps、宽 {max(64, int(resize or _c.GIF_W))}px，"
                     "太长会很大——要更小就给 resize 或先用 start/end 思路剪短")
    if res["action"] == "audio" and res["before"] and res["after"] > res["before"] * 1.2:
        lines.append("（无损格式如 wav / flac 会比 mp3 大，这是正常的）")
    return "\n".join(lines)
