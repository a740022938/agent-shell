"""切本地底座：起、停、换档，一条命令。

    python scripts\\switch_profile.py              看现在什么状态、有哪些档位
    python scripts\\switch_profile.py Qwen3-8B     换到这一档（会先停旧的）
    python scripts\\switch_profile.py --stop       只停不换

换档会真的杀掉现在的 llama-server，等新模型加载到 /health 返 200 才算成。
8B 二十来秒，35B 三到五分钟——中间别急着发消息，会连不上。
"""
import sys
import time

sys.path.insert(0, ".")

from core import config, llamasrv                              # noqa: E402


def show(cfg):
    pf = llamasrv.profiles(cfg)
    st = llamasrv.status(cfg)
    print(f"服务：{'在跑' if st['up'] else '没就绪'}  端口 {st['port']}  "
          f"进程 {st['procs'] or '无'}")
    if st["model"]:
        print(f"  服务端报的模型：{st['model']}")
        print(f"  窗口 {st['ctx']}  看图 {'能' if st['vision'] else '不能'}")
    if st["error"]:
        print(f"  说明：{st['error']}")
    print("档位：")
    for k, v in pf.items():
        mark = " ←" if v.get("model") == st["model"] else ""
        print(f"  {k:<12} {v.get('note', '')}{mark}")
    return st


def main() -> int:
    cfg = config.load()
    arg = (sys.argv[1] if len(sys.argv) > 1 else "").strip()

    if arg in ("--stop", "-s"):
        r = llamasrv.stop(cfg)
        print(("已停。" if r["ok"] else "没停干净。") + r.get("detail", ""))
        return 0 if r["ok"] else 1

    if not arg:
        show(cfg)
        return 0

    print(f"→ 换成 {arg}（先停旧的，再等新模型真就绪）")
    t0 = time.time()

    def prog(s):
        print(f"  [{time.time() - t0:5.0f}s] {s}", flush=True)

    r = llamasrv.switch(cfg, arg, on_progress=prog)
    print()
    if not r["ok"]:
        print("失败：" + r.get("detail", ""))
        return 1
    config.save(cfg)
    print(f"成功：{r['detail']}  窗口 {r['ctx']}  看图 {'能' if r['vision'] else '不能'}")
    print("配置已存盘。界面要重开一次才会套上新模型名（内核直接读配置的话不用）。")
    show(cfg)
    return 0


if __name__ == "__main__":
    sys.exit(main())
