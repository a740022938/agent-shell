"""场景档：这一轮先挂哪几组工具，看用户这句话像什么活。

这一刀的来由：工具到了 102 件（内置 62 + MCP 40），全平铺等于让模型每轮
自己从一桌子扳手里挑；云模型只是费 token，本机 35B 是真的会挑花眼。
省 token 是顺带的，主要是**少让它看见**。

这里卡七件事：
  1. 十个场景的词能认出场景；
  2. 场景里写的组名必须真实存在（写错等于白挂，这条最容易悄悄坏）；
  3. meta / ask / plan 永远在（少了元工具，模型就唤不回挂起的组）；
  4. 挂的组数有上限，多场景命中不会越挂越多；
  5. 一个都没命中就退回基础组，不硬猜；
  6. tools.lazy=false 全量、tools.scene=false 老行为，开关都得真的管用；
  7. 接进 Agent 之后，一句桌面话挂上来的是 desktop，不是 fs。
"""
import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import config, presets  # noqa: E402
from core import tools  # noqa: E402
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
        print(f"  !!  {name}   {extra}")


def cfg_of(**tools_kw):
    c = {"provider": "local", "providers": {"local": {}}}
    if tools_kw:
        c["tools"] = dict(tools_kw)
    return c


def main() -> int:
    cfg = cfg_of()

    print("— 十个场景各自认得出 —")
    # 每个场景挑两个「别的场景不会同时命中」的词，验它确实被认出来
    samples = {
        "desk": "在输入框里打字",
        "file": "把文件夹里的 docx 改名",
        "av": "给这个视频抽帧",
        "web": "搜一下显卡行情",
        "browser": "在浏览器里登录这个网站",
        "code": "写个 python 脚本",
        "flow": "这个流程以后每次都这样，回放一遍",
        "job": "放后台盯着，跑完告诉我",
        "memory": "记住我以后都用 D 盘",
        "image": "帮我画一张猫咪头像",
        "system": "这台机器什么显卡",
        "brewing": "看一眼酿酒车间这锅发酵到哪了",
    }
    for sc in presets.SCENES:
        g, names = presets.pick(samples[sc["key"]], cfg)
        chk(f"{sc['name']} 认得出来", sc["name"] in names, f"拿到 {names}")
        want = set(sc["groups"])
        chk(f"{sc['name']} 组挂上了", want <= (g or set()), f"缺 {sorted(want - (g or set()))}")

    print("— 组名必须真实存在 —")
    real = set(treg.groups())
    # mcp:xxx 那几组要等 MCP 服务连上才注册，这份测试只装内置工具，
    # 所以按 server 名核对：配置里写了这个服务，组名就算数。
    servers = set((config.load().get("mcp") or {}).get("servers") or {})
    bad = set()
    for sc in presets.SCENES:
        for grp in sc["groups"]:
            if grp.startswith("mcp:"):
                if grp.split(":", 1)[1] not in servers:
                    bad.add(f"{sc['key']}:{grp}")
            elif grp not in real:
                bad.add(f"{sc['key']}:{grp}")
    for grp in presets.BASIC:
        if grp not in real:
            bad.add(f"BASIC:{grp}")
    chk("场景与基础组里没有写错的组名", not bad, f"不认识：{sorted(bad)}")
    chk("mcp 组带前辍", all(g.startswith("mcp:") for g in real if ":" in g), "")

    print("— 三组底座永远在 —")
    for text in ("点开记事本打字", "抽帧", "今天就到这吧"):
        g, _ = presets.pick(text, cfg)
        chk(f"「{text[:8]}」带上了 meta/ask/plan", set(presets.BASIC) <= g, f"拿到 {sorted(g or [])}")

    print("— 挂的组数有上限 —")
    noisy = ("屏幕上打开浏览器登录网页填表下单，搜一下 python 脚本报错，"
             "把文件夹里的视频抽帧改名，放后台盯着跑完告诉我，记住以后都这样，什么显卡")
    g, names = presets.pick(noisy, cfg)
    chk(f"多场景一起命中也不超过 {presets.MAX_GROUPS} 组",
        len(g or set()) <= presets.MAX_GROUPS, f"挂了 {len(g or set())} 组：{sorted(g or [])}")
    chk("上限之内还是挂上了东西", len(g or set()) > len(presets.BASIC), f"{names}")

    print("— 没认出场景就退回基础组 —")
    lazy = config.lazy_groups(cfg)
    g, names = presets.pick("嗯，继续", cfg)
    chk("没命中用基础组", set(g or []) == set(lazy) and not names, f"{names} / {sorted(g or [])}")
    g, names = presets.pick("", cfg)
    chk("空话也用基础组", set(g or []) == set(lazy) and not names, "")
    weak_name, names = presets.pick("写个", cfg)
    chk("「写个」这种虚词单独出现不算命中 file", "文件与文档" not in names, f"{names}")

    print("— 开关真的管用 —")
    g, names = presets.pick("点开记事本打字", cfg_of(lazy=False))
    chk("tools.lazy=false 返回全量（None）", g is None and not names, f"{g}")
    g, names = presets.pick("点开记事本打字", cfg_of(scene=False))
    chk("tools.scene=false 退回基础组", set(g or []) == set(lazy) and not names, f"{sorted(g or [])}")
    g, names = presets.pick("点开记事本打字", cfg_of(lazy=["fs"]))
    chk("tools.lazy 自定义清单照它走，场景只往上加",
        set(config.lazy_groups(cfg_of(lazy=["fs"]))) == {"fs"}
        and {"fs", "desktop"} <= (g or set()), f"{sorted(g or [])}")

    print("— 一句话里有两件事，两组都挂 —")
    g, names = presets.pick("把这个视频抽帧，然后放到桌面", cfg)
    chk("音视频 + 桌面操作都认出来", {"音视频", "桌面操作"} <= set(names), f"{names}")
    chk("fs 和 desktop 都在", {"fs", "desktop"} <= (g or set()), f"{sorted(g or [])}")

    print("— 执行档常驻：命中别的场景也不被收起 —")
    # 早年命中 file/web 场景会把 shell 整组剔掉，模型手里只剩读写，只能绕。
    g, _ = presets.pick("把这个文件夹里的文件按类型整理一下", cfg)
    chk("整理文件时 shell 仍在", "shell" in (g or set()), f"{sorted(g or [])}")
    g, _ = presets.pick("帮我搜一下这个资料下载下来", cfg)
    chk("联网查资料时 shell 仍在", "shell" in (g or set()), f"{sorted(g or [])}")

    print("— 关键词归位：装软件 / 定时 不再串到联网组 —")
    g, names = presets.pick("帮我下载一个软件装上", cfg)
    chk("装软件认出本机状况场景", "本机状况" in names, f"{names}")
    chk("装软件挂上 shell", "shell" in (g or set()), f"{sorted(g or [])}")
    g, names = presets.pick("每天早上九点帮我盯一下这个网页", cfg)
    chk("每天定时认出后台长任务场景", "后台长任务" in names, f"{names}")
    chk("定时任务挂上 job", "job" in (g or set()), f"{sorted(g or [])}")
    g, names = presets.pick("帮我画一张猫咪头像当配图", cfg)
    chk("出图认出本地出图场景", "本地出图" in names, f"{names}")
    chk("出图挂上 image 组", "image" in (g or set()), f"{sorted(g or [])}")

    print("— 酒味的话，beer 插头先挂手上 —")
    # 这条不是省 token，是省一步：外挂组不在底座里，认不出来就得模型自己
    # 想起来 enable_group，实测第一句常常先走一趟弯路。
    for text in ("看看酿酒车间现在怎么样", "第 27 批发酵到哪了", "这锅该测什么"):
        g, names = presets.pick(text, cfg)
        chk(f"「{text[:8]}」挂上 mcp:beer", "mcp:beer" in (g or set()), f"{names} / {sorted(g or [])}")
    g, names = presets.pick("看看酿酒车间现在怎么样", cfg)
    chk("酒味的话点出酿酒场景", "虚拟酿酒车间" in names, f"{names}")
    g, names = presets.pick("这轮按酿酒来", cfg)
    chk("「按酿酒来」也能强制改档", "mcp:beer" in (g or set()), f"{names} / {sorted(g or [])}")
    g, names = presets.pick("今天天气不错，嗯继续", cfg)
    chk("没酒味的话不会硬挂 beer", "mcp:beer" not in (g or set()), f"{sorted(g or [])}")

    print("— 取哪句话：最近两句 —")
    msgs = [
        {"role": "user", "content": "帮我把这个视频抽帧"},
        {"role": "assistant", "content": "好的，抽到哪个目录？"},
        {"role": "user", "content": "嗯，放到桌面"},
    ]
    got = presets.ask_text(msgs)
    chk("两句原话都取到", "抽帧" in got and "桌面" in got, got)
    chk("不掺助手的话", "好的" not in got, got)
    chk("只看最近一句也能限住", presets.ask_text(msgs, look_back=1) == "嗯，放到桌面",
        presets.ask_text(msgs, look_back=1))
    chk("空会话给空串", presets.ask_text([]) == "" and presets.ask_text(None) == "", "")
    multi = [{"role": "user", "content": [{"type": "text", "text": "把这段"},
                                          {"type": "image", "id": "x"}]}]
    chk("多段 content 也能取文字", presets.ask_text(multi) == "把这段", presets.ask_text(multi))

    print("— explain 说人话 —")
    chk("命中时点出场景", "桌面操作" in presets.explain("点开记事本打字", cfg), presets.explain("点开记事本", cfg))
    chk("没命中时说明用基础组", "基础组" in presets.explain("嗯", cfg), presets.explain("嗯", cfg))
    chk("全量时说明关了懒加载", "全量" in presets.explain("点开记事本", cfg_of(lazy=False)), "")

    print("— 一句话就能改档 —")
    g, names = presets.pick("这轮按桌面来，打开记事本打字", cfg)
    chk("「按桌面来」直接挂 desktop/ui", {"desktop", "ui"} <= (g or set()), f"{names} / {sorted(g or [])}")
    chk("强制档只有它那一组加底座（不多挂）",
        not ({"code", "web"} & (g or set())), f"{sorted(g or [])}")
    chk("强制档的名字点明是「指定」", any(n.startswith("指定·") for n in names), names)
    chk("explain 说是你指定的", "你指定的" in presets.explain("这轮按桌面来", cfg),
        presets.explain("这轮按桌面来", cfg))
    g, names = presets.pick("统一走音视频", cfg)
    chk("「统一走音视频」也认", {"fs"} <= (g or set()) and "音视频" in str(names), names)
    g, names = presets.pick("按浏览器来，帮我登录", cfg)
    chk("浏览器档把 mcp:browser 也挂上", "mcp:browser" in (g or set()), f"{sorted(g or [])}")
    g, names = presets.pick("用文件管理器把名字改一下", cfg)
    chk("顺口一句「用文件管理器」不算强制（按关键词认就行）",
        not any(n.startswith("指定·") for n in names), names)
    chk("空话不会被当成强制", presets.forced("") == [] and presets.forced("嗯，继续") == [],
        presets.forced("嗯，继续"))

    print("— 接进 Agent —")
    from core.agent import _groups_for  # noqa: E402
    from core.session import Session  # noqa: E402

    sess = Session()
    sess.messages.append({"role": "user", "content": "屏幕上那个记事本窗口，帮我在输入框里打字"})
    got = _groups_for(cfg, sess)
    chk("桌面话挂上 desktop", "desktop" in (got or set()), f"{sorted(got or [])}")
    chk("桌面话不挂文件/音视频场景组", not ({"doc", "av"} & (got or set())),
        f"{sorted(got or [])}")
    sess.messages.append({"role": "user", "content": "嗯，继续"})
    chk("接续的短句跟着上一句走", "desktop" in (_groups_for(cfg, sess) or set()), "")
    empty = Session()
    chk("空会话退回基础组", set(_groups_for(cfg, empty) or set()) == set(lazy), "")

    print("— 实际少下发多少 —")
    treg.set_active(None)
    full = len(treg.schemas())
    treg.set_active(presets.pick("点开记事本打字", cfg)[0])
    one = len(treg.schemas())
    treg.set_active(lazy)
    base = len(treg.schemas())
    treg.set_active(None)
    chk(f"全量 {full} 件 > 基础 {base} 件 > 场景 {one} 件", full > base > one > 0, f"{full}/{base}/{one}")
    chk("场景档至少省下四成工具", one * 10 <= full * 6, f"场景挂在 {one} 件 / 全量 {full} 件")

    print(f"\n{PASS} 过 / {FAIL} 挂")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
