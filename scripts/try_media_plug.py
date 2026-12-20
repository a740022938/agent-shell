"""真机验收：多媒体工具箱插头。

跑法：venv\\Scripts\\python.exe scripts\\try_media_plug.py

验两件事：
1. 起程序那套加载流程后，mcp:media 的工具真进了工具表（数量 + 必填项对不对）
2. 真跑一次轻功能（裁边框，纯 PIL 几秒），产物路径能抓回来

不碰显存、不动 config：输入图造在临时目录，跑完连目录一起删。
"""
import os
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)

from core import config, mcp, tools                      # noqa: E402

ok = fail = 0
fails = []


def chk(name, cond, extra=""):
    global ok, fail
    if cond:
        ok += 1
        print("  ok  " + name)
    else:
        fail += 1
        fails.append(name)
        print("  FAIL " + name + (f"  {extra}" if extra else ""))


cfg = config.load()
servers = (cfg.get("mcp") or {}).get("servers") or {}
if "media" not in servers:
    print("还没插上多媒体工具箱。先到「设置 → 插头 → ＋ 添加插头」插一个，或者：")
    print("  venv\\Scripts\\python.exe -c \"import sys;sys.path.insert(0,r'D:\\\\agent-shell');"
          "from core import config,mcpcfg;from ui.dialogs.mcp_manage import PRESETS;"
          "c=config.load();s=mcpcfg.servers_of(c);sp=mcpcfg.default();"
          "sp.update(PRESETS['media']['spec']);s['media']=mcpcfg.clean(sp);"
          "c.setdefault('mcp',{})['servers']=s;config.save(c)\"")
    sys.exit(1)

print("— 加载 —")
mgr = mcp.Manager()
errs = mgr.load(cfg, config.DATA_DIR / "logs")
chk("加载没报错", not errs, errs)

mine = {n: t for n, t in tools.REGISTRY.items() if t.group == "mcp:media"}
chk("mcp:media 挂上了工具", bool(mine), "一个都没有")
chk("正好 10 个（12 页减 2 个 dev 页）", len(mine) == 10, len(mine))
chk("名字都带前缀", all(n.startswith("mcp__media__") for n in mine), list(mine)[:3])

short = {n.rsplit("__", 1)[-1]: t for n, t in mine.items()}
chk("配音在", "tts_speak" in short, list(short))
chk("音乐在", "music_make" in short, list(short))
chk("视频超分在", "video_upscale" in short, list(short))

t = short.get("tts_speak")
if t:
    need = (t.parameters or {}).get("required") or []
    chk("配音的必填只有台词", need == ["text"], need)
    chk("描述里说了耗时", "耗时" in (t.description or ""), (t.description or "")[:60])
    chk("描述里带目录前缀", "[多媒体工具箱·配音]" in (t.description or ""),
        (t.description or "")[:40])
    chk("默认权限是标准档", t.mode == "write", t.mode)
else:
    chk("配音的必填只有台词", False, "没有这个工具")

t2 = short.get("image_trim")
if t2:
    sch = (t2.parameters or {}).get("properties") or {}
    chk("裁边框要输入图", "in" in sch, list(sch))
    chk("边框类型给成枚举", sch.get("mode", {}).get("enum") == ["auto", "black", "white"],
        sch.get("mode"))
else:
    chk("裁边框要输入图", False, "没有这个工具")

print("— 真跑一次裁边框 —")
tmp = Path(tempfile.mkdtemp(prefix="plugtest-"))
try:
    from PIL import Image, ImageDraw                   # noqa: PLC0415

    src = tmp / "白边图.png"
    im = Image.new("RGB", (800, 600), (255, 255, 255))
    ImageDraw.Draw(im).rectangle([120, 90, 680, 510], fill=(30, 30, 30))
    im.save(src)
    out = tmp / "out"

    # 走模型实际走的那条路：注册表里的 func。参数名里有 in（Python 关键字），
    # 只能靠 **dict 传
    func = tools.REGISTRY["mcp__media__image_trim"].func
    text = func(**{"in": str(src), "outdir": str(out), "fresh": True})
    is_err = text.startswith("（工具报错）")
    chk("调用没报错", not is_err, text[:120])
    chk("回执里有产物", "产物" in text, text[:160])
    pngs = list(out.glob("*.png")) if out.exists() else []
    chk("文件真落地了", bool(pngs), str(out))
    if pngs:
        w, h = Image.open(pngs[0]).size
        chk("白边真被裁了（800×600 → 约 560×420）", 540 <= w <= 580 and 400 <= h <= 440,
            (w, h))
        chk("回执里写的就是这个路径", str(pngs[0]) in text, text[:200])

    # 跨进程、跨 venv，标记还能对上——这一条断了，多媒体产物就一张卡都出不来
    from core import artifacts as art                # noqa: PLC0415

    chk("回执里带了 __ART__ 标记", "__ART__" in text, text[-200:])
    picked = art.pick(text)
    chk("标记能被挑成卡", len(picked) == 1, picked)
    if picked:
        chk("认得是图", picked[0]["kind"] == "image", picked[0])
        chk("大小是真实字节", picked[0]["size"] > 0, picked[0]["size"])
    chk("回灌给模型的文本里没有标记", "__ART__" not in art.strip(text), "剥不干净")
finally:
    shutil.rmtree(tmp, ignore_errors=True)

mgr.close()

print()
print(f"多媒体工具箱插头 {ok}/{ok + fail}" + ("" if not fail else f"，失败：{fails}"))
sys.exit(0 if not fail else 1)
