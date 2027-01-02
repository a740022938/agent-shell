"""手机端 v2 的形状护栏：颜色只有一个来源、资源只有一份清单、旧页不许被偷换。

为什么钉这些：

* **颜色**——老内联页 `page.py` 里手写的那 33 处十六进制色（待修 #19）就是没人拦着长出来的；
  v2 起颜色只能来自 `core/tokens.py` 生成的 `css/tokens.css`，页面里手写一个 `#xxxxxx`
  这里就红。
* **三档**——设置里的「跟随系统 / 暗色 / 浅色」是三条 CSS 分支，少一条就有一档点不动。
* **离线**——手机和电脑在同一个局域网，页面不许引任何 CDN，否则断网就白屏。
* **清单**——`v2_asset` 只吐白名单里的后缀、不许穿越目录；这条是安全闸，不是洁癖。
* **接线**——S9-2 起这一页真的会说话，能发的五个口子和事件流的 `since` 游标
  一断就哑，所以拿源码锚点钉住。
"""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.phone.static import MIME, V2, v2_asset, v2_page     # noqa: E402

PASS = FAIL = 0
# v2 里所有会被浏览器执行/渲染的文件（tokens.css 是生成物，单独比）
FILES = ("index.html", "css/app.css", "js/md.js", "js/app.js", "js/api.js")


def ok(cond, what, detail=None):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ok  {what}")
    else:
        FAIL += 1
        print(f"  FAIL {what}" + (f"  [{detail}]" if detail else ""))


# 只认「像颜色的 #」：6/8/3 位十六进制。#input / #toast 这类 id 选择器不会命中
# （i、t、o、s 不是十六进制字符），所以不用为它们写例外。
HEX = re.compile(r"#(?:[0-9a-fA-F]{8}|[0-9a-fA-F]{6}|[0-9a-fA-F]{3})\b")
RGB = re.compile(r"\b(?:rgba?|hsla?)\s*\(", re.I)
# 只认「真的去外面取东西」：src= / href= / url( 后面跟 http(s)。
# md.js 里那条解析链接的正则不算外链——它不是去取东西，是认得链接长什么样。
EXTERNAL = re.compile(r"""(?:src|href)\s*=\s*["']?https?://|url\(\s*["']?https?://""", re.I)
BLOCK = re.compile(r"/\*.*?\*/", re.S)


def read(rel: str) -> str:
    return (V2 / rel).read_text(encoding="utf-8")


print("v2 页面在")
page = v2_page()
ok(page.lstrip().startswith("<!DOCTYPE"), "以 <!DOCTYPE 开头")
for mark in ("/v2/css/tokens.css", "/v2/css/app.css", "/v2/js/api.js",
             "/v2/js/md.js", "/v2/js/app.js"):
    ok(mark in page, f"引了 {mark}")
ok(page.index("/v2/js/api.js") < page.index("/v2/js/md.js") < page.index("/v2/js/app.js"),
   "脚本顺序 api → md → app（MD 必须先于 app 就位）")
for tab in ("对话", "任务", "产物", "我的"):
    ok(f">{tab}<" in page, f"底部 Tab 有「{tab}」")
ok('data-theme="auto"' in page, "html 上默认 data-theme=auto（跟随系统）")
for pref in ("auto", "dark", "light"):
    ok(f'data-pref="{pref}"' in page, f"外观三档有「{pref}」按钮")
ok('id="jump"' in page, "有「↓ 最新」按钮（往上翻时不抢滚动）")
ok('id="stop"' in page, "有「停下」按钮（跑着的时候替换发送）")

print("颜色只有一个来源")
ok("#" in read("css/tokens.css"), "tokens.css 里确实有颜色（生成成功）")
gen_path = ROOT / "scripts" / "dev" / "gen_phone_tokens.py"
ok(gen_path.is_file(), "生成脚本在 scripts/dev/gen_phone_tokens.py")

sys.path.insert(0, str(gen_path.parent))
import importlib.util                                        # noqa: E402

spec = importlib.util.spec_from_file_location("gen_phone_tokens", gen_path)
gen = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gen)
want = gen.render()
got = read("css/tokens.css")
ok(want == got, "tokens.css 与 core/tokens.py 生成结果逐字一致",
   "重跑 scripts/dev/gen_phone_tokens.py" if want != got else None)

