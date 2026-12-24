"""本地出图工具：文生图 / 图生图重绘，走 sd-shell 单次点火链路。

链路边界（隔离原则）：
  - 引擎、模型、参数拼装、台账都归 `D:\\AI-Models\\sd-shell`（独立 venv、独立目录）；
  - 这里不 import 它的任何代码，只起它 venv 里的 `src\\cli.py` 子进程，把命令行
    参数传进去，拿回产物路径。两边不共用依赖、不共用脚本。
  - 跑完进程退出、释放显存；不做常驻 server。

本文件是 `tools/` 下的进程内薄封装插件：core 主体不感知 sd-shell 路径，
换引擎只改这一个文件。产物落在 sd-shell 的 outputs 目录；这里读字节附给模型看
（attach 直读，不过文件闸门）。
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import attach, config, execproc  # noqa: E402
from core.tools import registry  # noqa: E402
from core.tools.registry import report, resolve, tool  # noqa: E402

SD_ROOT = Path(r"D:\AI-Models\sd-shell")
SD_PY = SD_ROOT / "venv" / "Scripts" / "python.exe"
SD_CLI = SD_ROOT / "src" / "cli.py"

# 出图慢（H3 实测约 2 分钟一条），默认按后台长任务口径给超时；参数可覆盖。
DEFAULT_TIMEOUT = 600
_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _chain_ready() -> str:
    """链路不在位时返回一句人话；在位返回空串。"""
    if not SD_PY.is_file():
        return (f"本地出图链路不在位：找不到 {SD_PY}（sd-shell venv）。"
                "需要先装好 sd-shell 本地画壳。")
    if not SD_CLI.is_file():
        return (f"本地出图链路不在位：找不到 {SD_CLI}（cli 入口）。"
                "sd-shell 版本可能过旧，缺无界面点火入口。")
    return ""


def _run_cli(argv: list[str], timeout: int) -> tuple[int, str]:
    """起 sd-shell cli 子进程，返回 (退出码, 合并输出)。"""
    env = os.environ.copy()
    p = None
    job = None
    try:
        p = subprocess.Popen(
            [str(SD_PY), str(SD_CLI), *argv],
            cwd=str(SD_ROOT),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=_CREATE_NO_WINDOW,
            env=env,
        )
        job = execproc.attach_memory_limit(p, execproc.memory_limit_mb())
        out, _ = p.communicate(timeout=timeout)
        return p.returncode or 0, (out or "").strip()
    except subprocess.TimeoutExpired:
        if p is not None:
            execproc.kill_tree(p.pid)
            try:
                p.wait(timeout=5)
            except subprocess.SubprocessError:
                pass
        return -1, f"超时（{timeout}s），已中断出图进程。"
    except (FileNotFoundError, OSError) as e:
        return -1, f"起不了出图进程：{type(e).__name__}: {e}"
    finally:
        execproc.close_job(job)


def _pick_output(out: str) -> str:
    """从 cli 输出末段找 `OUTPUT: <路径>`。"""
    for line in reversed(out.splitlines()):
        line = line.strip()
        if line.startswith("OUTPUT:"):
            return line[len("OUTPUT:"):].strip()
    return ""


def _build_argv(prompt: str, negative: str, init_image: str, width: int, height: int,
                steps: int, cfg: float, seed: int, lora: str, lora_weight: float) -> list[str]:
    argv = ["--prompt", prompt]
    if negative:
        argv += ["--negative", negative]
    if init_image:
        argv += ["--init-image", init_image]
    if width:
        argv += ["--width", str(width)]
    if height:
        argv += ["--height", str(height)]
    if steps:
        argv += ["--steps", str(steps)]
    if cfg:
        argv += ["--cfg", str(cfg)]
    if seed is not None:
        argv += ["--seed", str(seed)]
    if lora:
        argv += ["--lora", lora, "--lora-weight", str(lora_weight)]
    return argv


def _generate(argv: list[str], timeout: int, action: str) -> str:
    ready = _chain_ready()
    if ready:
        return ready
    report("image_generate", 0, 0, "本地出图中（单次点火，跑完释放显存）…")
    code, out = _run_cli(argv, timeout)
    output = _pick_output(out)
    if code == 0 and output and Path(output).is_file():
        try:
            sid = attach.save_file(output)
            pic = f"[[attach:att://{sid}]]"
        except Exception as e:                # noqa: BLE001
            pic = f"（产物附上失败：{type(e).__name__}）"
        return (f"本地出图完成（{action}）。\n产物：{output}\n{pic}\n"
                "图已附在你这边，直接看；要改提示词 / 尺寸再来一条。")
    tail = "\n".join(out.splitlines()[-20:])
    return f"出图失败（退出码 {code}）。\n{tail}"


@tool(
    "image_generate",
    "本地文生图：按提示词画一张图（本机 sd-shell / H3，离线、不花钱）。"
    "要配图、插画、头像、壁纸、封面这类就用它；改已有图片用 image_edit。"
    "出图较慢（约 2 分钟一条），单条别并发；提示词用中文即可，画面里的招牌文字可能是模型造的假字。",
    {
        "type": "object",
        "properties": {
            "prompt": {"type": "string", "description": "画面描述（提示词）"},
            "width": {"type": "integer", "description": "宽像素，默认 768"},
            "height": {"type": "integer", "description": "高像素，默认 1360（竖屏）"},
            "steps": {"type": "integer", "description": "采样步数，默认 6（蒸馏少步模型）"},
            "cfg": {"type": "number", "description": "CFG 提示词贴合度，默认 1.0"},
            "seed": {"type": "integer", "description": "种子，-1 随机，默认 -1"},
            "negative": {"type": "string", "description": "负向提示词（CFG=1.0 时无效）"},
            "lora": {"type": "string", "description": "LoRA 名（去扩展名），留空不挂"},
            "lora_weight": {"type": "number", "description": "LoRA 权重，默认 1.0"},
            "timeout": {"type": "integer", "description": "超时秒数，默认 600"},
        },
        "required": ["prompt"],
    },
    group="image",
    mode="exec",
    timeout=DEFAULT_TIMEOUT,
)
def image_generate(prompt: str, width: int = 768, height: int = 1360, steps: int = 6,
                   cfg: float = 1.0, seed: int = -1, negative: str = "",
                   lora: str = "", lora_weight: float = 1.0,
                   timeout: int = DEFAULT_TIMEOUT) -> str:
    prompt = (prompt or "").strip()
    if not prompt:
        return "提示词不能为空：先说要画什么。"
    argv = _build_argv(prompt, negative, "", width, height, steps, cfg, seed, lora, lora_weight)
    return _generate(argv, int(timeout or DEFAULT_TIMEOUT), "文生图")


@tool(
    "image_edit",
    "本地图生图 / 参考重绘：以一张已有图为输入，按新提示词改画（本机 sd-shell / H3，离线）。"
    "注意：这条链路是整图参考重绘，不做局部遮罩重绘，锁不住局部五官；要保脸去局部人物仍走修补链路。",
    {
        "type": "object",
        "properties": {
            "init_image": {"type": "string", "description": "输入 / 参考图路径"},
            "prompt": {"type": "string", "description": "想要的改画描述"},
            "width": {"type": "integer", "description": "宽像素，默认沿用输入图方向，可省"},
            "height": {"type": "integer", "description": "高像素，可省"},
            "steps": {"type": "integer", "description": "采样步数，默认 6"},
            "cfg": {"type": "number", "description": "CFG，默认 1.0"},
            "seed": {"type": "integer", "description": "种子，-1 随机"},
            "negative": {"type": "string", "description": "负向提示词"},
            "lora": {"type": "string", "description": "LoRA 名（去扩展名），留空不挂"},
            "lora_weight": {"type": "number", "description": "LoRA 权重，默认 1.0"},
            "timeout": {"type": "integer", "description": "超时秒数，默认 600"},
        },
        "required": ["init_image", "prompt"],
    },
    group="image",
    mode="exec",
    timeout=DEFAULT_TIMEOUT,
)
def image_edit(init_image: str, prompt: str, width: int = 0, height: int = 0, steps: int = 6,
               cfg: float = 1.0, seed: int = -1, negative: str = "",
               lora: str = "", lora_weight: float = 1.0,
               timeout: int = DEFAULT_TIMEOUT) -> str:
    src = resolve(init_image)
    if not src.is_file():
        return f"参考图不存在：{src}"
    prompt = (prompt or "").strip()
    if not prompt:
        return "改画描述不能为空：说想把这张图改成什么。"
    argv = _build_argv(prompt, negative, str(src), width, height, steps, cfg, seed, lora, lora_weight)
    return _generate(argv, int(timeout or DEFAULT_TIMEOUT), "图生图重绘")
