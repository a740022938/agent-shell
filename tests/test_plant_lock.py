"""厂房锁：酿酒场景这一轮锁掉文件/命令/代码组，enable_group 也揽不回来。

这一刀的来由：壳把「使用权」开给业务系统（这里就是虚拟酒厂）之后，
应用层角色矩阵再严也没用——只要 AI 手上还有文件写和命令行，它就能绕过接口
直接改数据库、改掉闸口代码。锁要做在工具层，而且是**锁组**：
漏一个工具就等于没锁。它同样不能出现在「挂起待激活」清单里，
否则等于告诉模型「enable_group 就能拿到」。

这里卡五件事：
  1. 认到酿酒车间才上锁，别的场景不锁；
  2. 被锁的组 is_active 为假（哪怕 set_active 里写了它）；
  3. schemas() 里看不到，call() 直接 PermissionError；
  4. 全量下发也照样扣掉，且不进 parked()；
  5. 出了这一轮（set_deny(())）立刻恢复。
"""
import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import presets  # noqa: E402
from core.tools import registry as treg  # noqa: E402
from core.tools.loader import load_builtin  # noqa: E402

load_builtin()

PASS = 0
FAIL = 0


def chk(name: str, cond: bool, extra: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ok  {name}")
    else:
        FAIL += 1
        print(f"  FAIL {name}" + (f"：{extra}" if extra else ""))


def reset() -> None:
    treg.set_deny(())
    treg.set_active(None)


def main() -> int:
    print("— 什么时候上锁 —")
    chk("酿酒场景上锁", presets.lock_for(["虚拟酿酒车间"]) == set(presets.BREWING_LOCK))
    chk("强制档也上锁", presets.lock_for(["指定·虚拟酿酒车间"]) == set(presets.BREWING_LOCK))
    chk("别的场景不锁", presets.lock_for(["文件与文档", "音视频"]) == set())
    chk("没场景不锁", presets.lock_for([]) == set())
    _groups, names = presets.pick("看一眼酿酒车间现在怎么样")
    chk("认酒话就带出这把锁", presets.lock_for(names) == set(presets.BREWING_LOCK), str(names))
    chk("锁里含命令与文件", {"fs", "shell", "code"} <= set(presets.BREWING_LOCK))

    print("— 锁上之后拿不到 —")
    target = next((t for t in treg.REGISTRY.values() if t.group == "fs"), None)
    chk("有个 fs 组工具可验", target is not None)
    reset()
    treg.set_deny({"fs"})
    treg.set_active({"meta", "ask", "plan", "fs"})
    chk("is_active 被扣掉", treg.is_active("fs") is False)
    if target is not None:
        names_now = [s.get("function", s).get("name") for s in treg.schemas()]
        chk("说明书里看不到", target.name not in names_now)
        try:
            treg.call(target.name, {})
            chk("直接调用被拒", False, "居然跑过去了")
        except PermissionError:
            chk("直接调用被拒", True)
    print("— 全量下发也照样扣 —")
    treg.set_active(None)
    chk("全量下 fs 仍关", treg.is_active("fs") is False)
    chk("不算挂起（不诱模型 enable_group）", "fs" not in treg.parked())

    print("— 出了这一轮就放 —")
    reset()
    chk("放锁后 fs 回来", treg.is_active("fs") is True)

    print(f"\n{PASS} 通过 / {FAIL} 失败")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
