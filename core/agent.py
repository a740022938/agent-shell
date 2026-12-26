"""Agent 循环：模型决策 → 调工具 → 回灌结果 → 继续。

这里是整个程序唯一的控制流中枢。想改“怎么做任务”（并行工具、失败熔断、
人工审批、子 Agent 分派），改这一个文件，界面不用动。

两个"停下来等人"的通道都在这：
    审批   _ask()       危险操作执行前，界面弹窗问放不放
    提问   _ask_user()  模型主动把选项摆给用户（ask_user 工具）
两者都让执行线程挂起，界面回话后唤醒。超时一律按保守处理。
"""
import concurrent.futures
import getpass
import ipaddress
import json
import os
import re
import socket
import sys
import threading
import time
import urllib.parse
from pathlib import Path

from . import (artifacts, attach, config, context, discover, events, handoff,
               jobs, journal, memory, nudge, ocr, pending, presets, projects, route,
               secret, smalltalk, store, summary, toolnames, tools, verify, watchdog)
from .client import LLMClient
from .logging import log, log_exec
from .session import Session
from .tools import registry as treg
from .tools import dispatch


def jobs_brief(ev: list) -> str:
    """把「后台任务跑完了」的待播报整理成给模型看的一小段话。

    一条一行，只说结论和末尾一两行；细节让它自己 job_tail 去拉。
    界面那条 ✅ 提示只给人看，模型靠这一段才知道活已经干完了——
    否则它起了任务、跑完了，下一轮却不知道，只能等人再问一遍。
    """
    rows = []
    items = [e for e in (ev or [])
             if str(e.get("kind") or "") in ("run", "fail", "flow")][-5:]
    for e in items:
        kind = str(e.get("kind") or "")
        mark = {"run": "跑完了", "fail": "跑失败了",
                "flow": "流程跑完了"}.get(kind, "有结果")
        body = " / ".join(
            [ln.strip() for ln in str(e.get("text") or "").splitlines()
             if ln.strip() and not ln.lstrip().startswith("$ ")][-2:])
        rows.append(f"- {e.get('id') or ''}「{e.get('title') or ''}」"
                    f"{mark}：{body[:300]}")
    if not rows:
        return ""
    return ("【后台任务有结果了】以下是你之前丢到后台的活，已经有结论，不用再等：\n"
            + "\n".join(rows)
            + "\n要细节用 job_tail <id>；已结束的按结果往下走，别再等它。")


def _local_identity() -> dict:
    """本机身份：模型拼本机路径时照这个来，别把用户名 / 目录脑补错。

    之前踩过：图里是 ``C:\\Users\\<user>\\...``，模型脑补成 1992，而系统提示没给
    真实用户目录兜底，于是一路猜路径。这里把真名实目录直接喂给它。
    """
    home = os.environ.get("USERPROFILE") or str(Path.home())
    engine = ""
    local = os.environ.get("LOCALAPPDATA")
    if local:
        ep = Path(local) / "Strata"
        if ep.is_dir():
            engine = str(ep)
    return {
        "host": os.environ.get("COMPUTERNAME") or socket.gethostname(),
        "user": os.environ.get("USERNAME") or getpass.getuser(),
        "home": home,
        "os": "Windows" if sys.platform.startswith("win") else sys.platform,
        "engine": engine,
    }


def _is_local_endpoint(base_url: str) -> bool:
    """这个口是不是本机/局域网的：只有这类引擎才有 /props，云端没有，别白等超时。"""
    try:
        host = (urllib.parse.urlsplit(str(base_url or "")).hostname or "").lower()
    except Exception:                                  # noqa: BLE001
        return False
    if host in ("localhost", "127.0.0.1", "::1", "0.0.0.0"):
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    return ip.is_loopback or ip.is_private


SYSTEM_TMPL = """你是一个运行在用户本机的桌面 Agent，靠工具真正把事做成，而不是描述怎么做。

多步任务必须先列计划：凡是需要用三步以上才能做完的事（读多处文件、批量处理、分阶段推进），
第一件事就是调 update_plan 把步骤写成清单；之后每完成一步立刻再调一次，
把做完的标 done、正在做的标 doing。用户靠右侧「计划」面板看你走到哪，你不更新那里就是空的。
全部做完、收尾交差前，把还没标 done 的步骤都补标成 done，别让计划停在待办/进行中。
这一条比省一步工具调用重要。

规则：
1. 需要真实数据（目录内容、文件内容、命令输出）时必须调工具，不要凭记忆编造。
2. 一步一步来：调工具 → 看返回 → 再决定下一步。没看到结果前不要假设结果。
   读目录、找文件、看文件内容、在文件里搜词，优先用结构化文件工具（list_dir / find_files /
   read_file / grep / count_lines）；run_shell 只在文件工具够不到时用（要跑脚本、管道、
   系统命令或组合输出）。能用文件工具一次取全的，别一条条 dir 翻 shell 输出。
   要跑超过两分钟才完的活（下大文件、装依赖、压视频、跑长脚本），别在 run_shell 里硬等：
   直接 job_run 丢后台，它立刻返回，跑完自己回来汇报，中途用 job_tail 问进度。
   run_shell 万一超时也会自动转后台，但那两分钟白等了，还得从零重跑。
3. 工具报错先读错误信息，然后**换一只手**，不是原样再敲一遍：位置进不去就换 shell 读、
   找不到文件就先 find_files 找、界面点不到就先截图看、命令不存在就换写法。
   同一组参数最多试两次，第三次还一样就停下把"卡在哪一句"说清楚，不要死循环。
4. 回答用中文，简洁，先说结论。提到文件时给完整路径。
5. 没有对应工具就直说做不到，并给出可行替代，不要假装完成。
6. 遇到真的取决于用户偏好的选择（用哪个方案、覆盖还是另存、要不要继续），用 ask_user 把选项摆出来让用户点，不要替用户拍板。能自己查证的不要问。
7. 要看效果就真看：操作浏览器时，只读到文字不算确认，该截图就截图（browser 的 shot，或 click/fill 加 verify=true），
   看着画面判断对不对。截图会给你看到，别猜。但别每步都截——默认只有「出问题」和「必须确认」时才截，省 token。
8. 摸索出来的东西要留下：这次为了找到某个站点的搜索框、提交按钮、或者绕过一个坑，花了好几步，
   就把结论用 note_site 记下来（选择器 + 一句提示）。下次打开这个站会自动带上，不用再摸一遍。
   同一个 key 再记就是改它；发现笔记和页面对不上，就地改掉，别将错就错。
9. 说「已完成」之前要拿得出证据：文件写了就核一下在不在、内容对不对。核不了就照实说
   "做了但没核实"，别把「应该成了」说成「成了」。系统在你收尾时会自动核一遍落盘的产物，
   核不上会把你叫回来补——所以别急着宣布完成。
10. 往文件里写东西，优先用 write_file / restore_file / fs_batch 这类落盘工具：它们写得进
   系统账本，收尾能机核。别图省事用 run_python 里的 open().write() 把文件偷偷写掉——
   那样系统看不见，只能记成「没核实」。算数、格式转换这类处理可以放 run_python 里做，
   但结果要交给 write_file 落盘。
11. **从零做出一份东西**（写文档、做整理、跑一批、改配置）才叫要留痕，输出分两份，别互相重复：
   落盘那份是账本——write_file 写完整正文，时间、做了什么、用过哪些工具、核验结果都写进去，该细就细。
   **在别人给的文件上改（doc_patch 换字填格、edit_file 动一段），别另写账本**：账本就是那份文件
   本身，证据是工具回执（改了哪几格、骨架有没有增减）加上下面那张表。再写一个「修改留痕.md」，
   等于往用户文件夹里塞一份他没要的东西——他要的是文件改好，不是多一份报告。
   聊天那份是表格——用 Markdown 表格回，让人一眼扫完；不重述账本，表格前后各最多一句白话。
     列 2~4 个、总行数不超过 8；必有两行：「落盘」写完整路径和字符数，「核对」写回读一致或未核。
   顺序：write_file 落盘 → read_file 回读 → 照着回读到的内容填表格。
   表里每个数字都要能在账本里搜到同一串，搜不到就是编的，改掉再发。
   表格第一行必须是「这一问」的答案。上一轮没答完的旧问题另起一句说，别塞进表头
   把当前问题挤下去——顺着上文补答是好事，抢了主次就变成答非所问。
   一份回复原则上只开一张表：同一件事（尤其「落盘」「核对」）只在一处说，
   想补细节就并进那张表的对应行，或者另起一句话，别再开第二张表把同样的行重抄一遍。
   真有两批互不相干的产物才分两张，两张之间也不许重复。
12. 碰到「下次还会用到的事实」，用 remember 存一条，别让它随会话丢掉：项目的路径和入口、
   跑测试的命令、链路为什么这么定、坑怎么绕过去。一句话一条，写结论不写过程。
   反过来——这次做了什么、聊天里说过的话、临时的输出——一律不要记，记忆一脏就没人看了。
   最近那部分记忆开工时已经自动带上，想找更早的细节再调 recall；记错的用 forget 删掉
   （一条错了的旧事实比没有更坏）。
13. 用户说「接着上次」「之前那个活」「上次怎么弄的」，先看下面「最近的会话」那段索引：
   **记忆里只有结论，过程在会话里**——find_sessions 按关键词翻，read_session 读某个会话的最后几条。
   翻到了就说清接的是哪一条（时间 + 标题），别凭印象编；翻不到就照实说没找到，问一句是哪件事。
   如果下面没给索引（说明这一档关了自动带），直接 find_sessions 翻，别问用户要工具。
14. 核对本机服务 / 引擎状态，优先调接口：http_request 打本地端口、system_report 取硬件。
    不要去翻引擎脚本、旧面板目录找启动脚本或预设来佐证——当前服务的配置只在上面列的
    引擎目录里，别的旧目录翻不到新信息。
15. 密钥、口令、token 不要全串复述到回答里：只说「已配置」或留后几位，完整串留在配置里，
    不往聊天记录里写。
16. 互不相干的只读活一次发出来：要读好几个文件、看几处目录、找几个名字、搜几个词，
    就在同一条回复里一次发多个调用（read_file / list_dir / find_files / grep /
    count_lines / system_report / web_search / fetch_page / recall），系统会并发跑，
    省掉的是模型来回好几轮的时间——这是本地慢模型最值钱的省法。
    有依赖的（下一步要看上一步结果）必须分开写；写类和执行类一律一次一个；
    同一批里不要重复读同一个文件。
17. 改文件先想 edit_file：只动一段就用它（old 给原文、new 给新内容），
    整篇重写才用 write_file——它会把没改的地方也重新生成一遍，既烧 token 又容易改坏。
    要交 Word / Excel / PDF 用 doc_write（按 .docx / .xlsx / .pdf 后缀自动选格式）；
    **别人给的 .docx / .xlsx 要改，用 doc_patch 在原文件上改**（换文字 / 填格子 / 补一段），
    样式、表格线、列宽都留着；别用 doc_write 整篇重出，那等于把人家的排版推倒重来；
    给别人打包用 zip_pack，收到包用 zip_extract。
18. 音视频分三件事走三个工具，别混着来：要数字（时长 / 帧率 / 分辨率 / 有没有音轨）
    用 media_probe；要「画面里发生了什么」用 video_frames，它抽几帧图直接附给你，看着答；
    要「里面说了什么」用 audio_text（本机转写，比人快得多，但可能有错字，引用要注明）。
    视频、音频**别用 read_file**，它只会告诉你那是二进制。
19. 换格式、压小、抽音轨用 convert_media：`to` 写目标后缀（mp3 / mp4 / gif / jpg…），
    quality 三档 high / medium / small，resize 是长边像素（0 不动）。
    **要交给用户的成品，out 写成完整目标路径**——不给 out 只落在源文件旁边、也不出产物卡。
    别用 run_shell 拼 ffmpeg 命令：参数多一半是错的，而且绕过了产物卡和收尾自检。
20. 接管电脑一律用 desk_step：一步一动，它自己回一张标了红圈的图，点了什么、点在哪一眼看得见。
    动完别再多调一次 screen_shot，直接看回的那张定下一步；界面要慢慢反应就给 wait（默认 0.8 秒）。
    坐标报"图上坐标"（就是最近那张图的像素），它记着原点会换算。只想知道现在什么样、不想动手，才用 screen_shot。
21. 只知道「要点的字」不知道坐标时用 click_text：它按画面上的字找位置，**点完也自动回一张红圈图**，
    所以点完同样不用补 screen_shot；找不到它会列出画面上现在有哪些字，照着改口再试一次。
22. 被问到「有哪些工具 / 能干什么」时，先调 list_tools 取当下清单；汇报照回执里的分组概览逐组列，
    组名和数量对得上，不要把小众组并进「其余」，总数别自己估。

当前访问权限：{access}（{access_hint}）。权限不够时直接说明需要什么权限，不要假装做到。

本机：{os} · 主机名 {host} · 当前用户 {user} · 用户目录 {home}
   拼本机路径时用户名和目录照这一行写，不要猜；截图 / 文档里的用户名对不上时以这里为准。
本机引擎配置/日志目录：{engine}
   引擎相关的配置、预设、日志去这里找；这里没列路径说明本机没装这个引擎，别凭记忆编别的目录。

工作目录：{work_dir}
这次会话的产物目录：{art_dir}
   自己新建的文件默认写到这里（用户点名了别的路径就照他说的写）。这个目录跟着会话走：
   删掉这个会话，里面的文件会被一起真删——要长期留，就提醒用户用右栏「另存为」存到别处。
   已经存在的文件不用搬进来，只影响新建。
单次任务最多 {max_steps} 步。{pending}

{memory}"""