print("三档配色都在 tokens.css 里")
tok = got
ok(":root {" in tok, "有 :root（浅色兜底）")
ok("@media (prefers-color-scheme: dark)" in tok, "有 prefers-color-scheme（跟随系统）")
ok('html[data-theme="auto"]' in tok, "auto 档真的接在媒体查询里")
ok('html[data-theme="dark"]' in tok, "dark 档能定死")
ok("--c-bg:" in tok and "--c-accent:" in tok, "关键颜色变量都在")

print("页面里不许手写颜色")
# 先剥掉块注释：注释里提到「不许写 #xxx」这种话本身不该算违规。
# （JS 里的行注释没剥——那里面要是写了颜色，也值得看一眼。）
for rel in FILES:
    text = BLOCK.sub("", read(rel))
    hits = HEX.findall(text)
    ok(not hits, f"{rel} 无十六进制色" + (f"（{hits[:3]}）" if hits else ""))
    hits = RGB.findall(text)
    ok(not hits, f"{rel} 无 rgb()/hsl()" + (f"（{hits[:3]}）" if hits else ""))

print("不许引 CDN（断网也要能开）")
for rel in FILES:
    text = read(rel)
    hits = EXTERNAL.findall(text)
    ok(not hits, f"{rel} 无外链" + (f"（{hits[:2]}）" if hits else ""))

print("静态资源闸门")
got_css = v2_asset("css/app.css")
ok(bool(got_css) and got_css[1].startswith("text/css"), "能读 css/app.css 且 mime 对")
got_js = v2_asset("js/md.js")
ok(bool(got_js) and got_js[1].startswith("text/javascript"), "能读 js/md.js 且 mime 对")
ok(v2_asset("../server.py") is None, "挡住 ../ 穿越")
ok(v2_asset("js/../../server.py") is None, "挡住深层穿越")
ok(v2_asset("/etc/passwd") is None, "挡住绝对路径")
ok(v2_asset("js") is None, "目录不算资源")
ok(v2_asset("js/nope.js") is None, "不存在的文件给 None")
ok(v2_asset("") is None, "空路径给 None")
(Path(V2) / "x.py").write_text("boom", encoding="utf-8")
ok(v2_asset("x.py") is None, ".py 不在 MIME 白名单里，吐不出去")
(Path(V2) / "x.py").unlink()
ok(".py" not in MIME and ".pem" not in MIME, "白名单里没有 .py / .pem")

print("态势带的两个数 + 事件流游标")
from core.phone import remote as remote_mod                    # noqa: E402

RA = remote_mod.RemoteAgent
ok(all(hasattr(RA, n) for n in ("pending_count", "running_count")), "RemoteAgent 有这两个属性")
ok(isinstance(RA.pending_count, property), "pending_count 是属性")
ok(isinstance(RA.running_count, property), "running_count 是属性")
ok(isinstance(RA.last_seq, property), "last_seq 是属性（事件流 since 用）")
ok("question" in RA._WAITING and "approval" in RA._WAITING and "grant" in RA._WAITING,
   "待批三类都记账")
ok("done" in RA._TURN_END and "error" in RA._TURN_END, "一轮结束会清账")

srv = (ROOT / "core" / "phone" / "server.py").read_text(encoding="utf-8")
ok('"pending_count"' in srv and '"running_count"' in srv, "/api/state 带这两个数")
ok('"seq": r.last_seq' in srv, "/api/state 带 seq 游标")
ok('q.get("since")' in srv, "/events 认 since 参数（不回填旧事件）")
ok('"/v2"' in srv or 'path in ("/v2", "/v2/")' in srv, "有 /v2 路由")
ok("_v2_file" in srv, "有 v2 静态文件处理")
ok("If-None-Match" in srv and "ETag" in srv, "带 ETag 与 304 回源校验")

print("对话链路接线（S9-2）")
app_js = read("js/app.js")
for ep in ('"/api/chat"', '"/api/approval"', '"/api/answer"', '"/api/grant"', '"/api/stop"'):
    ok(ep in app_js, f"app.js 会打 {ep}")
for kind in ("delta", "reasoning", "tool_call", "tool_result", "question",
             "approval", "grant", "artifact", "image", "note", "error", "done"):
    ok(f'case "{kind}"' in app_js, f"app.js 处理 {kind} 事件")
