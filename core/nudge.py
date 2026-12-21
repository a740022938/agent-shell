"""这一刀有没有往前走？没走就当场说一句，别让它照着原样再剁一刀。

撞墙那两套（handoff 贴换手指令、watchdog 到次数就拦）管的都是**报错**。
真机上最费时间的却不是报错，是**看起来成功、其实原地踏步**：

  · 同一个坐标连点两次，第二次结果一模一样，它以为"再确认一下"；
  · 连着 screen_shot / ui_tree / ui_read 看四五次，一次手都没动；
  · 同一个动作换个参数写法重来，账上每次都算"新的尝试"。

这几种浪费在真机对照里很显眼：同一句桌面活，好的时候 4 刀，差的时候 10 刀，
多出来的全是"再看一眼"。所以这里只做一件事：**从结果里认出"没推进"，就地提醒**。

三条判据，都只看事实不看语义：
  1. **光看不练**：连着 READ_TOOLS 里的看类工具 ≥ 3 刀，提醒一次（到 6 刀再提醒一次）；
  2. **原样重来**：同一个动作、同一组参数，连着第二刀——提醒；第三刀起交给 watchdog；
  3. **结果一字不差**：这一刀的输出和上一刀前 400 字完全相同（够长才算），提醒。

提醒只贴一次，不刷屏：动手（写类 / 执行类）成功一次，账就清零。
不判对错、不代它决定——换不换路还是模型自己的事，这里只把"你没往前走"摆到它眼前。
"""
import hashlib
import json

# 「看」类工具：只读界面、不动手。连着看太多次就是在原地绕。
READ_TOOLS = (
    "screen_shot", "list_windows", "ui_tree", "ui_read", "ui_value",
    "read_clipboard", "uia",
)

# 「动手」类工具：同一组参数连做两次，多半是没看清结果就重来。
ACT_TOOLS = (
    "desk_step", "click_text", "mouse_act", "key_input",
    "ui_click", "ui_type", "write_clipboard", "flow_run",
)

# 这些动作天然要重复（滚一屏、等一等），不算原地踏步
EXEMPT_ACT = ("scroll", "wait", "down", "up")

# 连着看几刀提醒一次（第二次提醒的点）
READ_AT = (3, 6)

# 连着看到这个数就不许再看了——提醒是软话，小模型经常当没看见
# （真机实测：提醒了三次，它照样连着看了六刀）。所以到线就拦，让它只能动手或收工。
HARD_READ = 4
FREE_STEPS = ("update_plan",)   # 纯记账的工具：不该和"动手"抢步数预算
TAIL = 2            # 只剩这么多步时进入"尾程"：看与自证让路，步数留给收尾

# 输出短于这个长度就不比"一字不差"——太短的字符串撞车是常事
MIN_SAME = 20


def _act_of(name: str, args: dict) -> str:
    """这个动作的名字（desk_step 的 action 在参数里）。"""
    if name == "desk_step":
        return str((args or {}).get("action") or "").lower()
    return ""


def is_read(name: str, args: dict = None) -> bool:
    """这一刀是不是"只看不动"。"""
    args = args or {}
    if name in READ_TOOLS:
        return True
    if name == "desk_step":
        return _act_of(name, args) in ("shot", "wait", "")
    return False


def is_act(name: str, args: dict = None) -> bool:
    """这一刀是不是"真动手"（排除滚屏、等待这种天然重复的）。"""
    args = args or {}
    if name not in ACT_TOOLS:
        return False
    return _act_of(name, args) not in EXEMPT_ACT


def signature(name: str, args: dict) -> str:
    """动作签名：工具名 + 排好序的参数。参数写法不同就是不同签名。"""
    try:
        body = json.dumps(args or {}, ensure_ascii=False, sort_keys=True)
    except (TypeError, ValueError):
        body = str(args)
    return f"{name}|{body}"


def free_turn(names) -> bool:
    """这一刀是不是"只在记账"——全是 update_plan 这种不动手的工具。

    run() 据此把步数预算还回去：记账写给人看，一步活都没干，
    凭什么占掉一步。真机上它一轮能记四笔账，四步预算就这么没了，
    最后"活干对了、话没说完"。
    """
    got = {str(x) for x in (names or [])}
    return bool(got) and got <= set(FREE_STEPS)


def tail_note(left) -> str:
    """这一刀是不是已经很接近上限了。是就在回执尾巴上催一句收尾。

    真机伏笔：一轮活干完了，它还拿 `update_plan` 记账、截图、`ctrl+a→ctrl+c→read_clipboard`
    再核一遍，最后一步刚好停在核验上——**活是对的，答案没来得及说**。
    步数是硬预算，模型不会自己算还剩几步，得有人告诉它。
    """
    if left is None:
        return ""
    try:
        left = int(left)
    except Exception:                             # noqa: BLE001
        return ""
    if left > TAIL:
        return ""
    if left <= 1:
        return ("\n\n⏳ 只剩最后 1 步：**现在就直接给结论**，别再调工具——"
                "这一步之后这一轮就结束了，没说完的等于没说。")
    return (f"\n\n⏳ 只剩 {left} 步：够收尾了。要交的东西现在交（写文件/改文件），"
            "别再为了确认去截图、读界面或翻剪贴板。")