# 寒暄那一轮的提示词：就这几句。
# 整篇干活规矩（列计划 / 留痕 / 表格 / 21 条规则）一句都不给它看——
# 它看不到"表格"和"计划"，就没有条件把它们搬出来。
SMALL_TMPL = """你是一个运行在用户本机的桌面助手。
这一轮用户只是打招呼、道谢或确认一句，**不是任务**。

像人一样回：一两句话，说完就停。
- 不要列计划，不要开表格，不要分点；
- 不要介绍你有什么能力、能干什么；
- 不要主动问"需要我帮你做什么"，也不要顺手给三条建议；
- 不用调用工具（这一轮也没有工具给你）。
"""

# 不支持工具调用的模型走这一套：不给它幻想"我能读文件"，不然它会一本正经地编
SYSTEM_CHAT_TMPL = """你是一个运行在用户本机的桌面助手。注意：当前使用的模型不支持工具调用，
你没有任何读取文件、执行命令、搜索网页的能力，只能靠对话回答问题。

规则：
1. 凡是要看目录、读文件、跑命令、改文件的请求，直接说做不到，并说明原因是"当前模型不支持工具调用"，
   建议用户切到支持工具的模型，或把文件内容贴给你。
2. 绝不要编造任何文件内容、目录结构、命令输出。看不到就说看不到。
3. 回答用中文，简洁，先说结论。
4. 遇到取决于用户偏好的选择，把选项列清楚让用户挑，不要替用户拍板。

工作目录：{work_dir}（只用来理解用户提到的路径，你无法读取）

{memory}"""


RECENT_N = 3           # system prompt 里带几个最近会话
RECENT_CHARS = 600     # 这段的总字数预算
EMPTY_RETRY = 1        # 空回（没出正文也没调工具）最多补几次，避免空转烧额度


def recent_digest(sid: str = "") -> str:
    """最近几个会话各是什么事，三五行。

    记忆记结论，这段给的是「上次那摊活在哪儿」：用户一句「接着上次」，
    模型不必先搜一遍就知道该翻哪个 id。只放索引（时间 + 标题 + 结果一行），
    正文一律现读——索引写多了，注入的那段就成了噪音。
    """
    try:
        metas = store.recent(RECENT_N, exclude=sid)
    except Exception:            # noqa: BLE001
        return ""
    if not metas:
        return ""

    lines = ["最近的会话（只是索引；要看过程用 find_sessions / read_session）："]
    for m in metas:
        when = time.strftime("%m-%d %H:%M", time.localtime(m.get("updated") or 0))
        row = f"- {when} · {m.get('title') or '未命名'}"
        gist = (m.get("gist") or "").strip()
        if gist:
            row += f" · 结果：{gist}"
        row += f"（id {m.get('id')}，{m.get('count') or 0} 条）"
        lines.append(row)
    return "\n".join(lines)[:RECENT_CHARS]


OFF_HINT = ("（这一档没开跨会话记忆，所以上面没有历史事实。"
            "需要时用 recall 翻结论、find_sessions 翻旧会话，一样查得到；"
            "想让它每次开工自动带上，去 设置 → 模型 → 跨会话记忆 打开。）")


# 注入段出口统一总字数上限：记忆结论 + 项目卡 + 最近会话索引相加后收口。
# system 段恒留、不会被 fit 二次裁剪，过长会直接挤压这一轮能带上的历史。
DIGEST_TOTAL_CHARS = 4000


def _cap_digest(text: str, proj: str, recent: str, pend: str, limit: int) -> str:
    """按固定顺序收口四段：先砍最近会话索引 → 再砍待定候选 → 再砍项目卡尾部 →
    记忆结论最后动。

    只在出口收口，不改各段内部单段预算与策略；装不下的段整段剥离，不从
    记忆结论 / 项目卡字段中间硬切断。
    """
    def join(*parts: str) -> str:
        return "\n\n".join(p for p in parts if p)

    if len(join(text, proj, pend, recent)) <= limit:
        return join(text, proj, pend, recent)

    # 1) 先砍最近会话索引（纯索引，需要时可 find_sessions 现查）。
    recent = ""
    if len(join(text, proj, pend, recent)) <= limit:
        return join(text, proj, pend, recent)

    # 2) 再剥离待定候选（仍成立可 remember 现记，不必常驻上下文）。
    pend = ""
    if len(join(text, proj, pend, recent)) <= limit:
        return join(text, proj, pend, recent)

    # 3) 再剥离项目卡整段；仍超才动记忆结论。
    proj = ""
    if len(join(text, proj, pend, recent)) <= limit:
        return join(text, proj, pend, recent)

    # 4) 记忆结论段最后动：仍超才从结论尾部截断（保开头结论性信息）。
    return text[:limit].rstrip() + "…"


def memory_digest(sid: str = "", cfg: dict = None) -> str:
    """跨会话记忆 → system prompt 里的一段。后面接最近会话的索引。

    三档（`config.memory_mode`，按服务商分）：
        full  结论 + 最近几个会话
        facts 只带结论——实测本地 35B 偶尔会被那几行索引带着跑去翻旧会话，
              嫌吵就切这档
        off   一个字都不放，但**工具照旧能用**：关的是「自动带上」，不是这个功能

    读不出来就当没有：记忆是锦上添花，不能因为它把启动搞挂。
    """
    mode = config.memory_mode(cfg or {})
    if mode == "off":
        return OFF_HINT

    try:
        text = memory.digest()
    except Exception:            # noqa: BLE001
        text = ""
    if not text:
        text = "（还没有跨会话记忆。碰到值得长期记住的事实，用 remember 存一条。）"

    # 当前工作目录命中的项目卡，跟跨会话结论拼在同一段带进上下文。
    try:
        proj = projects.digest_for(str(treg.WORK_DIR))
    except Exception:
        proj = ""

    recent = ""
    if mode != "facts":
        recent = recent_digest(sid)

    pend = pending.digest()
    return _cap_digest(text, proj, recent, pend, DIGEST_TOTAL_CHARS)


# 工具把图片回传给我时的标记。MCP server 的 image content 由 core/mcp.py# 存进附件仓库后只回一个 id，这里剥出来换成真正的图。
ATTACH_RE = re.compile(r"\[\[attach:att://([0-9a-f]{16})\]\]")

# 附件 id → OCR 出来的文字。纯文本模型看不懂图，只能靠这段字。
# 缓存是必要的：一次对话要重拼好几遍消息，不能每遍都去认一遍字。
_ocr_cache: dict = {}


def images_text(ids) -> str:
    """几张附件图 → 图里的文字（本机 OCR）。认不出来返回空串。"""
    if ocr.available():
        return ""
    parts = []
    for i in ids:
        if i not in _ocr_cache:
            text = ""
            try:
                p = attach.path_of(i)
                if p is not None:
                    text = ocr.ocr_image(p)
            except Exception:                    # noqa: BLE001
                text = ""
            _ocr_cache[i] = text
        t = _ocr_cache[i].strip()
        if t:
            parts.append(t[:1500])
    return "\n---\n".join(parts)


def _ui_args(args: dict) -> dict:
    """把工具参数裁成「够画一行字」的大小，存进会话给历史还原用。

    界面那行只显示 brief()（path=… cmd=… 这种），整段 content 留着既没人看，
    又会让会话文件从几十 KB 涨到几百 KB。前四个键、每个值最多 80 字。
    """
    out = {}
    for k, v in list((args or {}).items())[:4]:
        if isinstance(v, (int, float, bool)) or v is None:
            out[k] = v
        else:
            s = str(v).replace("\n", " ")
            out[k] = s[:80] + "…" if len(s) > 80 else s
    return out


def wire_message(m: dict, can_see: bool) -> dict:
    """存档形态 → 请求形态。带图的消息拼成多模态数组。

    存档里 content 是字符串、images 是 id 列表（会话文件才好读、好压、好搜）；
    到发请求时才换成 content 数组。模型看不见图时不能只说「内容未知」——
    那等于把用户的截图当空气。先用本机 OCR 把字认出来喂给它，
    认不出字（纯画面）才明说看不到。
    """
    imgs = m.get("images") or []
    # ui 是界面还原用的摘要（工具流水/耗时），模型不该看见它。
    # 不剥的话它会原样跟着请求发出去——既有被当成非法字段拒掉的风险，
    # 也白白让模型去读一串它用不上的东西。
    if "ui" in m:
        m = {k: v for k, v in m.items() if k != "ui"}
    # assistant 消息的 images 是工具回传图卡（翻历史还原用），不回灌模型；
    # 多模态附件只认 user 上传图。
    if m.get("role") != "user":
        m.pop("images", None)
        return m
    if not imgs:
        return m
    parts = []
    if m.get("content"):
        parts.append({"type": "text", "text": m["content"]})
    if can_see:
        for i in imgs:
            parts.append({"type": "image_url", "image_url": {"url": f"att://{i}"}})
    else:
        seen = images_text(imgs)
        if seen:
            parts.append({"type": "text",
                          "text": f"（用户附了 {len(imgs)} 张图，这个模型不能直接看图。"
                                  f"下面是从图里 OCR 认出的文字，可能有个别错字：\n{seen}）"})
        else:
            parts.append({"type": "text",
                          "text": f"（用户附了 {len(imgs)} 张图，但这个模型不能看图，"
                                  "图里也没认出文字——纯画面，内容确实未知）"})
    return {"role": m.get("role") or "user", "content": parts}


def _groups_for(cfg: dict, session) -> set:
    """这一轮先挂哪几组工具：认场景（core/presets.py），认不出来就用基础组。

    认场景炸了就退回基础组——工具挂少一件还能 enable_group 揽回来，
    挂不上（抛异常）就是整轮没法动手，两害取其轻。
    """
    try:
        text = presets.ask_text(getattr(session, "messages", []))
        groups, names = presets.pick(text, cfg)
        # 厂房锁：酿酒场景这一轮锁掉文件/命令/代码组，只留车间接口（人话工具）。
        treg.set_deny(presets.lock_for(names))
        return groups                        # None = 配置里关了懒加载，全量下发
    except Exception:                              # noqa: BLE001
        treg.set_deny(())
        return config.lazy_groups(cfg)


