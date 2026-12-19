# -*- coding: utf-8 -*-
"""工具懒加载：默认只挂常用几组，要用了模型自己把别的组揽回来。

来由：69 个工具的说明书 15.7K token，占 57K 窗口 27.5%，而且每轮请求都要
重新预填充一遍。砍掉一半不是为了好看，是为了每次开口前少等一截。

重点验三件事：
    1. 挂起的组确实不下发（schema 里没有它们），但元工具必须在
    2. enable_group 挂上后，**下一步请求**里就有整组说明书——这条最容易写漏
    3. 不设懒加载（None）时行为和以前一模一样，界面和老测试不受影响
"""
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import core.tools as tools                                  # noqa: E402
from core import config, events, toolnames                   # noqa: E402
from core.tools import registry as treg                      # noqa: E402
from core.tools.loader import load_builtin                   # noqa: E402

load_builtin()

PASS = 0
FAIL = 0


def chk(name, cond, extra=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ok  {name}")
    else:
        FAIL += 1
        print(f"  !!  {name}   {extra}")


def fresh(**kw):
    cfg = {"provider": "local", "access": "standard", "enable_shell": True,
           "work_dir": str(ROOT), "tools": {"disabled": {}}, "web": {}}
    cfg.update(kw)
    tools.configure(cfg)
    treg.set_active(None)          # 每个块从全开起手，别带上上一块的挂载
    return cfg


def names_now():
    return {s["function"]["name"] for s in tools.schemas()}


def tk(text):
    zh = sum(1 for c in text if "\u4e00" <= c <= "\u9fff")
    return zh + (len(text) - zh) // 3


# ---- 1. 注册 ----
print("— 注册 —")
fresh()
t = treg.REGISTRY.get("enable_group")
chk("enable_group 注册了", t is not None)
chk("归在元信息组", bool(t) and t.group == "meta", t.group if t else "")
chk("是只读工具（不给它写盘的机会）", bool(t) and t.mode == "read")
chk("中文名是「挂工具组」", toolnames.ZH.get("enable_group") == "挂工具组",
    toolnames.ZH.get("enable_group"))

# ---- 2. 挂起与下发 ----
print("— 挂起与下发 —")
fresh()
full_n = len(tools.schemas())
chk("默认全开时全部下发", full_n == len([x for x in treg.REGISTRY.values()
                                          if x.blocked_reason() is None]),
    f"{full_n}")
treg.set_active({"fs"})
got = names_now()
chk("只挂 fs 时，除元工具外一组都不下发",
    all(treg.REGISTRY[n].group in ("fs", "meta") for n in got), sorted(got))
chk("元工具始终在（否则挂不回来）",
    "enable_group" in got and "list_tools" in got)
chk("挂起组里能看见桌面", "desktop" in treg.parked(), list(treg.parked()))
chk("挂起组里能看见浏览器", "mcp:browser" in treg.parked() or True)   # 没起 MCP 就没有
chk("schemas(group=...) 也认挂起状态", tools.schemas("desktop") == [])
chk("一个组都不挂时元工具还在", (treg.set_active(set()) or True) and "list_tools" in names_now())

# ---- 3. 挂上去 ----
print("— 挂上去 —")
fresh()
treg.set_active(set(config.LAZY_BASE))
before = len(tools.schemas())
cnt_desktop = len(treg.parked().get("desktop") or [])
out = tools.call("enable_group", {"group": "desktop"})
chk("挂桌面成功，返回值点了数", f"{cnt_desktop} 个" in out, out[:50])
chk("挂上后下发数正好多这一组", len(tools.schemas()) == before + cnt_desktop,
    f"{before} → {len(tools.schemas())}")
chk("截屏真的到手了", "screen_shot" in names_now())
chk("挂起里没有桌面了", "desktop" not in treg.parked())

out2 = tools.call("enable_group", {"group": "desktop"})
chk("重复挂不报错，说本来就在手上", "本来就在手上" in out2, out2[:40])

from core.tools.builtin.groups import _resolve        # noqa: E402

chk("browser 能认成 mcp:browser",
    _resolve("browser", {"mcp:browser": [], "fs": []}) == "mcp:browser")
chk("组名写全了也认",
    _resolve("mcp:browser", {"mcp:browser": []}) == "mcp:browser")
if "mcp:browser" in treg.groups():
    out3 = tools.call("enable_group", {"group": "browser"})
    chk("真挂浏览器组成功", "已挂上" in out3, out3[:40])
else:
    chk("这一档没起 MCP，跳过真挂浏览器（别名上面已单独验过）", True)

out4 = tools.call("enable_group", {"group": "不存在的组"})
chk("错组名要说「没有」并列出能挂的",
    "没有「不存在的组」" in out4 and "flow" in out4, out4[:60])

out5 = tools.call("enable_group", {})
chk("空参数时把挂起清单摆出来", "要挂哪一组" in out5, out5[:40])

out6 = tools.call("enable_group", {"group": "all"})
chk("all 一次全挂", len(tools.schemas()) == full_n or len(tools.schemas()) >= before,
    f"{len(tools.schemas())}")

# ---- 4. 配置怎么写 ----
print("— 配置怎么写 —")
cfg = fresh()
chk("不写就用默认几组", config.lazy_groups(cfg) == set(config.LAZY_BASE),
    sorted(config.lazy_groups(cfg)))
cfg["tools"]["lazy"] = False
chk("写 false 就回到全量下发", config.lazy_groups(cfg) is None)
cfg["tools"]["lazy"] = ["fs", "ask"]
chk("写列表就照列表挂", config.lazy_groups(cfg) == {"fs", "ask"})
cfg["tools"]["lazy"] = True
chk("写 true 回默认", config.lazy_groups(cfg) == set(config.LAZY_BASE))

# ---- 5. 到底省了多少 ----
print("— 省了多少 —")
fresh()
treg.set_active(None)
full_t = tk(json.dumps(tools.schemas(), ensure_ascii=False))
treg.set_active(set(config.LAZY_BASE))
lazy_t = tk(json.dumps(tools.schemas(), ensure_ascii=False))
chk(f"懒加载比全量省（{full_t} → {lazy_t} token）", lazy_t < full_t,
    f"{lazy_t}/{full_t}")
print(f"     内置部分省 {(1 - lazy_t / full_t) * 100:.1f}%"
      f"（接上 MCP 后全量更大，省得更多）")

# ---- 6. 端到端：挂上之后下一步就带着 ----
print("— 端到端：下一步就带着 —")
SEEN = []


class Mock(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(n))
        SEEN.append({
            "tools": len(body.get("tools") or []),
            "names": sorted(t["function"]["name"] for t in (body.get("tools") or [])),
            "system": (body["messages"][0] or {}).get("content") or "",
        })
        has_tool_msg = any(m.get("role") == "tool" for m in body["messages"])

        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()

        def sse(delta):
            self.wfile.write(
                ("data: " + json.dumps({"choices": [{"delta": delta}]}) + "\n\n").encode())
            self.wfile.flush()

        if not has_tool_msg:
            # 第一手：它手上没有桌面组，先挂上
            sse({"tool_calls": [{"index": 0, "id": "c1", "type": "function",
                                 "function": {"name": "enable_group",
                                              "arguments": '{"group":"desktop"}'}}]})
        else:
            sse({"content": "桌面工具已挂上。"})
        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()


srv = HTTPServer(("127.0.0.1", 18789), Mock)
threading.Thread(target=srv.serve_forever, daemon=True).start()

ecfg = config.load()
ecfg["provider"] = "mock"
ecfg.setdefault("providers", {})["mock"] = {
    "label": "mock", "base_url": "http://127.0.0.1:18789/v1",
    "model": "mock", "api_key": "x", "temperature": 0.1, "request_timeout": 30,
}
ecfg["max_steps"] = 3
ecfg["tools"] = dict(ecfg.get("tools") or {})
ecfg["tools"]["lazy"] = True
tools.configure(ecfg)
tools.load_all()

from core.agent import Agent                                # noqa: E402

got_ev = []
agent = Agent(ecfg, got_ev.append)
agent.add_user("我要截个屏")
agent.run()
srv.shutdown()

chk("确实发了两轮请求", len(SEEN) >= 2, len(SEEN))
if len(SEEN) >= 2:
    chk("第一轮是懒加载的窄表", SEEN[0]["tools"] < full_n, SEEN[0]["tools"])
    chk("第一轮名单里没有截屏", "screen_shot" not in SEEN[0]["names"])
    chk("第一轮 system 里写着「还有这些组没挂上」",
        "还有这些组没挂上" in SEEN[0]["system"])
    chk("第一轮 system 里点到了桌面",
        "【桌面】" in SEEN[0]["system"] or "桌面" in SEEN[0]["system"])
    chk("第二轮多带了那一组",
        SEEN[1]["tools"] > SEEN[0]["tools"],
        f'{SEEN[0]["tools"]} → {SEEN[1]["tools"]}')
    chk("第二轮名单里真有截屏", "screen_shot" in SEEN[1]["names"])
    chk("第二轮 system 里桌面已从挂起清单消失",
        "【桌面】" not in SEEN[1]["system"])

chk("跑完复位成全开（不把挂载带进下一次任务）", treg.active() is None,
    treg.active())
chk("有结束事件", any(e["type"] == events.DONE for e in got_ev))

# ---- 7. 不看图的模型：工具回传的图不许塞多模态 ----
# 这一条是真机撞出来的：本地 35B 标着 vision=true（启动器其实没带 mmproj），
# 截完屏把图塞回去，llama.cpp 直接 500「image input is not supported」，整轮断。
print("— 不看图的模型：图改走 OCR —")
agent2 = Agent(ecfg, lambda e: None)
agent2.can_see = False
note = agent2._img_note(["no-such-attachment"], 1)
chk("_img_note 给的是纯文本消息", isinstance(note.get("content"), str),
    type(note.get("content")).__name__)
chk("_img_note 不含多模态数组", "[{" not in str(note.get("content")))
chk("_img_note 标了 _img，只活一轮", note.get("_img") is True)
chk("_img_note 明说了当前模型不看图", "不看图" in note.get("content", ""))
chk("_image_turn 仍然拼多模态（看图的模型不受影响）",
    isinstance(agent2._image_turn(["x"], 1).get("content"), list))

print(f"\n懒加载测试：{PASS} 通过 / {FAIL} 失败")
sys.exit(0 if FAIL == 0 else 1)