def budget_block(left, name, args=None) -> str:
    """尾程里挡掉"看"这一类的调用，返回拦截文案；不该挡就回空串。

    只挡看类，不挡动手：剩下两步时写文件、跑命令照样是正事，
    而再截一张图、再读一遍界面，几乎一定是自证——那就是白扔一步。
    """
    if left is None:
        return ""
    try:
        left = int(left)
    except Exception:                             # noqa: BLE001
        return ""
    if left > TAIL or left < 1:
        return ""
    if not is_read(name, args):
        return ""
    return (f"只剩 {left} 步，这一刀不看了。你手里已有的回执足够做判断——"
            "现在就动手收尾：要交东西就直接写，别再截图/读界面/翻剪贴板确认。")


class Nudge:
    """一轮任务一个，run() 开头 reset。"""

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.reads = 0             # 连着看了几刀
        self.repeats = 0           # 同一签名连着第几刀
        self.last_sig = ""
        self.last_out = ""
        self._fired = set()        # 已经提醒过的点，动手成功就清空
        self.blocks = 0            # 这一轮硬拦了几次

    # ---------- 执行前问一句 ----------

    def allow(self, name: str, args: dict) -> dict:
        """这一刀要不要执行。ok=False 时 why 直接当工具结果回给模型。

        只管一件事：连着看了 HARD_READ 刀还在看，就不再给看的机会。
        提示是软话，小模型当没看见；拦下来它只能动手、或者收工把结论说清楚。
        """
        if self.reads < HARD_READ or not is_read(name, args):
            return {"ok": True}
        self.blocks += 1
        why = (f"系统拦截：这一轮你已经连着看了 {self.reads} 刀"
               f"（screen_shot / ui_tree / ui_read 这类），一次手都没动。"
               "现在这条看的路关掉了——**动手**（desk_step / click_text / ui_click），"
               "或者直接收工，把看到的情况和卡住的地方说清楚。"
               "要确认输入框里写了什么，用 ui_value 或 read_clipboard 一次就够，"
               "别拿三个看类工具轮着验。")
        return {"ok": False, "why": why, "n": self.reads}

    # ---------- 记账 ----------

    def feed(self, name: str, args: dict, out: str, ok: bool = True) -> str:
        """喂一刀的结果，返回要贴在结果后面的提醒（没有就空串）。"""
        args = args or {}
        out = out or ""
        sig = signature(name, args)
        tips = []

        # 1) 光看不练
        if ok and is_read(name, args):
            self.reads += 1
            if self.reads in READ_AT and f"read{self.reads}" not in self._fired:
                self._fired.add(f"read{self.reads}")
                tools_seen = "screen_shot / ui_tree / list_windows 这类"
                tips.append(
                    f"系统提示：这一轮你已经连着看了 {self.reads} 刀（{tools_seen}），"
                    "一次手都没动。看一眼是为了动手，不是为了再确认一遍——"
                    "现在就动（desk_step / click_text / ui_click），或者直接把结论说给我。"
                    + (f"（看到 {HARD_READ} 刀我就把看的路关掉）" if self.reads < HARD_READ else "")
                )

        # 2) 原样重来：同签名连着第二刀
        if sig == self.last_sig:
            self.repeats += 1
        else:
            self.repeats = 1
            self.last_sig = sig
        if ok and is_act(name, args) and self.repeats == 2 and sig not in self._fired:
            self._fired.add(sig)
            tips.append(
                "系统提示：这一刀和上一刀完全一样（同一个动作、同一组参数）。"
                "如果上一刀的结果不是你想要的，**同一个位置别再点第二次**——"
                "换 click_text 按字点、或先 screen_shot 核对坐标；"
                "如果已经到位了，就别重复，接着做下一步。"
            )

        # 3) 结果一字不差：两刀输出完全相同，等于什么都没发生
        if ok and len(out) >= MIN_SAME and out == self.last_out and "same-out" not in self._fired:
            self._fired.add("same-out")
            tips.append(
                "系统提示：这一刀的输出和上一刀一字不差——画面 / 内容都没变，"
                "说明刚才那一下没有生效。别在原样重试，换个落点或换个工具再来。"
            )
        self.last_out = out

        # 动手成功就清账：往前走了，之前的"看太多"不算数了
        if ok and is_act(name, args):
            self.reads = 0
            self._fired = {k for k in self._fired if k.startswith("same-out")}

        return "\n\n".join(tips)

    def brief(self) -> str:
        """收工一句话：这一轮提醒过几次。没提醒过回空串。"""
        n = len(self._fired)
        if not n and not self.blocks:
            return ""
        out = f"劝回来 {n} 次"
        if self.blocks:
            out += f"、关掉看的路 {self.blocks} 次"
        return out