ok("markSeen" in app_js, "按 seq 去重（断线重连不重放）")
ok("since: since" in app_js, "首次连 /events 带 since")
ok('"/file/"' in app_js, "图片/附件走 /file/<token>")
ok("MD.md(" in app_js and "MD.esc(" in app_js, "气泡走 MD 渲染、文本走 MD.esc")

# 发图（S9-3 第一刀）：选图 → 本地预览 → /api/attach 换 id → 发送带 id
ok('id="file"' in page and 'type="file"' in page, "页面有选图用的 file 输入")
ok('id="thumbs"' in page, "页面有待发图片条")
ok('"/api/attach"' in app_js, "app.js 会打 /api/attach")
ok("readAsDataURL" in app_js, "选好的图读成 data URL")
ok("createObjectURL" in app_js, "本地预览走 objectURL（不占服务端往返）")
ok("images: ids" in app_js, "发送时带 images: ids")
ok("pendingImgs" in app_js and "renderThumbs" in app_js, "待发图片能移除、能重排")
ok("imagesBox(imgs, true)" in app_js, "刚发的图用本地地址画，历史用 /file/")

# 上传失败不许再静默（2026-12-31 真机：图一张没到、界面只说「没传上去」、日志一个字没有）。
# 服务端逐张给原因 + 写日志，手机端照原话显示——两半都得钉住，只改一半等于没改。
SERVER_PY = (ROOT / "core" / "phone" / "server.py").read_text(encoding="utf-8")
ok("failed.append" in SERVER_PY, "/api/attach 逐张记下失败原因")
ok('"failed": failed' in SERVER_PY, "失败清单随响应回给手机端")
ok("手机上传 %d 张没落盘" in SERVER_PY, "没落盘要在日志里留一笔")
ok("bad.reason" in app_js, "手机端照服务端的原话显示，不一律「没传上去」")

# 任务页（S9-3 第二刀）：/api/auto 摊成 跑着 / 等你确认 / 结束
ok('id="taskList"' in page and 'id="taskEmpty"' in page, "任务页有列表容器与空态")
ok('"/api/auto"' in app_js, "任务页读 /api/auto")
ok("T_STATE" in app_js and '"awaiting"' in app_js, "状态名做了中文对照")
ok("agoText" in app_js, "任务卡显示相对时间")
ok('view === "tasks"' in app_js and "loadTasks()" in app_js, "切到任务页才拉（#66 起按 route 的 view 判）")
ok("startTaskTick" in app_js and "stopTaskTick" in app_js, "看着才定时刷、切走就停")
ok('id="artList"' in page and 'id="artEmpty"' in page, "产物页有列表容器与空态")
ok("loadArts" in app_js and 'view === "products"' in app_js, "切到产物页才拉（#66 起按 route 的 view 判）")
ok("isImgArt" in app_js and "A_IMG_RE" in app_js, "图与文件分开渲染")
ok("ui.arts" in app_js, "历史产物从 ui.arts 里取")
ok("cur.artifacts" in app_js, "在跑任务的产物排最前")
ok("seen[a.file]" in app_js, "同一个文件只列一次")
ok('"/api/auto/task?id="' in app_js, "任务卡点开走 /api/auto/task")
ok("toggleTaskDetail" in app_js, "任务卡能展开/收起详情")
ok("function artsInto" in app_js, "产物渲染抽成一份，产物页与任务详情共用")
ok("d.goal" in app_js and "d.acceptance" in app_js, "详情显示目标与验收判据")
ok("readAsDataURL" in app_js and "offsetTop" in app_js, "视口同时跟 offsetTop 与 height")
ok('input.addEventListener("focus"' in app_js, "焦点后 320ms 再修一次视口")

md_js = read("js/md.js")
ok("window.MD" in md_js, "md.js 导出 window.MD")
ok("function esc(" in md_js, "md.js 自带 esc（先转义再内联）")
ok("function md(" in md_js, "md.js 有 md()")
ok("esc(buf.join" in md_js, "代码块内容先 esc 再进 <pre>")

css = read("css/app.css")
for cls in (".bubble", ".msg.me", ".tool-flow", ".card.q", ".opts", ".opt",
            ".acts", ".act.primary", ".reason", ".code", ".jump", ".send.stop",
            ".thumbs", ".thumb", ".thumb .rm",
            ".tsec", ".tcard", ".tstate",
            ".agrid", ".acell", ".alist", ".aitem", ".aname", ".asize",
            ".tdetail", ".tgoal", ".taccept", ".tcard.tap"):
    ok(cls in css, f"app.css 有 {cls}")

