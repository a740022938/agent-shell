"""手机端加一层路由与二级页（#66）。

现场：手机端一直是「单页 + 4 个 tab 切换」，没有地址。用户提的升级是微信
「发现」那种——每个 tab 点开还有一层列表、再点一行进功能页。要落这件事，
**先补路由再谈页面**：没有 hash，Android 的返回键 / 侧滑会把整个页面退出去，
从二级页根本回不来。

这一刀的口径：

  一级页（4 个 tab 不动）：对话 / 任务 / 产物 / 我的
  二级页：chat/sessions、me/host、me/engine、me/appearance、me/read、me/about
  · 进二级页用 push（返回键能退回来）；切一级 tab 用 replaceState（tab 不留历史堆）
  · 二级页收起底栏，返回靠左上角「‹」与手机返回键
  · 原来「我的」页那 6 张卡一张没删，只搬进各自二级页，id 全照旧

不起壳、不联网：只断言源文件形状与路由表本身。
"""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

V2 = ROOT / "core" / "phone" / "static" / "v2"
page = (V2 / "index.html").read_text(encoding="utf-8")
js = (V2 / "js" / "app.js").read_text(encoding="utf-8")
css = (V2 / "css" / "app.css").read_text(encoding="utf-8")

checks = []


def check(name, ok, detail=""):
    checks.append(bool(ok))
    print(("  OK  " if ok else "  FAIL") + f" {name}" + (f" — {detail}" if detail else ""))


# ---------- 1) 视图与分组列表 ----------

SUB_VIEWS = ["sessions", "me-host", "me-engine", "me-appearance", "me-read", "me-about"]
for v in SUB_VIEWS:
    check(f"#66 有二级页视图 data-view={v}", f'data-view="{v}"' in page)

check("#66 一级页仍是那 4 个 tab（没加第 5 个）",
      len(re.findall(r'class="tab(?: on)?" data-tab="', page)) == 4,
      len(re.findall(r'class="tab(?: on)?" data-tab="', page)))

GOALS = ["me/host", "me/engine", "me/appearance", "me/read", "chat/sessions", "me/about"]
for g in GOALS:
    check(f"#66 分组列表里有去 {g} 的一行", f'data-go="{g}"' in page)

check("#66 一级页按分组标题排（不是卡片一路堆）",
      page.count('class="list-h"') >= 4, page.count('class="list-h"'))
check("#66 每行都有 ›（入口感）", 'class="arw"' in page)
check("#66 二级页有返回键", page.count('data-back="1"') >= len(SUB_VIEWS))
check("#66 对话页顶上有会话入口", 'data-go="chat/sessions"' in page.split('data-view="chat"')[1][:600])

# ---------- 2) 老卡一张没丢，只是搬家 ----------

MOVED = {
    "themeSeg": "me-appearance", "themeNote": "me-appearance",
    "readNote": "me-read", "readSrc": "me-read", "readRate": "me-read",
    "readVoice": "me-read", "readAuto": "me-read",
    "sessSearch": "sessions", "sessList": "sessions", "newSess": "sessions",
    "engList": "me-engine", "engFetch": "me-engine",
    "hostNote": "me-host",
}
for mid, view in MOVED.items():
    seg = page.split(f'data-view="{view}"')
    check(f"#66 {mid} 搬到了 {view}", len(seg) > 1 and f'id="{mid}"' in seg[1].split("</section>")[0])

# ---------- 3) 路由本身 ----------

check("#66 有路由表 ROUTE_VIEW", "const ROUTE_VIEW" in js)
check("#66 有 view→tab 对照（返回时高亮用）", "const VIEW_TAB" in js)
check("#66 地址是唯一真源（读 location.hash）", "location.hash" in js and "function routePath" in js)
check("#66 手机返回键能走（hashchange 重画）", 'addEventListener("hashchange"' in js)
check("#66 进二级页用 push（返回键才退得回来）",
      'location.hash = "#/" + p;' in js)
check("#66 切一级 tab 用 replaceState（底栏不留历史堆）",
      "history.replaceState(null, \"\", \"#/\" + p)" in js)
check("#66 返回键先退历史、没历史才落 tab 首页",
      "history.back()" in js and "VIEW_TAB[ROUTE_VIEW[routePath()]" in js)
check("#66 点击收口一处（data-go / data-back / data-new 委托）",
      'closest("[data-go],[data-back],[data-new]")' in js)
check("#66 二级页收起底栏", 'body[data-sub="1"] .foot' in css)
check("#66 路由不写死颜色（骨架只认 var）",
      "二级页 / 列表（#66" in css
      and "#" not in css.split("二级页 / 列表（#66")[1].split("body[data-sub")[0])

# ---------- 4) 原来那几条「进页才拉」的口径没丢 ----------

check("#66 任务页：进页才拉 + 看着才定时刷",
      'view === "tasks"' in js and "startTaskTick()" in js and "stopTaskTick()" in js)
check("#66 产物页：进页才拉", 'view === "products"' in js and "loadArts()" in js)
check("#66 引擎页：进页才探一次", 'view === "me-engine"' in js and "loadEnginePage(true)" in js)  # #67 改名：这一趟连显卡与模型一起读
check("#66 会话页：进来先对一次快照", 'view === "sessions"' in js and "scheduleRefresh()" in js)
check("#66 起的页仍按 hash 落（书签/外链可用）", "paintRoute(ROUTE_VIEW[start]" in js)

print()
if all(checks):
    print(f"手机端路由与二级页测试：{len(checks)} 通过 / 0 失败")
else:
    print(f"失败 {checks.count(False)} 项 / 共 {len(checks)}")
    sys.exit(1)
