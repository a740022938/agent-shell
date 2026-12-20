"""看门狗：拦的是「参数一直在换、路一直没换」的死循环。

handoff 管的是「同一组参数撞同一堵墙」——按 工具名+参数 计数，HARD_AT=3 硬停。
那个账有个漏洞：**参数一变就清零**。

真机上就是这么绕过去的：clean 失败四次，每次换个编号、换个路径写法，
每次都被算成「第一次」，HARD_AT 永远够不着，20 步全烧在原地，
中间一句正经话都没说，最后停在「已达步数上限」。

这里补的是上面一层：不看参数，只看「这个工具这一轮失败过几次」。
到 TOOL_LIMIT 就**不再执行**，把话说死；拦到 BLOCK_LIMIT 次交回 agent
收工（复用现成的 _wall_stop，界面上那句「停在这里」它已经有了）。

只做这一件事，不做语义判断：挡路的永远是次数，不是猜测。
判「这次错得有没有道理」是 handoff 的活，两层各管一段。
"""

# 同一个工具累计失败到这个数（参数怎么变都算）：不再执行
TOOL_LIMIT = 4

# 拦到这么多次就收工，别让它换个工具接着绕
BLOCK_LIMIT = 2


class Watchdog:
    """一轮任务一个，run() 开头 reset。"""

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.fails = {}        # 工具名 → 连续失败次数（成功即清零）
        self.blocks = 0        # 这一轮已经拦了几次

    def seed(self, fails: dict) -> None:
        """从断点恢复：_fails 是 {工具名|参数: 次数}，折成 {工具名: 最大次数}。

        取最大而不是求和：不同参数本来就是不同的尝试，求和会高估，
        让续跑的第一刀就被自己的旧账拦住。
        """
        for k, n in (fails or {}).items():
            name = str(k).split("|", 1)[0]
            try:
                n = int(n)
            except (TypeError, ValueError):
                continue
            if n > self.fails.get(name, 0):
                self.fails[name] = n

    def allow(self, name: str) -> dict:
        """执行前问一句。ok=False 时 why 直接当工具结果回给模型。

        hard=True 表示该收工了（已经拦到 BLOCK_LIMIT 次），
        由 agent 决定怎么停——这里不碰界面、不碰会话。
        """
        n = self.fails.get(name, 0)
        if n < TOOL_LIMIT:
            return {"ok": True}
        self.blocks += 1
        why = (f"系统拦截：`{name}` 这一轮已经连续失败 {n} 次，"
               f"参数每次都在换、错的是同一类。这个工具现在不许再调——"
               f"换一个工具，或者停下把卡在哪一句说清楚。")
        return {"ok": False, "why": why, "n": n,
                "hard": self.blocks >= BLOCK_LIMIT}

    def feed(self, name: str, ok: bool) -> None:
        """执行完记一笔：成功清零，失败加一。"""
        self.fails[name] = 0 if ok else self.fails.get(name, 0) + 1

    def brief(self) -> str:
        """收工时一句话：这一轮拦过什么。没拦过回空串。"""
        if not self.blocks:
            return ""
        busy = [f"{k}×{v}" for k, v in sorted(self.fails.items()) if v]
        return (f"看门狗拦了 {self.blocks} 次"
                + ("（" + "、".join(busy) + "）" if busy else ""))
