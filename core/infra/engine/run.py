"""按清单 + 参数页把一台引擎起在前台——启动器只当壳。

以前 `launchers/*.bat` 把 `-m … -ngl 99 -ctk q4_0 …` 整套写死：参数页里改完，
实际起的还是另一套，两份真相。收成两行之后命令行一律由 manifest +
`engines/<name>/params.json` 拼——和引擎卡片点「启动」走的是同一条
`EngineProcess.command()`，所以页面上调什么，起的就是什么。

用法：
    python -X utf8 -m core.infra.engine.run llama-server            # 前台起
    python -X utf8 -m core.infra.engine.run llama-server --print    # 只打命令行
"""

from __future__ import annotations

import subprocess
import sys

from core.infra import config
from core.infra.engine import registry
from core.infra.engine.manager import EngineManager
from core.infra.engine.runtime import EngineProcess


def build(name: str, manager=None, reg=None):
    """这台引擎此刻该跑的 argv（`cmd` 为 None = 拼不出来）。返回 (engine, cmd)。"""
    reg = reg or registry.load()
    if name not in reg.names():
        raise KeyError(f"清单里没有这台引擎：{name}（只有 {', '.join(reg.names())}）")
    engine = reg.get(name)
    proc = EngineProcess(engine, manager or EngineManager(), timeout=0.1)
    return engine, proc.command()


def _no_model_hint(engine, cmd) -> str:
    """清单要 `-m`、拼出来的命令行里却没有：起起来是空壳，先把话说在前头。"""
    mf = engine.manifest
    want = [p for p in (mf.params or ()) if p.type == "model" and (p.key or "") == "model"]
    if not want:
        return ""
    if (want[0].arg or "-m") in cmd:
        return ""
    return (f"{mf.label or engine.name}：命令行里没有 -m，起来也是空壳——"
            "先在参数页选一个模型（或者把 .gguf 放进模型目录再点启动）。")


def main(argv=None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0].startswith("-"):
        print(__doc__.strip())
        return 2
    name = args[0]
    try:
        engine, cmd = build(name)
    except KeyError as exc:
        print(str(exc))
        return 2
    if not cmd:
        print(f"{engine.name}：拼不出命令行——这一版没装全（激活指针与 exe 都不在），"
              "去引擎卡片装一版再起。")
        return 3
    if "--print" in args[1:]:
        print(" ".join(cmd))
        return 0
    hint = _no_model_hint(engine, cmd)
    if hint:
        print(hint)
        return 4
    where = str(getattr(engine.manifest, "cwd", "") or config.ROOT)
    print(f"[run] {engine.name}: {' '.join(cmd)}", flush=True)
    try:
        return subprocess.call(cmd, cwd=where)
    except FileNotFoundError as exc:
        print(f"{engine.name}：exe 起不来（{exc}）")
        return 5


if __name__ == "__main__":
    sys.exit(main())