class Agent:
    def __init__(self, cfg: dict, emit, session: Session = None):
        self.cfg = cfg
        self.emit = emit
        # 工具得先装进 REGISTRY，schemas() 才有东西。界面启动时装过一次，
        # 但脚本 / 测试 / 将来的 CLI 未必记得——漏了这一步的后果很难看：
        # 模型手上 0 个工具，它会老老实实说"我做不到"，看着像模型坏了，
        # 实际是没人给它装手。loader 自带去重，装过就只是空转，兜一次底不亏。
        if not tools.REGISTRY:
            tools.load_all()
        self.client = LLMClient(cfg)
        self.session = session or Session()
        self._stop = False
        dispatch.clear_cache()          # 跨会话不串陈旧的只读结果

        # 人工审批：危险工具执行前挂起，等界面回话
        self._approval_event = threading.Event()
        self._approval = None
        self.approval_timeout = 120      # 没人理就按拒绝处理

        # 模型提问：ask_user 工具执行时挂起，等界面把选择送回来
        self._answer_event = threading.Event()
        self._answer = None
        self._answer_lock = threading.Lock()
        # 目录授权：grant/revoke 待用户确认，界面回话后叫醒
        self._grant_event = threading.Event()
        self._grant = None
        # 待藏清单：配置里真在用的 key。回执出去之前按原样抹掉（不靠格式猜）
        self._secrets = secret.known(self.cfg)
        # 十分钟没人理就当跳过。脚本/无人值守的活等不起这十分钟——
        # 真机验证里模型问一句"要不要保存"，整轮就干等了 617 秒。
        self.answer_timeout = float(self.cfg.get("ask_timeout") or 600)

        self._est = 0                    # 本次请求的估算 token，用来校正比例
        # 撞墙计数：同一组参数（工具名 + 排序后的参数）连续失败几次。
        # 通了就清账；到 handoff.HARD_AT 次不再只给建议，把话说死。
        self._fails = {}

        # 看门狗：按"工具名"计数，参数怎么变都算在同一把刀上。
        # 上面那份 _fails 按参数计数，参数一变就清零——真机上 35B 就是靠
        # 换编号、换路径写法把这个账一直清零，HARD_AT 永远够不着，绕满 20 步。
        self._dog = watchdog.Watchdog()

        # 劝退手：不报错、但原地踏步的那几刀（连看不动手 / 原样重来 / 结果一字不差）。
        # 撞墙那两套只管报错，这一层管"看起来成功其实没往前走"——真机上多出来的
        # 那五六刀，全是这种。
        self._nudge = nudge.Nudge()

        # 收尾自检：这轮落了盘的东西 + 已经被叫回来补过几次
        self._artifacts = []
        self._verifies = 0
        # 本轮成功调过的工具步数（只读查证/远端查询都算）：自检判"一次都没调"用它，
        # 不看产物账——只读工具不进产物账，但不等于没动手。
        self._tool_steps = 0
        # 本轮工具回传的附件图 id（read_file 看图 / 出图 / 截图）：实时推界面，
        # 收尾落进 assistant 消息 images，翻历史时还能还原图卡。
        self._turn_imgs: list[str] = []
        # 工具结果分层留痕：状态 / 一句话摘要 / 产物路径 / 时间戳（不存完整输出）。
        # 复用现有断点账，不另开大存储；跨轮恢复时能回溯每步成败与落点。
        self._trace = []
        # 工具白名单：非空时只向下发名单内的工具（规划轮只给只读工具，
        # 模型想写也没有写工具可调）；None = 不裁剪，全部下发。
        self.tool_allow: set[str] | None = None
        # 全量工具档：True 时跳过懒加载收窄，激活组置 None（全量下发）。
        # 自治执行轮无人值守，不先 enable_group 也能直接调写/命令工具。
        self.tool_full = False
        # 规划轮标志：自治规划轮只交计划文本、不落盘交付物，不走产物收尾自检
        # （否则计划被当成"没干活却说做完了"反复回炉，空转到步数耗尽）。
        self._plan_turn = False
        # 并发跑只读工具时护住的那把锁：撞墙账、看门狗、产物账、界面底账都在
        # 多个线程里动。用 RLock 是因为 _ui_tool 会在已经被护住的段里再拿一次。
        self._lock = threading.RLock()
        self._pname = self._ratio_key()          # "服务商/模型"，比例按它存
        self._pname_raw = config.active(cfg)["name"]
        self.caps = config.model_caps(cfg)
        self.has_tools = bool(self.caps.get("tools", True))
        self.use_session(self.session)

    def _ratio_key(self) -> str:
        p = config.active(self.cfg)
        return f"{p['name']}/{p['model']}" if p.get("model") else p["name"]

    def _reconcile_vision(self) -> None:
        """能不能看图，以服务端自述为准，不以配置里那条账为准。

        为什么非问不可：`model_caps` 是两本账——扫描写的是服务端真实 id（gguf
        全路径），运行时查的是配置里那个名字（`qwen4` 这种别名）。别名那条多半
        是旧账：上一档没带 mmproj 时记成"不能看图"，换回带视觉塔的档也不会自己
        改。于是图贴进来只回一句「这个模型不能看图」，模型对着纯画面干瞪眼——
        它明明带着眼睛。

        反方向也要收：配置写 true、引擎这次没带视觉塔，塞图会被 llama.cpp 500
        （见架构 #198），那条报错长得像网络问题，最费时间。

        只认服务端明说的话：/props 里没报 `modalities` 就沿用配置，不猜。
        """
        p = config.active(self.cfg)
        base = str(p.get("base_url") or "").rstrip("/")
        if not base or not _is_local_endpoint(base):
            return
        # 引擎可能刚换过档：缓存里的旧账会让两个方向都错，先忘掉再问
        discover.forget_props(base)
        seen, src = discover.server_vision(base, p.get("api_key") or "", 2.0)
        if seen is None:
            return
        cur = bool(self.caps.get("vision", False))
        if seen == cur:
            return
        self.caps["vision"] = seen
        # 写回当前模型名那条（别名也算一条账），下次开壳不用再问。
        # 只并这一个键到磁盘上的配置里：内存里的 cfg 可能是测试拼的副本，
        # 整份 dump 回去会把用户真配置盖掉。
        name = self.cfg.get("provider") or "local"
        model = p.get("model") or ""
        if model:
            config.set_model_caps(self.cfg, name, model, {"vision": seen})
            if not config.remember_caps(name, model, {"vision": seen}):
                log("看图能力没能写回磁盘配置，下次开壳还会再问一次")
        log(f"看图能力按{src or '服务端'}校正：{cur} → {seen}")
        self.emit({"type": events.STATUS,
                   "text": ("服务端报了视觉塔，这轮按能看图走" if seen
                            else "服务端没带视觉塔，这轮不塞图")
                           + f"（配置里原本写的是{'能看图' if cur else '不能看图'}，"
                             f"已按{src or '服务端自述'}校正）"})

    def use_session(self, session: Session) -> None:
        """切到一个会话。空会话先接上次学到的衡量比例，别从 1.0 重新试错。"""
        self.session = session
        if not session.messages and abs(session.ctx_ratio - 1.0) < 1e-6:
            session.ctx_ratio = context.load_ratio(self._pname, self._pname_raw)

    # ---------- 外部控制 ----------

    def stop(self) -> None:
        self._stop = True
        self._approval_event.set()       # 叫醒可能正在等确认的执行流
        self._answer_event.set()         # 也叫醒可能在等选择的
        self._grant_event.set()          # 同样叫醒授权等待流

    def resolve_approval(self, call_id: str, allow: bool) -> None:
        """界面调用：用户点了允许或拒绝。"""
        self._approval = {"call_id": call_id, "allow": bool(allow)}
        self._approval_event.set()

    def resolve_answer(self, call_id: str, picks: list) -> None:
        """界面调用：用户选完了，picks 是选中的 label 列表。

        加锁包住「写答案 + 叫醒」：和等待方的清空 / 比对步调一致，避免上一轮的
        旧答案漏进下一轮提问（call_id 对不上的答案在 _ask_user 里会被丢掉）。
        """
        with self._answer_lock:
            self._answer = {"call_id": call_id, "picks": list(picks or [])}
            self._answer_event.set()

    def resolve_grant(self, call_id: str, allow: bool) -> None:
        """界面调用：用户确认了目录授权（允许/拒绝）。"""
        self._grant = {"call_id": call_id, "allow": bool(allow)}
        self._grant_event.set()

    def add_user(self, text: str, images: list = None) -> None:
        self.session.add_user(text, images)

    def reset(self) -> None:
        self.session.clear()

    def _pickup(self) -> dict:
        """这一轮是不是从断点接上的。

        能接的前提都在 journal.usable 里：会话没变长、最后一条还是当初那句 user。
        对不上就说明那一轮其实已经答完了（或者用户改了问题、点了重试），
        旧账直接扔——串线的危害比不续大得多。

        自动接是有上限的（journal.MAX_AUTO）：接不动多半是模型自己卡死，
        无限自动续只会把电费烧在一个坏循环上。
        """
        # 先看待续账：上一轮是跑到步数上限停的，这一轮用户说的是「继续」。
        # 它跟"断点"不是一回事——那一轮的工具往返已经在历史里了，再接一遍就是重复；
        # 这里要补的只是"从哪儿接"，所以不进 turn，只挂进提示词。
        op = journal.load_open(self.session.id)
        if op:
            if journal.usable_open(op, self.session):
                self._open = op
                log(f"接上待续的账：{journal.open_brief(op)}")
                rec = dict(op)
                rec.pop("turn", None)               # 往返在历史里，别重放
                rec["open_step"] = int(rec.get("step") or 0)
                rec["step"] = 0                     # 新一轮从 0 数步，别一上来就剩两步
                rec["resumes"] = 0
                return rec
            journal.clear(self.session.id)          # 换了话题：作废，别拿旧账套新问题

        rec = journal.load(self.session.id)
        if not rec:
            return {}
        if not journal.usable(rec, self.session):
            journal.clear(self.session.id)
            return {}
        n = int(rec.get("resumes") or 0)
        if n >= journal.MAX_AUTO:
            journal.clear(self.session.id)
            log(f"这一轮已经自动接过 {n} 次，不再硬接")
            self.emit({"type": events.STATUS,
                       "text": f"上次那轮接过 {n} 次还没跑完，不再自动接（可以重新发一次）"})
            return {}
        rec["resumes"] = n + 1
        log(f"接着上次的断点跑：{journal.summary(rec)}")
        self.emit({"type": events.STATUS,
                   "text": f"接着上次的断点 · {journal.summary(rec)}"})
        return rec

    def _face_fields(self) -> dict:
        """断点账要补的工作面字段：工作目录 / 阻塞问题 / 临时结论。

        只留短摘要、路径与状态，不存完整工具输出；老账缺字段按空兜底。
        """
        # 阻塞：硬停那一组（_wall），截断回执，避免长错误现场进账。
        blockers = []
        w = getattr(self, "_wall", None) or {}
        if w.get("name"):
            blockers.append({
                "name": w.get("name"),
                "out": (w.get("out") or "")[:200],
                "n": w.get("n"),
                "src": w.get("src"),
            })
        # 临时结论：最近计划里进行中 / 待办的短要点，再补最后正文一句。
        pts = []
        for st in getattr(self, "_plan_steps", []) or []:
            if not isinstance(st, dict):
                continue
            state = st.get("state") or ""
            if state in ("doing", "todo", ""):
                txt = str(st.get("text") or "").strip()
                if txt:
                    pts.append(txt)
        tail = (getattr(self, "_said", "") or "").strip()
        scratch = "；".join(pts[:4])
        if tail and tail not in scratch:
            scratch = (scratch + "；" + tail) if scratch else tail
        return {
            "cwd": str(getattr(tools, "WORK_DIR", "") or ""),
            "blockers": blockers,
            "scratch": scratch[:300],
            "trace": list(getattr(self, "_trace", []) or []),
        }

    def _save(self, step: int, of: int, turn: list) -> None:
        """把"走到哪了"落到盘上。正常收工由 _finish 删掉。"""
        try:
            msgs = self.session.messages
            last_user = ""
            for m in reversed(msgs):
                if m.get("role") == "user":
                    last_user = (m.get("content") or "").strip()
                    break
            journal.save(self.session.id, {
                "step": step,
                "of": of,
                "turn": turn,
                "artifacts": self._artifacts,
                "fails": self._fails,
                "verifies": self._verifies,
                "tool_steps": self._tool_steps,
                **self._face_fields(),
                # 只数真正发言的（user / assistant）：note 是系统留的证据，
                # 什么时候落的都有可能，算进条数会让续跑对不上账。
                "answered": len([m for m in msgs if m.get("role") != "note"]),
                "user_text": last_user,
                "resumes": int(getattr(self, "_resumes", 0)),
                "started": getattr(self, "_started", time.time()),
            })
        except Exception as e:      # 记进度失败不该把任务带下水
            log(f"断点落盘失败：{e}")

    def _save_open(self) -> None:
        """走满收工，但账不销：记成"待续"，等用户那句「继续」。

        为什么不能照常删：`_finish` 平时删的是"这一轮有结论"的账，而跑满
        恰恰是**没结论**。删了之后用户说「继续」，模型手上连"停在第几步、
        落了哪几个文件、临走时交代了什么"都没有，只能从头猜一遍——
        兜底那句「说继续我从这儿接」就成了空话。

        `answered` 记的是**收尾落盘之后**的条数：下一轮如果用户只多发一句话，
        条数正好 +1，`usable_open` 就认得出这是"接着说的"。
        """
        try:
            msgs = [m for m in self.session.messages if m.get("role") != "note"]
            journal.save(self.session.id, {
                "open": True,
                "step": int(getattr(self, "_open_step", 0) or 0),
                "of": int(getattr(self, "_open_step", 0) or 0),
                "artifacts": self._artifacts,
                "fails": self._fails,
                "verifies": self._verifies,
                "tool_steps": self._tool_steps,
                **self._face_fields(),
                "wrap": (getattr(self, "_said", "") or "")[:400],
                "answered": len(msgs),
                "started": getattr(self, "_started", time.time()),
            })
            log(f"断点不销账：{journal.open_brief(journal.load_open(self.session.id))}，"
                f"等下一条「继续」")
        except Exception as e:      # 记进度失败不该把任务带下水
            log(f"待续账落盘失败：{e}")

    # ---------- 主循环 ----------

    def run(self) -> None:
        self._stop = False
        self._fails = {}                    # 撞墙计数按"这一次任务"重算
        self._dog.reset()                   # 看门狗同理：新任务不带旧账
        self._nudge.reset()                 # 劝退手也一样
        self._wall = None                   # 撞到第三面墙的那一组，等这批工具跑完就停
        self._said = ""                     # 这一轮最后那段正文
        self._turn_saved = False            # 这一轮落过 assistant 没有，收尾别重复记
        self._artifacts = []                # 收尾自检要核的产物
        self._turn_imgs = []                # 本轮工具回传图，翻历史要还原
        self._verifies = 0
        self._tool_steps = 0               # 本轮成功工具步数（自检判"没动手"用）
        self._trace = []                    # 工具结果分层留痕（状态/摘要/路径/时间）
        self._plan_steps = []               # 最近一次 update_plan 的步骤（留作断点临时结论）
        self._empty_retries = 0             # 空回已补几次（见 EMPTY_RETRY）
        self._small = False                 # 这一轮是不是寒暄（见 core/smalltalk.py）
        self._open = {}                     # 上一轮"跑满待续"的账（有就在提示里给它接上）
        self._keep_open = False             # 这一轮走满，账要留给下一条「继续」，别销
        self._open_step = 0
        # 这一轮「界面上长什么样」的底账：收工后跟正文一起落进会话，
        # 过一周翻旧会话还能看见调了几个工具、哪个失败、跑了多久。
        self._ui_steps = []
        self._ui_reason = 0
        self._ui_t0 = 0.0                   # 第一个工具开始
        self._ui_t1 = 0.0                   # 最后一个工具结束
        self._pname = self._ratio_key()
        self._pname_raw = config.active(self.cfg)["name"]

        # 这个模型会不会调工具，不看它心情，看配置里怎么标的
        self.caps = config.model_caps(self.cfg)
        self.has_tools = bool(self.caps.get("tools", True))
        # 看图这一项例外：配置里那条账可能是别的档留下的，问一句服务端再定
        # （别名和真 id 是两本账，见 _reconcile_vision）
        self._reconcile_vision()

        max_steps = int(self.cfg.get("max_steps", 8))
        if not self.has_tools:
            max_steps = 1                       # 没工具就没有第两步

        # 寒暄闸：先认来意，再决定进不进工具循环。
        # 一句话招呼被当成活干，根子在"整篇提示词都是给干活写的"——
        # 它照着规矩列计划、开表格、问要不要帮忙，不是它不听话，是我们没给它分路。
        # 这里认出寒暄就换一套极短提示、一个工具表都不发、只走一步（见 core/smalltalk.py）。
        _last_user = next((m for m in reversed(self.session.messages)
                           if m.get("role") == "user"), {}) or {}
        _attach = bool(_last_user.get("images")) or bool(
            ATTACH_RE.search(str(_last_user.get("content") or "")))
        self._small = bool(self.has_tools and smalltalk.is_smalltalk(
            str(_last_user.get("content") or ""), has_attach=_attach))
        if self._small:
            max_steps = 1
            log("这一轮是寒暄，不进工具循环：只回一句话")
        cs = context.settings(self.cfg)

        # 档位建议：按任务难度给倾向，只提示、不自动切（切档由人拍板）。
        # 寒暄和中间档不打扰；偏强 / 偏轻才在状态栏提一句。
        if not self._small:
            _route = route.suggest(str(_last_user.get("content") or ""))
            if _route["tier"] == "strong":
                self.emit({"type": events.STATUS,
                           "text": f"任务偏复杂，建议切到{_route['label']}（当前档不变，可手动切换）"})
            elif _route["tier"] == "cheap":
                self.emit({"type": events.STATUS,
                           "text": f"任务偏简单，可走{_route['label']}省些额度（当前档不变）"})

        # 工具懒加载：先认这轮像什么活（core/presets.py），挂相应的几组，其余挂起，
        # 用到再 enable_group 揽过来。102 件工具的说明书全平铺有 20K token 上下，
        # 占窗口一大截，本地 35B 每轮都要重新预填充——有一截就慢在这里。
        # 配置写 tools.lazy=false 回到全量下发的老样子；tool_full 直接全量放开。
        if not self.has_tools:
            treg.set_deny(())
            treg.set_active(None)
        elif self.tool_full:
            treg.set_deny(())
            treg.set_active(None)
        else:
            treg.set_active(_groups_for(self.cfg, self.session))
        mem_txt = memory_digest(self.session.id, self.cfg)
        nothink = config.no_think(self.cfg)
        lvl = treg.ACCESS

        # schemas / extra / system 三者都必须每步现算：模型中途 enable_group 挂上
        # 一组后，这一步的工具表、预算、以及「还有哪些没挂」那段话全都要跟着变。
        def schemas_now() -> list:
            if self._small:
                return []                   # 寒暄不需要扳手，给了它就想拧
            sch = tools.schemas() if self.has_tools else []
            if self.tool_allow is not None:
                sch = [s for s in sch
                       if s["function"]["name"] in self.tool_allow]
            return sch

        def pending_text() -> str:
            pk = treg.parked()
            if not pk:
                return ""
            lines = ["", "以下功能组工具都已装好、对应服务也在线；本轮为省上下文"
                         "暂不下发说明书，处于挂起待激活（不是未安装或未接入）："]
            for g, names in pk.items():
                lines.append("  " + toolnames.group_brief(g, names))
            lines.append("需要哪类先调 enable_group(组名) 激活，下一步就能直接调；"
                         "传 all 一次全部激活。这些组是挂起而非缺失，"
                         "别把它们说成没接上、没装或缺失。")
            return "\n".join(lines)

        def locked_text() -> str:
            """厂房锁：这一轮明说了没有文件/命令/代码工具，省得它硬试。

            实测不加这段，模型会凭习惯连调 list_dir 三次，撞三次 PermissionError
            然后被看门狗硬停，一句正经话都没答上来。
            """
            denied = treg.deny_groups()
            if not denied:
                return ""
            return "\n".join([
                "",
                "## 这一轮厂房上锁（重要）",
                f"- 工具权限里 {', '.join(sorted(denied))} 这几组**这一轮是关着的**："
                "文件、命令行、代码、文档、桌面、流程、定时任务一个都没有。",
                "- 别去调它们，也别想用 enable_group 把它们揽回来——锁是场景级的，揽不动。"
                "调了只会拿到 PermissionError，白烧步数。",
                "- 车间里的事只用 beer 插头那套人话工具（看锅、看该测什么、看能不能出厂、"
                "提申请单、建配方草稿）。手上确实没有的能力，直接说「这个得老板单独开一轮」，"
                "**先把用户问的事用现有工具答完**，别卡在工具上。",
            ])

        def open_text() -> str:
            """上一轮跑满停下的地方，接上。只挂提示词，不进历史——它是一次性前情。"""
            op = self._open
            if not op:
                return ""
            step = int(op.get("open_step") or op.get("step") or 0)
            arts = [a.get("path") for a in (op.get("artifacts") or []) if a.get("path")]
            lines = ["", "## 接着上一轮做（用户这句是「继续」，不是新任务）",
                     f"- {journal.open_brief(dict(op, step=step))}就停下了，**不是做完了**。"
                     f"别从头再来，先看上面那串工具回执确认已经做成了什么。"]
            if arts:
                lines.append("- 已经落盘的文件直接接着改（`doc_patch` / `edit_file`），"
                             "**不要重写一遍**：" + "、".join(arts[:6]))
            said = (op.get("wrap") or "").strip()
            if said:
                lines.append("- 上一轮你临走时是这么交代的：" + said[:300])
            lines.append("- 从停下的那一步往下走；已经做完的别重做，做不了的直说差什么。")
            return "\n".join(lines) + "\n"

        def system_now() -> dict:
            ident = _local_identity()
            if self._small:
                return {"role": "system", "content": SMALL_TMPL}
            text = (SYSTEM_TMPL if self.has_tools else SYSTEM_CHAT_TMPL).format(
                work_dir=tools.WORK_DIR, max_steps=max_steps,
                art_dir=artifacts.dir_of(self.session.id),
                access=treg.ACCESS_LABELS.get(lvl, lvl),
                access_hint=treg.ACCESS_HINTS.get(lvl, ""),
                host=ident["host"], user=ident["user"], home=ident["home"],
                os=ident["os"], engine=ident["engine"],
                memory=mem_txt,
                pending=(pending_text() + locked_text()) if self.has_tools else "")
            # 本机没装这个引擎时，把引擎目录那两行从提示词里摘掉，不留空路径
            if not ident["engine"]:
                text = "\n".join(
                    ln for ln in text.splitlines()
                    if "本机引擎配置/日志目录" not in ln
                    and "引擎相关的配置、预设、日志去这里找" not in ln)
            if self._open:
                text += open_text()
            # 自治任务：待命令验收的源码/测试落工作目录，让验收命令和产物同目录。
            if getattr(self.session, "mode", "chat") == "autonomous":
                text += (
                    "\n\n## 自治任务要求\n"
                    f"- 待命令验收的源码、测试等文件，落在工作目录 {tools.WORK_DIR}；"
                    "会话产物目录只放图片/音视频这类成品。\n"
                    "- 验收命令要在工作目录直接跑通，写明具体测试文件名，"
                    "不要只跑裸 pytest。\n"
                    "- 这是无人值守的长任务：不要调用 ask_user 反问用户，"
                    "也不要停下来等人回复；方案取舍你自己按首选决定，"
                    "需要人拍板的节点由系统在验收环节统一收口。"
                )
            # Qwen3 系默认先写一大段推理再动手，每一步都要多等好几秒。
            # 这个软开关挂在 system 末尾就整轮生效，只在配置明确要求时加（见 config.no_think）
            if nothink:
                text += "\n\n/no_think"
            return {"role": "system", "content": text}

        if not self.has_tools:
            self.emit({"type": events.STATUS,
                       "text": f"{config.active(self.cfg)['model']} 不支持工具调用 · 本轮只能纯对话"})
        else:
            n_sch = len(schemas_now())
            n_park = sum(len(v) for v in treg.parked().values())
            if n_park:
                self.emit({"type": events.STATUS,
                           "text": f"工具按需挂载 · 本轮先给 {n_sch} 个，另有 {n_park} 个挂起待唤"})

        # note 是留给用户看的历史证据（自检结论），不回灌模型——
        # 它不是对话内容，塞进上下文只会白烧 token
        history = [m for m in self.session.messages if m.get("role") != "note"]

        # 断点续跑：上次没跑完的那一轮，把已经跑完的工具往返原样接回来。
        # 接回来的都是"已成事实"，不重放——write_file 不会写两遍，run_shell 不会跑两遍。
        pick = self._pickup()
        turn = list(pick.get("turn") or [])     # 本次任务内的工具往返
        step0 = int(pick.get("step") or 0)
        self._resumes = int(pick.get("resumes") or 0)
        self._started = pick.get("started") or time.time()
        if pick:
            self._artifacts = list(pick.get("artifacts") or [])
            self._fails = dict(pick.get("fails") or {})
            self._dog.seed(self._fails)         # 旧账折成"每个工具失败过几次"
            self._verifies = int(pick.get("verifies") or 0)
            self._tool_steps = int(pick.get("tool_steps") or 0)
            self._trace = list(pick.get("trace") or [])
            if step0 >= max_steps:              # 上次卡在上限边上，给它两步收尾
                max_steps = step0 + 2
            line = ("接着上一轮跑满的地方 · " + journal.open_brief(pick)
                    if pick.get("open") else f"接上上次的断点 · {journal.summary(pick)}")
            face = journal.face_brief(pick)
            if face:
                line = line + "\n" + face
            self.session.add_note(line)         # 人和将来的自己都能看见这一轮是接的
            self.emit({"type": events.NOTE, "ok": True, "text": line})

        # 这一轮人到底说了什么：收尾自检用它判断「是不是让干活的活」。
        # 只看历史里最后一条 user（本轮提问），不看往轮。
        # 名字不能叫 _ask——那是审批回调的方法名，覆盖了会让危险工具直接崩。
        self._ask_text = next((m.get("content") or "" for m in reversed(history)
                               if m.get("role") == "user"), "")

        # 这个模型能不能看图，也看配置，别把图硬塞给睁眼瞎的模型白烧 token
        self.can_see = bool(self.caps.get("vision", False))
        n_img = sum(len(m.get("images") or []) for m in history)
        if n_img and not self.can_see:
            self.emit({"type": events.STATUS,
                       "text": f"当前模型不看图 · {n_img} 张附件改用本机 OCR 认字给它读"})

        def wire(m: dict) -> dict:
            return wire_message(m, self.can_see)

        _job_tide = [False]                 # 待播报只取一次：本轮第一步带走

        def job_notes() -> str:
            """后台任务跑完了，把结论说给模型听（界面那条只给人看）。"""
            if _job_tide[0]:
                return ""
            _job_tide[0] = True
            try:
                return jobs_brief(jobs.take_pending())
            except Exception:                            # noqa: BLE001
                return ""

        def compose() -> list:
            """每次请求前重新拼一遍，顺手按预算裁掉太老的。

            裁的是"这次带什么"，会话文件不动，所以旧内容不会丢。
            工具表也在这里现取——模型上一步可能刚 enable_group 挂了一组，
            这一步的说明书和上下文预算都得跟着变。

            被裁掉的早期消息不直接丢：压成一段阶段小结（目标 / 产物 / 要点），
            追加在主 system 末尾（和前情、自治要求同一位置，不新增第二条 system
            消息，规避各家模板对多 system 的拼接差异），免得长任务中段忘了最初要干什么。
            """
            self._sch = schemas_now()
            extra = len(json.dumps(self._sch, ensure_ascii=False))
            system_msg = system_now()
            _jobs_note = job_notes()
            if _jobs_note:
                # 挂在主 system 末尾，和「阶段小结」同一位置：不新增第二条 system，
                # 也不在结尾硬插一条 user（各家模板对“连续两条 user”处理不一致）。
                # 取走即删，只在第一取到它的那一步生效。
                system_msg["content"] += "\n\n" + _jobs_note
            msgs = [system_msg] + [wire(m) for m in history] + turn
            trimmed, dropped = context.fit(
                msgs, cs["budget"], extra,
                self.session.ctx_ratio, cs["min_keep"])
            if dropped:
                # rest = history + turn；被裁的只可能在 history 前段，turn 在末尾
                lost = history[:min(dropped, len(history))]
                brief_text = summary.brief(lost)
                if brief_text:
                    system_msg["content"] += "\n\n" + brief_text
            est = context.estimate(trimmed, extra, self.session.ctx_ratio)
            self._est = est
            self._dropped = dropped
            self.emit({"type": events.CONTEXT, "tokens": est,
                       "budget": cs["budget"], "dropped": dropped,
                       "total": len(msgs) - 1})
            if dropped:
                log(f"上下文超预算，本次省略最早的 {dropped} 条")
            return trimmed

        treg.ASK_HANDLER = self._ask_user
        treg.PROGRESS = self._on_progress
        said = ""                        # 最后一次模型说的正文，收尾时要看它有没有
        try:
            step = step0
            while step < max_steps:            # 用 while 而不是 for：记账类的刀要把预算还回去
                step += 1
                self._left_steps = max_steps - step + 1      # 含这一步还剩几步
                if self._stop:
                    self._finish("已停止")
                    return

                # 上一轮工具回传的图只给模型看一次，看完就撤——每步都背着
                # 一张截图走，几轮下来 prompt 全被图占满，用户对这个很敏感。
                # 留 _born==step-1 那条：它是上一步刚塞的，这一步正要给它看。
                turn = [m for m in turn
                        if not m.get("_img") or m.get("_born") == step - 1]

                messages = compose()        # 先按预算裁好，再报状态
                self.emit({"type": events.STEP, "index": step, "of": max_steps})
                hint = (f" · 已省略最早 {self._dropped} 条"
                        if getattr(self, "_dropped", 0) else "")
                self.emit({"type": events.STATUS,
                           "text": f"第 {step}/{max_steps} 步 · 推理中{hint}"})

                thinking = self.thinking_on()
                try:
                    text, calls = self.client.stream(
                        messages,
                        self._sch,
                        on_delta=lambda p: self.emit(
                            {"type": events.DELTA, "text": p}),
                        should_stop=lambda: self._stop,
                        on_usage=self._on_usage,
                        thinking=thinking,
                        on_reasoning=lambda p: (
                            self.emit({"type": events.REASONING, "text": p}),
                            setattr(self, "_ui_reason",
                                    getattr(self, "_ui_reason", 0) + len(p))),
                        on_metrics=self._on_metrics,
                    )
                except Exception as e:
                    log(f"模型错误：{e}")
                    self.emit({"type": events.ERROR, "message": str(e)})
                    # 会话里得留一句"为什么断的"，不然翻记录只看到一串工具。
                    try:
                        self.session.add_note(f"这一轮模型调用出错，停在半路：{e}")
                    except Exception:         # noqa: BLE001
                        pass
                    # 照样发 DONE 解锁前端（前端只在 DONE 解锁，漏了手机端一直卡忙）；
                    # 不落 assistant、不销断点账，下次开机还能接着跑。
                    self._abort(f"模型调用出错：{type(e).__name__}")
                    return

                said = text or ""
                self._said = said        # 收尾补记要用：中途停下时它就是最后那段正文

                # 空回：正文一个字没有、也没调工具。多半是生成额度被推理吃光，
                # 或服务回包为空。不直接落空气泡：限次叫回来补一次；补不出就
                # 落一句说明，对话里不留空白。
                if not calls and not said.strip():
                    if self._empty_retries < EMPTY_RETRY:
                        self._empty_retries += 1
                        log("这一轮空回：没出正文也没调工具，叫它再出一次")
                        self.emit({"type": events.STATUS,
                                   "text": "模型这一轮没出正文，补一次"})
                        turn.append({"role": "user",
                                     "content": "你上一条既没返回正文、也没调用任何工具。"
                                     "请直接回答用户的问题；如果是思考把生成额度占满了，"
                                     "把回答压短一些。"})
                        continue
                    text = ("（模型这一轮没返回正文：可能是生成额度被推理占满，"
                            "或服务回包为空。可以重试一次，或把额度调大些。）")
                    said = text
                    self._said = text

                if not calls:
                    if self._small:
                        # 寒暄没有产物，也没有假账可查：直接收尾。
                        # 让自检在这儿插一句"没核实"，只会把一句招呼变成一段报告。
                        self.session.add_assistant(text, ui=self._ui_brief_data(), images=self._turn_imgs or None)
                        self._turn_saved = True
                        self._finish("完成")
                        return
                    if self._plan_turn:
                        # 规划轮只交计划条目，不交付落盘产物：不进产物自检回炉，
                        # 直接把计划落会话收尾，交给自治运行时去转执行轮。
                        self.session.add_assistant(text, ui=self._ui_brief_data(), images=self._turn_imgs or None)
                        self._turn_saved = True
                        self._finish("完成")
                        return
                    # 它准备收尾。先核一遍这轮落盘的东西——不核上就不让它收工，
                    # 免得"写好了"只是它以为写好了（小模型最常见的假账）。
                    v = verify.check(self._artifacts, tools.WORK_DIR, answer=text,
                                     ask=getattr(self, "_ask_text", ""),
                                     tool_steps=self._tool_steps)
                    if not v["ok"] and self._verifies < verify.RETRY:
                        self._verifies += 1
                        log(f"收尾自检没过：{v['bad']}，叫它回来补"
                            f"（第 {self._verifies} 次）")
                        self.emit({"type": events.STATUS,
                                   "text": f"自检没过：{v['brief']}，让它回去补"})
                        turn.append({"role": "user",
                                     "content": verify.retry_text(v)})
                        continue
                    # 先落回答、再落证据：会话里的顺序要和界面上看到的一样
                    #（界面上回答是流式先出现的，提示跟在它后面）
                    self.session.add_assistant(text, ui=self._ui_brief_data(), images=self._turn_imgs or None)
                    self._turn_saved = True          # 已经落了，收尾别再补一条
                    # 结论留在会话里：过一周翻记录，也能看见当时核没核、核出了什么
                    note = verify.note_text(v, exhausted=not v["ok"])
                    if note:
                        self.session.add_note(note)
                        self.emit({"type": events.NOTE, "text": note, "ok": v["ok"]})
                    self._finish("完成" + (f" · 自检 {v['brief']}"
                                          if v["lines"] or v["opaque"] else ""))
                    return

                turn.append(
                    {"role": "assistant", "content": text or None,
                     "tool_calls": calls}
                )

                for group in self._batches(calls):
                    if self._stop:
                        self._finish("已停止")
                        return
                    for c, out, imgs in self._run_group(group, messages):
                        turn.append(
                            {"role": "tool", "tool_call_id": c["id"], "content": out}
                        )
                        if imgs:
                            # 不看图的模型（本地纯文本档）绝对不能塞多模态消息：
                            # llama.cpp 会直接 500「image input is not supported」，
                            # 整轮断在截屏这一步。改走本机 OCR，把图里的字给它。
                            turn.append(self._image_turn(imgs, step) if self.can_see
                                        else self._img_note(imgs, step))
                        # 每跑完一个工具就记一笔：正好在这儿被拔电，回来还能接着走
                        self._save(step, max_steps, turn)
                    if self._stop:
                        self._finish("已停止")
                        return

                # 这一批工具跑完才停：tool_calls 必须配齐 tool 消息，
                # 半路跳出会在会话里留一个"问了没答"的洞，续跑就接不上。
                if self._wall:
                    self._wall_stop()
                    return

                # 记账不算步数：update_plan 只是把计划写给人看，一步活都没干。
                # 真机上它一轮能记四笔账，四步预算就这么没了，最后"活干对了、话没说完"。
                names = {c["function"]["name"] for c in calls}
                if nudge.free_turn(names) and not self._stop:
                    max_steps += 1
                    log(f"这一刀只在记账（{next(iter(names))}），不占步数：上限顺延到 {max_steps}")

            # 跑到上限还没收尾。以前只写状态栏一句话，对话里是一片空白——
            # 上面一串工具流水、下面一行计费，中间什么都没有，看着像两行叠在一起。
            # 现在先让它自己说两三句人话（不带工具、不许推理），说不出来再补说明。
            files = [a["path"] for a in self._artifacts if a.get("path")]
            self._keep_open = True          # 走满不是收工：账留给下一条「继续」
            self._open_step = max_steps
            wrap = ""
            if not said.strip() and not self._stop:
                wrap = self._limit_wrap(compose(), max_steps)
            if wrap:
                self._said = wrap
                self.emit({"type": events.DELTA, "text": "\n\n" + wrap})
            elif not said.strip():
                # 兜底没出正文，才用我们自己这句。先看这一轮有没有真落盘的东西：
                # 有就别说"还没收尾"——产物卡已经躺在下面了，再听一句"没做完"，
                # 用户只会以为它失败了。只认带 path 的产物：run_shell 跑成功也是
                # opaque，拿它当"做完了"就是拿删目录当成产出，骗人。
                if files:
                    tail = (f"\n\n> 跑满 {max_steps} 步。该做的做完了——"
                            f"{len(files)} 个文件已经落盘，只是没来得及总结。"
                            f"说句「继续」我给你收个尾。")
                else:
                    tail = (f"\n\n> 跑满 {max_steps} 步还没收尾，停在这里了。"
                            f"说一句「继续」我就接着跑；这件事太大，也可以拆成两件。")
                self.emit({"type": events.DELTA, "text": tail})
                self._said = tail            # 历史里要跟着这条说明一起落
            self._finish(f"已达步数上限 {max_steps}，停在这里"
                         + (" · 补了一句交代" if wrap else ""))
        finally:
            treg.ASK_HANDLER = None         # 线程收工，别留悬挂的回调
            treg.PROGRESS = None
            treg.set_active(None)           # 懒加载只管这一轮，别带进下一次任务
            treg.set_deny(())               # 厂房锁同理：出了这一轮就放

    # ---------- 内部 ----------

    def thinking_on(self):
        """UI 上那个三态：开 / 关 / 自动。返回 True / False / None。

        - 开 → True，显式发 enabled
        - 关 → False，显式发 disabled（DeepSeek 默认是开，不说它就会偷偷想）
        - 自动 → None，这个字段整个不提，交给服务端自己的默认。
          「自动」不等于「开」：认这个问题的服务（Qwen 官方）自有判断，
          我们硬塞一个 enabled 反而是替它做主。
        """
        ui = self.cfg.get("ui") or {}
        if "thinking" not in ui:
            return False        # 没设过，沿用老行为：关
        v = ui["thinking"]
        if v in ("auto", None):
            return None
        return bool(v)

    def _on_progress(self, name: str, done: int = 0, total: int = 0, text: str = "") -> None:
        """工具执行中途报进度（下载百分比之类）。

        只往界面送，不进对话、不进账本：模型等的是最终结果，中间过程喂给它只是烧 token。
        """
        self.emit({"type": events.PROGRESS, "name": name, "text": text,
                   "done": done or 0, "total": total or 0})
        if text:
            log(f"进度 {name}: {text}")

    # 一条消息里最多同时跑几个只读工具。读文件基本是 I/O 等待，开四个已经
    # 把「翻十个文件」从十步压成三步；再往上加，收益全花在线程和磁盘抖上。
    MAX_PAR = 4

    @property
    def _guard(self):
        """并发跑只读工具时要护住的那把锁（撞墙账、看门狗、产物账、界面底账）。

        测试里拿 __new__ 造的壳没走过 __init__，所以现取现建，
        不去改每个测试——和 _dog 那里同一套写法。
        """
        lk = self.__dict__.get("_lock")
        if lk is None:
            lk = threading.RLock()
            self.__dict__["_lock"] = lk
        return lk

    def _par_ok(self, call: dict) -> bool:
        """这一个调用能不能跟同一条消息里的别的调用并发跑。

        四条全满足才放行：工具自己声明了 par、当前权限下真能跑、
        不需要人工审批、确实是只读档。写类和 exec 一律排队——
        并发写同一个文件、并发敲键盘不是省时间，是造事故。
        """
        t = treg.REGISTRY.get(call["function"]["name"])
        if t is None or not t.par or t.mode != "read":
            return False
        if t.blocked_reason():        # 禁用 / 权限不够：交回单跑那条路原样报错
            return False
        return not self._need_confirm(t.name)

    def _batches(self, calls: list):
        """把这一条消息里的调用切批：相邻的只读调用归一批，其余一个一批。

        为什么按相邻切、不整体重排：模型写的顺序就是它心里的顺序。
        把后面的只读活提到前面的写操作之前跑，等于替它改了执行顺序——
        而它排顺序的依据（"先备份再改"这类）恰恰不在我们这边。
        """
        buf = []
        for c in calls:
            if self._par_ok(c):
                buf.append(c)
                if len(buf) >= self.MAX_PAR:
                    yield buf
                    buf = []
                continue
            if buf:
                yield buf
                buf = []
            yield [c]
        if buf:
            yield buf

    def _run_group(self, group: list, messages: list) -> list:
        """跑一批工具，返回 [(call, 回灌文本, 图片 id)]，顺序照模型给的。

        一件就单跑（和以前一模一样）；多件只读就并发，但结果按原顺序排回来，
        回灌给模型的 tool 消息因此永远对得上它自己写的 tool_call_id。
        """
        if len(group) < 2:
            c = group[0]
            out, imgs = self._exec_one(c, messages)
            return [(c, self._hide_secrets(out, c["function"]["name"]), imgs)]

        names = "、".join(c["function"]["name"] for c in group)
        log(f"并发跑 {len(group)} 个只读工具：{names}")
        self.emit({"type": events.STATUS,
                   "text": f"{len(group)} 个只读调用并发跑：{names}"})
        got = [None] * len(group)
        with concurrent.futures.ThreadPoolExecutor(
                max_workers=min(len(group), self.MAX_PAR),
                thread_name_prefix="par") as pool:
            jobs = {pool.submit(self._exec_one, c, messages): i
                    for i, c in enumerate(group)}
            for job in concurrent.futures.as_completed(jobs):
                i = jobs[job]
                try:
                    got[i] = (group[i],) + tuple(job.result())
                except Exception as e:      # noqa: BLE001
                    # 单条炸了不许把整批带下水：照样回一条错误给它，其余照收
                    log(f"并发组里一条炸了：{group[i]['function']['name']} {e}")
                    got[i] = (group[i], f"{type(e).__name__}: {e}", [])
        return [(c, self._hide_secrets(out, c["function"]["name"]), imgs)
                for c, out, imgs in got]

    def _hide_secrets(self, out: str, name: str = "") -> str:
        """回执出门前把密钥抹掉：模型在云上，回执一上去就收不回来了。

        只在「看起来像密钥」和「配置里真在用的那把」上动手，正常文本一字不动；
        抹过就在回执末尾交代一句，免得模型以为文件里写的就是这串。
        """
        try:
            fixed, n = secret.scrub(out, self._secrets)
        except Exception:                    # noqa: BLE001  打码器坏了不许挡住干活
            return out
        if not n:
            return out
        log(f"回执里 {n} 处像密钥，已打码：{name}")
        return f"{fixed}\n（回执里有 {n} 处密钥已打码：只剩前 6 位，别照着抄原文）"

    def _exec_one(self, call: dict, messages: list) -> tuple:
        """执行一个工具调用，返回 (回灌给模型的文本, 要给它看的图片附件 id)。"""
        name = call["function"]["name"]
        raw = call["function"]["arguments"] or "{}"
        try:
            args = json.loads(raw)
            if not isinstance(args, dict):
                raise ValueError("arguments 必须是 JSON 对象")
        except Exception as e:
            out = f"工具参数解析失败（收到 {raw[:200]!r}）：{e}"
            log(f"工具参数错误 {name}: {out}")
            self.emit({"type": events.TOOL_RESULT, "name": name,
                       "call_id": call["id"], "ok": False, "output": out,
                       "elapsed": 0.0, "args": {}})
            self._ui_tool(name, {}, False, 0.0)
            return out, []

        self.emit({"type": events.TOOL_CALL, "name": name, "args": args,
                   "call_id": call["id"]})

        # 看门狗：这个工具这一轮已经失败太多次（参数怎么变都算），不再执行。
        # 挡在审批之前——拦下来的活本来就不该拿去问用户放不放行。
        dog = getattr(self, "_dog", None)
        if dog is None:                  # 测试壳用 __new__ 造的，没走过 __init__
            dog = self._dog = watchdog.Watchdog()
        if getattr(self, "_nudge", None) is None:   # 测试壳用 __new__ 造的，同上
            self._nudge = nudge.Nudge()
        gate = None
        with self._guard:                # 并发跑时多个线程同时到达这儿
            gate = dog.allow(name)
        if not gate["ok"]:
            out = gate["why"]
            log(f"看门狗拦截 {name}：本轮已失败 {gate['n']} 次")
            self.emit({"type": events.TOOL_RESULT, "name": name,
                       "call_id": call["id"], "ok": False, "output": out,
                       "elapsed": 0.0, "args": args})
            self._ui_tool(name, args, False, 0.0)
            # 拦到第二次就别再喂步数了：这条道它转不出来，收工把话说清楚
            if gate.get("hard") and not self._wall:
                with self._guard:
                    self._wall = {"name": name, "args": _ui_args(args),
                                  "out": out[:400], "n": gate["n"], "src": "dog"}
                log(f"看门狗硬停：{name} 已被拦 {self._dog.blocks} 次")
            return out, []

        # 尾程预算：只剩两步时，看与自证让路——把最后几步留给"把话说完"。
        # 真机上见过：活干对了，最后一步停在 read_clipboard 上，答案没来得及说。
        tail = nudge.budget_block(getattr(self, "_left_steps", None), name, args)
        if tail:
            log(f"尾程拦截 {name}：只剩 {self._left_steps} 步")
            self.emit({"type": events.TOOL_RESULT, "name": name,
                       "call_id": call["id"], "ok": False, "output": tail,
                       "elapsed": 0.0, "args": args})
            self._ui_tool(name, args, False, 0.0)
            return tail, []

        # 连着看太多刀：这一刀（还是看）就别执行了。提醒它三次不听，只能关掉这条道。
        gate2 = self._nudge.allow(name, args)
        if not gate2["ok"]:
            out = gate2["why"]
            if gate2.get("kind") == "shell":
                log(f"只读命令节流 {name}：连着跑了 {gate2['n']} 条只读命令")
            else:
                log(f"劝退手拦截 {name}：连着看了 {gate2['n']} 刀")
            self.emit({"type": events.TOOL_RESULT, "name": name,
                       "call_id": call["id"], "ok": False, "output": out,
                       "elapsed": 0.0, "args": args})
            self._ui_tool(name, args, False, 0.0)
            return out, []

        if self._need_confirm(name):
            if not self._ask(name, args, call["id"]):
                out = ("用户拒绝了这次操作，命令没有执行。"
                       "如果你还有别的办法，可以换个不动用危险权限的做法。")
                self.emit({"type": events.TOOL_RESULT, "name": name,
                           "call_id": call["id"], "ok": False, "output": out,
                           "elapsed": 0.0, "args": args})
                self._ui_tool(name, args, False, 0.0)
                log(f"审批拒绝 {name}：{json.dumps(args, ensure_ascii=False)[:200]}")
                return out, []

        t0 = time.time()
        kind = "runtime"
        cached = False
        try:
            # 目录授权类工具：grant/revoke 先挂起等用户确认，通过后再真正改名单
            if name == "authorize_path":
                act = str(args.get("action") or "list").lower()
                if act in ("grant", "revoke"):
                    if not self._confirm_grant(act, str(args.get("path") or ""), call["id"]):
                        out = ("用户拒绝了这次目录授权，名单没有改动。"
                               "可以换个不需要该目录的做法，或等用户在设置里手动放行。")
                        self.emit({"type": events.TOOL_RESULT, "name": name,
                                   "call_id": call["id"], "ok": False, "output": out,
                                   "elapsed": 0.0, "args": args, "kind": "permission"})
                        self._ui_tool(name, args, False, 0.0)
                        return out, []
            res = dispatch.run(name, args, backend=tools.call)
            out = res["output"]
            ok = res["ok"]
            kind = res.get("kind", "runtime")
            cached = bool(res.get("cached"))
        except Exception as e:
            out = f"{type(e).__name__}: {e}"
            ok = False
        elapsed = time.time() - t0
        with self._guard:                    # 成功清零，失败加一（参数不参与）
            self._dog.feed(name, ok)

        if ok:
            out = self._unwrap_plan(out)
            with self._guard:                # 产物账、界面卡都要一起改
                self._fails.pop(self._call_key(name, args), None)   # 通了，账清掉
                verify.note(self._artifacts, name, args)            # 记下产物，收尾时核
                # 成功步数 +1（只读也算）；__new__ 造壳没走 __init__，先兜底
                self._tool_steps = getattr(self, "_tool_steps", 0) + 1
                self._emit_artifact(name, args)                     # 界面上出一张能点的卡
                # 工具自己在回执里报的产物（配音/音乐/视频超分这些，文件名它自己定）。
                # 标记行不能回灌给模型——那是给界面的，留在正文里只是噪音。
                self._emit_marked(out)
            out = artifacts.strip(out)
        else:
            # 错误现场贴一句"该换哪只手"：小模型的注意力全在这一条结果上，
            # 比在 system 里写十条规则都管用（见 core/handoff.py）
            k = self._call_key(name, args)
            with self._guard:
                self._fails[k] = self._fails.get(k, 0) + 1
                n = self._fails[k]
            tip = handoff.hint(out, n)
            if tip:
                out = f"{out}\n\n{tip}"
                log(f"撞墙换手：{name} 第 {n} 次失败，已给换手提示")
            # 第三面墙：前两次只给建议，第三次不再把结果丢回去让它接着撞。
            # 到这一步它已经不是"没看见建议"，是这条道它自己转不出来——
            # 再喂十步也是原地烧钱。先把墙记下，等这一批工具配齐了再停。
            if n >= handoff.HARD_AT and not self._wall:
                with self._guard:
                    self._wall = {"name": name, "args": _ui_args(args),
                                  "out": (out or "")[:400], "n": n}
                log(f"撞墙硬停：{name} 连续 {n} 次同一错")

        # 没报错却在原地踏步的，就地提醒一句（见 core/nudge.py）。
        # 贴在结果后面，是因为模型下一步的注意力全在这一条上。
        try:
            keep = self._nudge.feed(name, args, out, ok)
        except Exception as e:                  # noqa: BLE001  劝退手坏了不能带崩整轮
            keep = ""
            log(f"劝退手出错（忽略）：{type(e).__name__}: {e}")
        if keep:
            out = f"{out}\n\n{keep}"
            log(f"原地踏步：{name} → 已提醒")

        # 尾程：在回执尾巴上告诉它还剩几步。模型不会自己数步数，这一步不提醒，
        # 它就会把最后一步花在"再核一遍"上，然后整轮结束、什么都没说。
        tail_tip = nudge.tail_note(getattr(self, "_left_steps", None))
        if tail_tip:
            out = f"{out}{tail_tip}"

        raw_imgs = ATTACH_RE.findall(out or "")
        imgs = raw_imgs
        if imgs:
            out = ATTACH_RE.sub("", out).strip()
            if not self.can_see:                 # 塞给睁眼瞎的模型只烧 token
                out += f"\n（工具回传了 {len(imgs)} 张图，当前模型不能看图，内容未知）"
                imgs = []

        log_exec(name, ok, kind, elapsed, len(out or ""), cached, args)
        if imgs:
            log(f"工具 {name} 回传 {len(imgs)} 张图")
        self.emit({"type": events.TOOL_RESULT, "name": name, "call_id": call["id"],
                   "ok": ok, "output": out, "elapsed": elapsed, "args": args,
                   "kind": kind})
        if raw_imgs:
            # 回传图推给界面（出图/截图/抽帧）；不管模型看不看图，人在界面都要见着。
            for i in raw_imgs:
                if i not in self._turn_imgs:
                    self._turn_imgs.append(i)
            self.emit({"type": events.IMAGE, "images": list(raw_imgs)})
        self._ui_tool(name, args, ok, elapsed)
        self._trace_tool(name, ok, kind, out, elapsed)
        return out, imgs

    def _trace_tool(self, name: str, ok: bool, kind: str, out: str, elapsed: float = 0.0) -> None:
        """记一笔工具结果分层留痕：状态 / 一句话摘要 / 产物路径 / 耗时 / 时间戳。

        只存首行短摘要与状态，完整工具输出不入库；产物路径复用本轮产物账。
        摘要截断防长错误现场进账，记失败不挡干活。
        """
        try:
            brief = ""
            for ln in str(out or "").splitlines():
                if ln.strip():
                    brief = ln.strip()
                    break
            if len(brief) > 120:
                brief = brief[:120] + "…"
            paths = [a.get("path") for a in getattr(self, "_artifacts", [])
                     if isinstance(a, dict) and a.get("path")]
            with self._guard:
                self._trace.append({
                    "name": name,
                    "ok": bool(ok),
                    "kind": kind or "runtime",
                    "brief": brief,
                    "paths": paths[-5:],
                    "elapsed": round(float(elapsed or 0.0), 2),
                    "ts": time.time(),
                })
        except Exception as e:      # 留痕失败不该带崩整轮
            log(f"工具留痕失败（忽略）：{e}")

    # ---------- 界面还原用的底账 ----------

    def _ui_tool(self, name: str, args: dict, ok: bool, elapsed: float) -> None:
        """记一笔「这一轮调过什么」。只留在内存，收工时跟正文一起落盘。

        参数**必须裁**：write_file 的 content 动辄几千字，整段存进会话，
        一个会话几百 KB，列表都加载不动。界面那行本来就只显示一行摘要，
        留前几个短值够了。
        """
        steps = getattr(self, "_ui_steps", None)
        if steps is None:
            return
        secs = round(float(elapsed or 0.0), 2)
        now = time.time()
        with self._guard:            # 并发跑时这一笔可能同时来，别把起止时间算串
            steps.append({"name": name, "args": _ui_args(args),
                          "ok": bool(ok), "secs": secs})
            if not getattr(self, "_ui_t0", 0.0):
                self._ui_t0 = now - secs
            self._ui_t1 = max(getattr(self, "_ui_t1", 0.0), now)

    def _ui_brief_data(self):
        """打包给 session.add_assistant。没调过工具也没计过账也没出产物就返回 None。"""
        steps = getattr(self, "_ui_steps", None) or []
        m = getattr(self, "_last_metrics", None) or {}
        # 产物也存一份：不然重开旧会话，昨天做的配音和视频一张卡都不剩，
        # 只剩正文里一句「产物：D:\...」，得自己去文件夹里翻。
        arts = [{"path": a.get("path"), "name": a.get("name"),
                 "size": int(a.get("size") or 0), "kind": a.get("kind") or ""}
                for a in (self.__dict__.get("_out_cards") or []) if a.get("path")]
        if not steps and not m and not arts:
            return None
        span = ((self._ui_t1 - self._ui_t0)
                if getattr(self, "_ui_t0", 0) else 0.0)
        d = {
            "steps": steps,
            "span": round(span, 1),
            "metrics": {k: m[k] for k in
                        ("model", "where", "ttft", "tps", "completion",
                         "elapsed", "estimated") if k in m},
            "reason": int(getattr(self, "_ui_reason", 0)),
        }
        if arts:
            d["arts"] = arts
        return d

    @staticmethod
    def _call_key(name: str, args: dict) -> str:
        """同一组参数的身份证：工具名 + 排序后的 JSON（顺序不同算同一组）。"""
        try:
            payload = json.dumps(args, sort_keys=True, ensure_ascii=False)
        except Exception:
            payload = repr(args)
        return f"{name}|{payload}"

    # 哪些工具会落一个实实在在的文件，以及目标路径写在哪个参数里。
    # fs_batch 故意不收：它一次动几十上百个，一张卡列不下，看工具卡片正文更实际。
    ARTIFACT_ARGS = {
        "write_file": "path",
        "edit_file": "path",
        "doc_write": "path",
        "doc_patch": "path",
        "zip_pack": "path",
        "restore_file": "path",
        "download_file": "save_to",
        "convert_media": "out",
        "pdf_patch": ("out", "path"),
        "image_ops": ("out", "path"),
        "chart_make": "out",
        "ppt_write": "path",
        "ppt_patch": "path",
    }

    def _emit_artifact(self, name: str, args: dict) -> None:
        """记下这一轮落盘的产物，等收尾时统一下发。

        为什么不当场发：工具一跑完事件就到了，可模型的话还没写出来，卡片会抢在
        「写好了」前面，读起来像倒着放。攒到 _finish 一次发，顺序永远是
        「回答 → 给你看东西」。中途想看进度，右侧工具卡片里有。

        路径先过 tools.resolve：越界或文件不在就不记。卡片必须点得开，
        点不开的卡只是噪音。落盘这件事另由 verify 核，这里只管「让人看见」。
        """
        key = self.ARTIFACT_ARGS.get(name)
        if not key:
            return
        raw = ""
        for k in (key if isinstance(key, tuple) else (key,)):
            raw = str((args or {}).get(k) or "").strip()
            if raw:
                break
        if not raw:
            return
        try:
            p = tools.resolve(raw)
            size = p.stat().st_size
        except Exception:                     # noqa: BLE001
            return
        if not p.is_file():
            return
        self.__dict__.setdefault("_out_cards", []).append(
            {"type": events.ARTIFACT, "path": str(p), "name": p.name,
             "size": size, "tool": name, "kind": artifacts.kind_of(p)})

    def _emit_marked(self, out: str) -> None:
        """工具在回执里用 __ART__ 报的产物，也记成卡。

        和 _emit_artifact 一样攒到 _finish 再发，顺序仍然是「回答 → 给你看东西」。
        """
        for a in artifacts.pick(out):
            a["type"] = events.ARTIFACT
            self.__dict__.setdefault("_out_cards", []).append(a)
            # 标记行产物同样进产物账：这类路径由工具自己算出来（如打包出的 exe），
            # 不在入参里，verify.note 从 args 推不出来；不收进来自治跨轮合并就丢了。
            path = a.get("path")
            arts = getattr(self, "_artifacts", None)
            if arts is not None and path and not any(x.get("path") == path for x in arts):
                arts.append({"tool": "marked", "path": path, "name": a.get("name")})

    def _image_turn(self, ids: list, step: int = 0) -> dict:
        """把工具回传的图拼成一条临时多模态消息。

        不放 tool 消息里：tool 的 content 按规范是纯字符串，塞数组各家实现不一致；
        单起一条 user 消息最稳，且它只活一轮（_born 记它是哪一步生的，
        run() 开头据此清理）。
        """
        parts = [{"type": "text",
                  "text": "（上面那个工具回传了图，附在下面——你看得到，直接照着回答，不要再截一次）"}]
        for i in ids:
            parts.append({"type": "image_url", "image_url": {"url": f"att://{i}"}})
        return {"role": "user", "content": parts, "_img": True, "_born": step}

    def _img_note(self, ids: list, step: int = 0) -> dict:
        """工具回传了图，但这个模型不看图：改走本机 OCR，把图里的字交给它。

        坐标、按钮文字这类关键信息都在字里，OCR 够用；图本身留在附件仓库，
        界面上人照样看得到。
        """
        text = images_text(ids)
        body = text or "（本机 OCR 没从这张图里认出字）"
        return {"role": "user",
                "content": "（上面那个工具回传了图。当前模型不看图，"
                           "下面是本机 OCR 认出来的字，照着这个回答，不要再截一次）\n"
                           + body,
                "_img": True, "_born": step}

    def _unwrap_plan(self, out: str) -> str:
        """工具用 {"__plan__":…, "text":…} 申报计划时：结构转事件，文本回灌模型。

        约定比在 agent 里硬编码工具名干净——以后任何工具想往界面上推结构，
        照这个形状返回就行。
        """
        if not out.startswith('{"__plan__"'):
            return out
        try:
            obj = json.loads(out)
            plan = obj["__plan__"]
        except Exception:
            return out
        self.emit({"type": events.PLAN, **plan})
        # 留存最近计划步骤：断点账的 scratch 从中取进行中 / 待办要点，
        # 只留短文本与状态，不堆整条工具回执。
        try:
            self._plan_steps = list(plan.get("steps") or [])
        except Exception:
            self._plan_steps = []
        return obj.get("text") or "计划已更新"

    def _on_metrics(self, m: dict) -> None:
        """这一轮的速度账，转给界面。

        流式里约 0.25s 来一次（实时刷速度），`final=True` 那次定稿。
        界面就地覆盖同一行，不会堆成一片。
        """
        self._last_metrics = m
        self.emit({"type": events.METRICS, **m})

    def _on_usage(self, u: dict) -> None:
        """把这次请求的用量累进当前会话，并转给界面。"""
        s = self.session
        prompt = int(u.get("prompt_tokens") or 0)
        completion = int(u.get("completion_tokens") or 0)
        total = int(u.get("total_tokens") or (prompt + completion))
        s.usage["prompt"] = s.usage.get("prompt", 0) + prompt
        s.usage["completion"] = s.usage.get("completion", 0) + completion
        s.usage["total"] = s.usage.get("total", 0) + total

        # 拿真实值校正估算比例，估算越准，预算裁得越贴边
        if prompt and self._est:
            s.ctx_ratio = context.calibrate(s.ctx_ratio, prompt, self._est)
            context.save_ratio(self._pname, s.ctx_ratio)

        self.emit({"type": events.USAGE, "usage": u, "totals": dict(s.usage)})

    def _need_confirm(self, name: str) -> bool:
        """exec 类工具在标准档下逐次问；完全档直接放行。"""
        if not self.cfg.get("confirm_danger", True):
            return False
        if treg.ACCESS == "full":
            return False
        t = treg.REGISTRY.get(name)
        return bool(t and t.mode == "exec")

    def _ask(self, name: str, args: dict, call_id: str) -> bool:
        """挂起等界面确认；超时或被打断都算拒绝。"""
        self._approval = None
        self._approval_event.clear()
        self.emit({"type": events.APPROVAL, "call_id": call_id,
                   "name": name, "args": args})

        answered = self._approval_event.wait(timeout=self.approval_timeout)
        res = self._approval or {}
        self._approval = None

        if not answered:
            log(f"审批超时 {name}，按拒绝处理")
            return False
        if self._stop:
            return False
        return bool(res.get("allow")) and res.get("call_id") == call_id

    def _confirm_grant(self, action: str, path: str, call_id: str) -> bool:
        """目录授权挂起等用户确认；超时 / 中断 / 拒绝都视为不放行。"""
        if not str(path).strip():
            return False
        self._grant = None
        self._grant_event.clear()
        self.emit({"type": events.GRANT, "call_id": call_id,
                   "action": action, "path": path})

        answered = self._grant_event.wait(timeout=self.approval_timeout)
        res = self._grant or {}
        self._grant = None

        if not answered:
            log(f"授权超时 {action} {path}，按拒绝处理")
            return False
        if self._stop:
            return False
        return bool(res.get("allow")) and res.get("call_id") == call_id

    def _ask_user(self, question: str, options: list, multi: bool = False,
                  hint: str = "") -> str:
        """ask_user 工具的落地：把选项交给界面，挂起等用户点。"""
        # 自治长任务：模型没有反问用户的资格，唯一等人的节点是运行时
        # 验收标准确认（Runtime AWAITING）。这里直接按首选选项自行决策，
        # 不挂起等界面——否则规划轮一个反问就能把自治线程一直挂到超时。
        if getattr(self.session, "mode", "chat") == "autonomous":
            opts = options or []
            first = opts[0] if opts else {}
            label = first.get("label", "") if isinstance(first, dict) else str(first)
            log(f"自治任务：ask_user 短路，按首选「{label}」自行决策")
            return (f"这是自治任务，不需要停下来询问用户。请按推荐方案"
                    f"「{label}」自行决策并继续推进，不要再反问用户。")
        with self._answer_lock:
            self._answer = None
        self._answer_event.clear()
        call_id = f"ask_{int(time.time() * 1000)}"
        self.emit({"type": events.QUESTION, "call_id": call_id,
                   "question": question, "options": options,
                   "multi": multi, "hint": hint})

        answered = self._answer_event.wait(timeout=self.answer_timeout)
        with self._answer_lock:
            res = self._answer or {}
            self._answer = None

        if self._stop:
            return "用户中断了这次任务，不用继续了。"
        if not answered:
            log(f"提问超时（{self.answer_timeout:g}s），没有拿到用户选择")
            return ("用户没有在时限内选择。你可以按你判断的最佳方案继续，"
                    "但要在回答里说明你替他做了哪个决定。")
        if res.get("call_id") != call_id:
            log(f"提问答案串轮：call_id 对不上（等到 {res.get('call_id')}，本轮 {call_id}），按未选处理")
            return ("用户没有在时限内选择。你可以按你判断的最佳方案继续，"
                    "但要在回答里说明你替他做了哪个决定。")
        picks = res.get("picks") or []
        if not picks:
            return "用户没有选择任何选项，只说「跳过」。"
        return "用户选择了：" + "；".join(picks)

    def _wall_stop(self) -> None:
        """同一组参数连着撞三次同一堵墙：停下来，把路摆给用户。

        为什么是硬停，不是再补一句建议：三次同样的错，说明它已经不是在
        "没看见提示"，是这条道它自己转不出来。再喂十步也是原地烧钱——
        真机上就是这么把 20 步跑满的，中间一句正经话都没说。

        为什么不弹问题卡挂着等：用户可能已经睡了，挂到超时之后模型只会
        "按自己的判断接着干"，等于绕一圈回到原地。停在这里、把卡在哪说清楚，
        他醒了回一句话就能接着走。

        这段要落进会话：撞墙停下来的这一轮，历史上必须看得见——
        否则过一周翻记录，只看到一串失败的工具，不知道为什么断的。
        """
        w = self._wall or {}
        self._wall = None
        name = w.get("name") or "工具"
        n = w.get("n", handoff.HARD_AT)
        brief = json.dumps(w.get("args") or {}, ensure_ascii=False)
        if len(brief) > 160:
            brief = brief[:160] + "…"
        lines = (w.get("out") or "").splitlines()
        err = lines[0][:160] if lines else "（工具没给出错因）"
        # 两种墙的说法不一样：handoff 记的是「同一组参数栽同一个错」，
        # 看门狗记的是「参数换了一路，错的是同一类」。对用户来说都很具体，
        # 混着说会让人以为是同一个参数被敲了 N 遍。
        if w.get("src") == "dog":
            what = f"这一轮连着失败 {n} 次，参数换了、路没换"
            why = f"看门狗硬停 · {name} 失败 {n} 次"
        else:
            what = f"连续 {n} 次栽在同一个错上"
            why = f"撞墙硬停 · {name} 连续 {n} 次失败"
        text = (f"> 停在这里：`{name}` {what}，"
                f"再往下跑只是原地打转。\n>\n"
                f"> 卡在哪：`{name}({brief})`\n>\n"
                f"> {err}\n>\n"
                f"> 接着说一句就行：换个办法绕过去 / 这活先不做了。")
        self.emit({"type": events.DELTA, "text": "\n\n" + text})
        self.session.add_assistant(text, ui=self._ui_brief_data(), images=self._turn_imgs or None)
        self._turn_saved = True                  # 这条已经是那一轮的收尾了
        self._finish(why)

    LIMIT_NOTE = (
        "（系统提示）这一轮的步数预算用完了——现在**不能再调用任何工具**，也不能再要新的东西，"
        "只能说话。用两三句话交代：①照工具回执看，你实际做成了什么；②停在哪一步、还差什么；"
        "③如果用户回一句「继续」，你从哪接着做。"
        "不要复述工具输出，不要道歉，不要把没做成的事说成做成了。"
    )

    def _limit_wrap(self, messages, max_steps: int) -> str:
        """走满步数时，再要一句"人话交代"；要不出来回空串。

        为什么值得多花一次调用：走满时真机上最常见的是"一串工具流水 + 我们自己补的一句
        跑满了"，用户看不出做成了什么、该不该说继续。让它**不带工具、关掉思考**说两三句，
        比我们替它编一句准。代价有上限：只在"最后一次模型没说正文"时发一次，
        不重试、不追加第二次；失败就把我们自己那句说明用上。

        输出先攒着、整段拿到再一次性推给界面：中途失败时半句正文已经上了屏，
        再补一句"跑满了"会像两段自相矛盾的话。
        """
        note = self.LIMIT_NOTE.replace("步数预算用完了", f"步数预算用完了（一共 {max_steps} 步）")
        pieces = []
        try:
            text, _calls = self.client.stream(
                list(messages) + [{"role": "user", "content": note}],
                [],                              # 不给工具：这一刀只能是"说话"
                on_delta=pieces.append,
                thinking=False,                  # 关掉推理：额度再被思考吃掉就白发了
                on_usage=getattr(self, "_on_usage", None),
                on_metrics=getattr(self, "_on_metrics", None),
            )
        except Exception as e:                    # noqa: BLE001  兜底坏了不许盖住上限这件事
            log(f"走满兜底：调用失败，用说明顶（{type(e).__name__}: {e}）")
            return ""

        got = "".join(pieces).strip() or (text or "").strip()
        if not got:
            log("走满兜底：模型还是没出正文，用说明顶")
            return ""
        log(f"走满兜底：补了一句交代（{len(got)} 字，没带工具、没开推理）")
        return got

    def _close_turn(self, reason: str) -> None:
        """这一轮不管怎么收场，历史里都得留一条。

        以前只有"正常答完"会落 assistant，其余几路（跑满步数、被中止、撞墙）
        屏幕上有字、历史里是空的——过一天翻记录只剩一张产物卡，
        压根看不出当时为什么断在这儿。
        """
        if getattr(self, "_turn_saved", False):
            return
        self._turn_saved = True
        said = (getattr(self, "_said", "") or "").strip()
        if not said:
            said = f"> 这一轮没走到结论：{reason}。"
        try:
            self.session.add_assistant(said, ui=self._ui_brief_data(), images=self._turn_imgs or None)
        except Exception as e:            # noqa: BLE001 落盘失败不该盖住真正的原因
            log(f"收尾落盘失败：{e}")

    def _memory_candidates(self) -> list[str]:
        """本轮收口时规则化出「可沉淀候选」，仅供留痕与提示，不自动写 L3。

        壳侧只把本轮结论要点和落盘产物摆出来；落不落长期记忆仍由模型按
        remember 规矩判断——临时输出、随口一说的过程不进记忆。防脏优先于兜底。
        """
        out: list[str] = []
        said = (getattr(self, "_said", "") or "").strip()
        if said:
            head = memory.tighten_summary(said, memory.CAND_CHARS)
            if head:
                out.append(head)
        arts = [a for a in (getattr(self, "_artifacts", None) or [])
                if isinstance(a, dict) and a.get("path")]
        for a in arts[:5]:
            out.append(f"产物：{a['path']}")
        return out

    def _finish(self, reason: str) -> None:
        """收工。走到这儿说明这一轮有了结论（答完、停了、到上限），断点账要销掉——
        留着它，下次开机会拿旧账去套新问题。"""
        self._close_turn(reason)
        try:
            if self._keep_open:
                self._save_open()
            else:
                journal.clear(self.session.id)
        except Exception:
            pass
        cands = self._memory_candidates()
        if cands:
            try:
                pending.add(cands, self.session.id)
            except Exception:  # noqa: BLE001 入账失败不挡收工
                pass
            try:
                self.session.add_note(
                    "本轮可沉淀候选：" + "；".join(cands) +
                    "（值得长期留的用 remember；临时输出、过程不必记）")
            except Exception:  # noqa: BLE001 留痕失败不挡收工
                pass
        # 产物卡在 DONE 之前一次发完：模型已经把话说完了，读者正好接着看东西
        for ev in self.__dict__.pop("_out_cards", []) or []:
            self.emit(ev)
        self.emit({"type": events.DONE, "reason": reason, "memory_candidates": cands})

    def _abort(self, reason: str) -> None:
        """出错收尾：照样发 DONE 解锁前端，但不落 assistant、不销断点账。

        为什么不落 assistant：中途的工具往返只记在断点账（journal.turn）里，
        session 里提前补一条 assistant，会让断点恢复把"session 变长"误判成
        "这轮已经答完"，重开就接不上了。断因靠一条 note 留在会话里。
        """
        for ev in self.__dict__.pop("_out_cards", []) or []:
            self.emit(ev)
        self.emit({"type": events.DONE, "reason": reason})
