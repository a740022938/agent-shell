"""这一刀有没有往前走？没走就当场说一句，别让它照着原样再剁一刀。

撞墙那两套（handoff 贴换手指令、watchdog 到次数就拦）管的都是**报错**。
真机上最费时间的却不是报错，是**看起来成功、其实原地踏步**：

  · 同一个坐标连点两次，第二次结果一模一样，它以为"再确认一下"；
  · 连着 screen_shot / ui_tree / ui_read 看四五次，一次手都没动；
  · 同一个动作换个参数写法重来，账上每次都算"新的尝试"；
  · `run_shell` 里连着跑 `dir` / `Get-ChildItem -Recurse` / `type`，一次也没改东西。

这几种浪费在真机对照里很显眼：同一句桌面活，好的时候 4 刀，差的时候 10 刀，
多出来的全是"再看一眼"。所以这里只做一件事：**从结果里认出"没推进"，就地提醒**。

四条判据，都只看事实不看语义：
  1. **光看不练**：连着 READ_TOOLS 里的看类工具 ≥ 3 刀，提醒一次（到 6 刀再提醒一次）；
  2. **原样重来**：同一个动作、同一组参数，连着第二刀——提醒；第三刀起交给 watchdog；
  3. **结果一字不差**：这一刀的输出和上一刀前 400 字完全相同（够长才算），提醒。
  4. **只读命令扫盘**：`run_shell` 连着跑只读命令（dir / type / findstr 这类）——
     这条最容易漏：`run_shell` 在"动手"一侧，那条"光看不练"的账根本轮不到它，
     可它跑一百遍 `dir` 也一个字都没改。连着 3 条提醒，到 5 条起节流
     （每两条拦一条，不是断头：只读任务本来就得用 shell，拦死就没路了）。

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

# 「只读命令」：run_shell 里那些只看不改的首词（小写，去 .exe）。
# 保守白名单——判不准就当成"不是只读"，宁可不数，也不误伤真干活的命令。
SHELL_READ_HEADS = (
    "dir", "ls", "gci", "get-childitem", "tree", "type", "cat", "gc", "get-content",
    "findstr", "select-string", "sls", "where", "which", "pwd", "get-location", "cd",
    "get-item", "gi", "test-path", "get-process", "gps", "get-command", "gcm",
    "get-date", "get-help", "get-service", "gsv", "get-childitem", "systeminfo",
    "whoami", "hostname", "ver", "vol", "echo", "measure-object", "select-object",
    "sort-object", "group-object", "format-table", "ft", "fl", "format-list",
)

# 出现这些就当"会改东西"，不算只读（宁可少拦，不可拦错）
SHELL_WRITE_WORDS = (
    ">", "out-file", "set-content", "add-content", "new-item", "remove-item",
    "rename-item", "move-item", "copy-item", "clear-content", "clear-",
    "export-csv", "tee-object", "start-process", "stop-process", "restart-",
    "invoke-", "iex", "del ", "erase ", "rm ", "rmdir", "mkdir", "move ",
    "copy ", "xcopy", "robocopy", "git ", "pip ", "npm ", "python", "node",
    "ffmpeg", "curl", "wget", "taskkill", "reg ", "sc ", "shutdown", "stop ",
    "start ",
)

SHELL_READ_AT = 3      # 连着第几条只读命令开始提醒
HARD_SHELL = 5         # 连着第几条起节流（每两条拦一条）


def _head_of(part: str) -> str:
    """一段命令的第一个"真词"：跳过 `&`、引号、`.\\`、路径，留下可执行名。

    `& "C:\\Windows\\System32\\findstr.exe" foo` 这种写法真机上很常见——
    首词光按空格切会切到 `&`，白名单永远匹配不上，等于守卫被人绕开了还看不出来。
    """
    for tok in part.replace('"', " ").replace("'", " ").split():
        name = tok.strip("&\\").replace("/", "\\").split("\\")[-1].lower()
        if name.endswith(".exe"):
            name = name[:-4]
        if name and name != ".":
            return name
    return ""


def readonly_cmd(cmd) -> bool:
    """这条 shell 命令是不是"只看不改"。

    只看首词 + 有没有写关键字，不解析语法：判断错方向代价不一样——
    把"会改东西"当成只读，就会拦住真活儿；把只读当成会改东西，只是少省几刀。
    所以这里一律往"不是只读"那边倒（白名单之外、含写关键字一律不算）。
    """
    text = str(cmd or "").strip()
    if not text:
        return False
    low = text.lower()
    if any(w in low for w in SHELL_WRITE_WORDS):
        return False
    if _head_of(low) not in SHELL_READ_HEADS:
        return False
    # 一条命令里串了好几段：每段的头都得不带写意（`dir x; type y` 这种其实都是看）
    for part in low.replace("|", ";").replace("&&", ";").split(";"):
        if not part.strip():
            continue
        if _head_of(part) not in SHELL_READ_HEADS:
            return False
    return True


# run_python 代码里出现这些标记，就当成"会改东西"，不算只读探查。
# 判不准一律往"不是只读"倒：误拦真活儿代价大，少省几刀代价小。
PY_WRITE_MARKS = (
    "open(", "with open", ".write(", ".writelines(", "os.remove", "os.unlink",
    "os.rmdir", "os.rename", "os.replace", "shutil", "os.makedirs", "os.mkdir",
    ".unlink(", "rmtree", ".save(", "json.dump", ".to_csv", ".to_excel",
    "pickle.dump", "np.save", "savefig", "imwrite", "image.save", "os.chmod",
)


def readonly_py(args: dict) -> bool:
    """这段 Python 是不是纯只读探查（打印 / 计算 / 读数据结构，不碰文件系统）。

    只看 code 里的写盘标记；跑 .py 文件（file 参数）读不到内容，保守算"不是只读"，
    不猜脚本里头写了什么。
    """
    args = args or {}
    code = str(args.get("code") or "").strip()
    if not code:
        return False                      # 给的是 file：不判只读
    low = code.lower()
    return not any(m in low for m in PY_WRITE_MARKS)


def _exec_readonly(name: str, args: dict) -> bool:
    """执行侧（shell / python）这一刀是不是"只看不改"。"""
    if name == "run_shell":
        return readonly_cmd((args or {}).get("command"))
    if name == "run_python":
        return readonly_py(args)
    return False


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
        self.shell_reads = 0       # 连着跑了几条只读命令（dir / type / findstr）
        self.shell_blocks = 0      # 只读命令被节流了几次

    # ---------- 执行前问一句 ----------

    def allow(self, name: str, args: dict) -> dict:
        """这一刀要不要执行。ok=False 时 why 直接当工具结果回给模型。

        只管一件事：连着看了 HARD_READ 刀还在看，就不再给看的机会。
        提示是软话，小模型当没看见；拦下来它只能动手、或者收工把结论说清楚。
        """
        # 只读命令扫盘：到线就节流，不是断头——只读任务本来就得用 shell，拦死就没路了。
        # 拦一次把账退一格：下一条同类命令能过，之后每两条拦一条。
        if name in ("run_shell", "run_python") and _exec_readonly(name, args):
            if self.shell_reads >= HARD_SHELL:
                self.shell_blocks += 1
                n = self.shell_reads
                self.shell_reads = HARD_SHELL - 1
                return {"ok": False, "n": n, "kind": "shell", "why":
                        f"系统拦截：这一轮已经连着跑了 {n} 条只读命令 / 探查脚本"
                        "（dir / type / findstr 这类，或只打印结果的 Python 脚本），"
                        "盘面翻了一堆，一个结论都没落地。这一条先不放行——"
                        "下一条同类命令会过，但之后每两条拦一条，直到你真动手改东西。"
                        "\n更要紧的是换路：要目录用 list_dir、按名找文件用 find_files、"
                        "在文件里搜词用 grep、要读内容用 read_file——一次给全，"
                        "比一条条 dir 翻快得多，也不用你自己拼输出。"}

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

        # 1.5) 只读命令扫盘：run_shell / run_python 不在"看类"里，这条账得单独记
        if ok and name in ("run_shell", "run_python"):
            if _exec_readonly(name, args):
                self.shell_reads += 1
                if self.shell_reads in (SHELL_READ_AT,) and f"shell{self.shell_reads}" not in self._fired:
                    self._fired.add(f"shell{self.shell_reads}")
                    tips.append(
                        f"系统提示：这一轮已经连着跑了 {self.shell_reads} 条只读命令 / 探查脚本"
                        "（dir / type / findstr 这类，或只打印结果的 Python），"
                        "一次也没改东西。要目录去 list_dir、找文件用 find_files、搜内容用 grep、"
                        "读正文用 read_file——它们一次给全的结构化结果，比一条条翻 shell 输出省事得多。"
                        f"（到 {HARD_SHELL} 条我就开始拦）"
                    )
            else:
                self.shell_reads = 0        # 真跑了会改东西的命令：算往前走了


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

        if ok and name not in ("run_shell", "run_python"):
            self.shell_reads = 0            # 换工具了（尤其换回结构化工具）：扫盘的账清了

        # 动手成功就清账：往前走了，之前的"看太多"不算数了
        if ok and is_act(name, args):
            self.reads = 0
            self._fired = {k for k in self._fired if k.startswith("same-out")}

        return "\n\n".join(tips)

    def brief(self) -> str:
        """收工一句话：这一轮提醒过几次。没提醒过回空串。"""
        n = len(self._fired)
        if not n and not self.blocks and not self.shell_blocks:
            return ""
        out = f"劝回来 {n} 次"
        if self.blocks:
            out += f"、关掉看的路 {self.blocks} 次"
        if self.shell_blocks:
            out += f"、只读命令节流 {self.shell_blocks} 次"
        return out
