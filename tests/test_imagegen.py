"""本地出图薄封装的回归：注册 / 拼装 / 解析 / 闸门拦截，不真起引擎。

真起 sd-cli 吃显存、约 2 分钟一条，这里只验：
  1. 两个工具注册进 image 组、exec 档；
  2. 命令行参数拼装对（空值不传、尺寸/种子/LoRA 都落到对应位）；
  3. 从 cli 输出里解析产物路径；
  4. 空提示词 / 参考图不存在 / 路径越界 都被拦在起进程之前。
"""
from __future__ import annotations

import importlib.util
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from core.tools import registry  # noqa: E402

# 出图工具已挪到 tools/image/ 插件位（进程内薄封装），按 loader 同样的方式加载它。
_plugin = ROOT / "tools" / "image" / "imagegen.py"
_spec = importlib.util.spec_from_file_location("test_imagegen_plugin", _plugin)
imagegen = importlib.util.module_from_spec(_spec)
sys.modules["test_imagegen_plugin"] = imagegen
_spec.loader.exec_module(imagegen)

PASS = FAIL = 0
OLD_WORK = registry.WORK_DIR


def ok(cond, what: str, extra: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ok   {what}")
    else:
        FAIL += 1
        print(f"  FAIL {what}   {extra}")


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="img-"))
    registry.configure({"work_dir": str(tmp), "extra_roots": [], "access": "full"})

    print("— 工具注册 —")
    for name in ("image_generate", "image_edit"):
        t = registry.REGISTRY.get(name)
        ok(t is not None, f"{name} 已注册", name)
        if t:
            ok(t.group == "image", f"{name} 归 image 组", t.group)
            ok(t.mode == "exec", f"{name} 是 exec 档", t.mode)

    print("— 命令行拼装 —")
    argv = imagegen._build_argv("一只猫", "", "", 768, 1360, 6, 1.0, -1, "", 1.0)
    ok("--prompt" in argv and argv[argv.index("--prompt") + 1] == "一只猫", "提示词落 -p")
    ok("--width" in argv and argv[argv.index("--width") + 1] == "768", "宽落下")
    ok("--height" in argv and argv[argv.index("--height") + 1] == "1360", "高落下")
    ok("--steps" in argv, "步数落下")
    ok("--cfg" in argv, "CFG 落下")
    ok("--seed" in argv, "种子落下")
    ok("--negative" not in argv, "空负向不传")
    ok("--init-image" not in argv, "文生图不传参考图")
    ok("--lora" not in argv, "空 LoRA 不传目录标签")

    ref = tmp / "ref.png"
    ref.write_bytes(b"x")
    argv = imagegen._build_argv("改成雨天", "模糊", str(ref), 0, 0, 8, 1.0, 42,
                                "cat", 0.8)
    ok(argv[argv.index("--init-image") + 1] == str(ref), "参考图落 -i")
    ok(argv[argv.index("--negative") + 1] == "模糊", "负向落下")
    ok(argv[argv.index("--seed") + 1] == "42", "固定种子落下")
    ok(argv[argv.index("--lora") + 1] == "cat", "LoRA 名落下")
    ok(argv[argv.index("--lora-weight") + 1] == "0.8", "LoRA 权重落下")
    ok("--width" not in argv and "--height" not in argv, "尺寸给 0 时不传（用引擎默认）")

    print("— 产物路径解析 —")
    out = "采样中…\nOUTPUT: D:\\AI-Models\\sd-shell\\outputs\\h3-image\\a.png\n"
    ok(imagegen._pick_output(out) == r"D:\AI-Models\sd-shell\outputs\h3-image\a.png",
       "末段 OUTPUT 行取得到", imagegen._pick_output(out))
    ok(imagegen._pick_output("没有产物行") == "", "找不到返回空串")

    print("— 闸门拦截（不起进程）—")
    ok("不能为空" in imagegen.image_generate("   "), "空提示词被拦")
    ok("不存在" in imagegen.image_edit(str(tmp / "没有.png"), "改一下"), "参考图不存在被拦")
    try:
        imagegen.image_edit("D:\\Windows\\not-exist.png", "改")
        ok(False, "越界路径应被闸门拦")
    except PermissionError:
        ok(True, "越界路径抛闸门错误")
    except Exception as e:  # noqa: BLE001
        ok(False, "越界抛的是闸门错误", f"{type(e).__name__}: {e}")

    print("— 链路不在位降级（sd-shell 缺失返回人话，不起进程）—")
    orig_py, orig_cli = imagegen.SD_PY, imagegen.SD_CLI
    imagegen.SD_PY = tmp / "no" / "py.exe"
    imagegen.SD_CLI = tmp / "no" / "cli.py"
    try:
        msg = imagegen.image_generate("一只猫")
        ok("链路不在位" in msg, "sd-shell 缺失返回人话", msg[:60])
    finally:
        imagegen.SD_PY, imagegen.SD_CLI = orig_py, orig_cli

    print("— 成功路径：桩掉起进程，产物附上 —")
    prod = tmp / "made.png"
    prod.write_bytes(b"\x89PNG\r\n\x1a\n")
    orig_run = imagegen._run_cli
    imagegen._run_cli = lambda argv, timeout: (0, f"OUTPUT: {prod}")
    try:
        msg = imagegen.image_generate("一只猫")
        ok("完成" in msg and str(prod) in msg, "成功回产物路径", msg)
        ok("attach:att://" in msg, "产物附给模型看了", msg)
    finally:
        imagegen._run_cli = orig_run

    print("— 失败路径：退出码非 0 回尾部日志 —")
    imagegen._run_cli = lambda argv, timeout: (1, "ERR: 引擎退出码 1\nsome error")
    try:
        msg = imagegen.image_generate("一只猫")
        ok("失败" in msg and "some error" in msg, "失败带回尾部日志", msg)
    finally:
        imagegen._run_cli = orig_run

    registry.WORK_DIR = OLD_WORK
    print(f"\n{PASS} 过 / {FAIL} 挂")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