# 键盘顶飞（#22）：只缩高度、不挪位置 —— 高度跟 --vvh，top 写死 0，
# 布局视口被推走就顶回 0。早先的 --vtop 双补偿已在真机上证明会跳飞，不许回潮。
ok("--vvh" in app_js and "--vvh" in css, "键盘：高度走 --vvh（两端都有）")
ok("--vtop" not in app_js, "键盘：不再把 offsetTop 写进 CSS 变量（去双补偿）")
ok('top: var(--vtop' not in css, "键盘：.app 不再用 --vtop 定位")
ok("window.scrollTo(0, 0)" in app_js, "键盘：布局视口被推走时顶回 0")
ok("scrollIntoView" in app_js and 'block: "nearest"' in app_js,
   "键盘：兜底用 scrollIntoView nearest，不整页滚")

# 派活 + 任务动作（S9-6 第一刀）：任务页不再是只读清单
ok('id="goalInput"' in page and 'id="goalBtn"' in page, "任务页有派活框与按钮")
ok('"/api/auto/start"' in app_js, "派活走 /api/auto/start")
ok("dispatchGoal" in app_js, "派活函数接线到按钮")
ok('"/api/auto/stop"' in app_js and '"/api/auto/confirm"' in app_js,
   "跑着的能停、等确认的能接受")
ok('"/api/auto/resume"' in app_js and "tid: id" in app_js, "停下的能接着跑（带 tid）")
ok("T_RESUMABLE" in app_js, "只有 stopped/failed/blocked 才给「接着跑」")
ok("ev.stopPropagation()" in app_js, "点动作不会顺带展开详情")
ok("tActions" in app_js, "动作条单独一段，不混在卡片正文里")

# 就地填判据（#61）：判据空着时手机上点「接受验收」必然报错，那就是死路。
# 现在等确认的任务卡里要有编辑框，解析规则在 core，回显「解析成几条」，
# 空判据的按钮灰着并直接写「先填判据」。
ok('"/api/auto/parse"' in app_js, "判据预览走 /api/auto/parse（解析规则放在 core）")
ok("function acceptEditor" in app_js, "等确认的任务有填判据的编辑框")
ok('classList.contains("awaiting")' in app_js or "state === \"awaiting\"" in app_js,
   "只在等确认时给出编辑框")
ok("先填判据" in app_js, "判据空时按钮写明「先填判据」")
ok("解析成 " in app_js, "提交前回显解析成几条")
ok("acceptance_lines" in app_js, "编辑框按服务端给的行预填，不在前端重写还原逻辑")
for cls in (".taccept-edit", ".taccept-box", ".taccept-echo"):
    ok(cls in css, f"app.css 有 {cls}")

# 会话切换（S9-6 第二刀）：我的页一条就能切
ok('id="sessList"' in page and 'id="newSess"' in page, "我的页有会话列表与新开按钮")
ok('"/api/session/load"' in app_js, "切会话走 /api/session/load")
ok('"/api/new-session"' in app_js, "新开走 /api/new-session")
ok("paintSessions(s && s.sessions)" in app_js, "会话列表吃 /api/state 带的 sessions（不多打一趟）")
ok("sessKey" in app_js, "列表没变化就不重画（别把手指点飞）")
ok("SESS_FIRST" in app_js and "SESS_MAX" in app_js, "会话先给一屏，展开到上限")
ok("SESS_FIRST = 12" in app_js and "SESS_MAX = 30" in app_js, "一屏 12、展开 30")
# 搜索 + 按天分组（#27）
ok('id="sessSearch"' in page, "我的页有会话搜索框")
ok('qEl.addEventListener("input"' in app_js, "搜索走本地 input 事件")
ok("dayHead" in app_js, "按天分组有独立判定")
for g in ("今天", "昨天", "更早"):
    ok(g in app_js, f"分组标题有「{g}」")
ok("sess-more" in app_js and "sess-more" in css, "「看更多」钮两端都有")
ok("sess-q" in css and "sgroup" in css, "搜索框与分组标题有样式")
ok('"/api/sessions"' not in app_js, "搜索/分组不占服务端往返")
ok("location.hash" in app_js, "支持 #tasks / #me 直接落那一页")
ok("renderHistory(r.history)" in app_js, "切会话后对话页跟着换")
ok("showTab(\"chat\")" in app_js, "切完会话落回对话页")

for cls in (".goal", ".send.wide", ".send.ghost", ".tactions", ".tact",
            ".tact.ok", ".tact.err", ".sess-box", ".srow", ".srow.on",
            ".srow-t", ".srow-s"):
    ok(cls in css, f"app.css 有 {cls}")

# 引擎起停（S9-8a）：躺床上想起来 3060 那台没起，不用爬起来
ok('id="engList"' in page and 'id="engFetch"' in page, "我的页有引擎清单与「看状态」")
ok('"/api/launchers"' in app_js, "清单走 /api/launchers")
ok('"/api/launcher/" + what' in app_js, "起与停分别走 /api/launcher/fire、/api/launcher/close")
ok("it.canClose" in app_js, "不是从这边起的那条，关闭不亮也不假装能关")
ok("ENG_TEXT" in app_js and "跑的是别的档" in app_js,
   "状态名跟 core/launchers.py 的 _STATE_TEXT 同一套中文")
ok('view === "me-engine"' in app_js and "loadEnginePage(true)" in app_js,
   "进「引擎」二级页才探一次，不跟着每次 state 刷（#66 搬家后仍是这口径，探活单条 1.5s）")
ok("it.cold" in app_js, "冷启大约多少秒先写给人，点完不至于以为卡死")
ok('btn.textContent = what === "fire"' in app_js, "点下去立刻改字（起…/关…）")
ok("await loadEnginePage(true)" in app_js, "起完/关完都按服务端真实状态重画一遍")
for cls in (".eng", ".eng-h", ".edot", ".edot.ok", ".edot.loading",
            ".edot.error", ".edot.other", ".eng-t", ".eng-s", ".eng-d", ".eng-a"):
    ok(cls in css, f"app.css 有 {cls}")

# 删会话 + 朗读（S9-8b）
ok('"/api/session/delete"' in app_js, "删会话走 /api/session/delete")
ok("srow-del" in app_js and "armed" in app_js,
   "删是不可逆的：同一颗钮点两次才真删（第一次变「删?」）")
ok("ev.stopPropagation()" in app_js and "delBtn" in app_js,
   "点 × 不会顺带把会话切过去")
ok("clearTimeout(timer)" in app_js, "三秒内没再点就自己复位")
ok("await refreshState()" in app_js, "删的可能就是当前那条，删完整份重读")
ok('"/api/tts"' in app_js, "朗读走 /api/tts")
ok("TTS_MAX" in app_js and "text.slice(0, TTS_MAX)" in app_js,
   "长段落截断（手机上不该替人决定念多久）")
ok("stopTTS" in app_js and "new Audio(" in app_js, "念着的能停，换了条先停旧的")
ok('"/file/" + encodeURIComponent(f)' in app_js, "音频按文件票取（/file/<票>）")
ok("ttsButton(col)" in app_js and "ttsButton(curMsg" in app_js,
   "历史和刚跑完那一轮都有「听」")
for cls in (".srow-main", ".srow.on .srow-main", ".srow-del", ".srow-del.armed", ".listen", ".listen.on"):
    ok(cls in css, f"app.css 有 {cls}")

# 朗读三件（#26）：语速 / 念法来源 / 自动朗读
for mid in ("readNote", "readSrc", "readRate", "readVoice", "readAuto"):
    ok(f'id="{mid}"' in page, f"我的页有朗读卡的 {mid}")
ok("readCfg" in app_js and "halm.read" in app_js, "朗读偏好存手机本地，不写桌面配置")
ok("sysSpeak" in app_js and "SpeechSynthesisUtterance" in app_js,
   "手机系统是一路真的念法，不是占位")
ok("voiceschanged" in app_js, "安卓音色异步到达时重画一遍")
ok("readCfg().auto" in app_js, "自动朗读按开关走")
ok("bindReadCard()" in app_js, "朗读卡在 boot 里接上了")
ok(".seg[hidden]" in css, "hidden 压得住 .seg 的 display:grid")
ok(".seg.two" in css and ".seg.auto" in css, "分段有 2 列与不定列两版")
ok(".send.wide.on" in css, "自动朗读开着有强调色")

print()
print(f"手机端 v2 形状测试：{PASS} 通过 / {FAIL} 失败")
if FAIL:
    sys.exit(1)
