"""引擎中心（S7m-2c-3）：卡片、参数页、整页——只画不做事的那一层。

三组断言，都不碰进程、不碰网络：
    1. 三个小函数（`hms` / `model_arg` / `summary`）——卡片上那几行字怎么长出来的；
    2. `EngineCard`：没装的那台按钮是灰的、说「未安装」；装了的那台能把状态
       改写成「运行中／停止」；版本抽屉默认藏着，点一下展开、按钮改文案；
    3. `ParamsDialog`：控件按 `type` 长出来，「恢复默认」不动磁盘，`values()` 出来
       的值已经是规整过的；`EngineCenter` 一台引擎一张卡、四张指标卡、外部启动器
       那半段还在（`test_launchers.py` 依赖 `.bar`，这里顺带守住）。

跑法：& .\\venv\\Scripts\\python.exe tests\\test_engine_center.py
"""
import os
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6.QtWidgets import QApplication  # noqa: E402

app = QApplication([])

from core.infra import config                                   # noqa: E402
from core.infra.engine import params as pm                     # noqa: E402
from core.infra.engine import models as md                     # noqa: E402
from core.infra.engine.manager import EngineManager            # noqa: E402
from ui.dialogs.engine_center import EngineCenter, _CheckReleases  # noqa: E402
from ui.dialogs.engine_params import ParamsDialog              # noqa: E402
from ui.widgets.engine_card import (EngineCard, hms, model_arg, model_of,  # noqa: E402
                                    summary)
from ui.widgets.launch_bar import LauncherBar                  # noqa: E402

checks = []


def chk(name, ok, detail=""):
    checks.append(bool(ok))
    print(("  OK  " if ok else "  FAIL") + f" {name}" + (f" — {detail}" if detail else ""))


print("— 卡片上那几行字 —")
chk("hms 补零到小时", hms(0) == "00:00:00" and hms(3661) == "01:01:01", hms(3661))
chk("hms 吃脏值不炸", hms(None) == "00:00:00" and hms("x") == "00:00:00")
chk("认得出 -m 那个模型", model_arg(["-m", "D:\\m\\a.gguf", "--jinja"]) == "D:\\m\\a.gguf")
chk("sd 的 --diffusion-model 也认",
    model_arg(["--diffusion-model", "x.safetensors"]) == "x.safetensors")
chk("认不出给空串", model_arg(["--port", "1"]) == "")

PS = pm.parse([
    {"key": "ctx", "label": "上下文", "type": "int", "default": 32768},
    {"key": "flash", "label": "Flash Attn", "type": "bool", "default": True},
    {"key": "kv", "label": "KV 缓存", "type": "choice", "default": "f16",
     "options": [{"value": "f16", "label": "f16"}]},
    {"key": "extra", "label": "额外参数", "type": "args"},
])
chk("摘要用默认值", summary([p.brief() for p in PS]) == "上下文 32768 · Flash Attn · KV 缓存 f16",
    summary([p.brief() for p in PS]))
chk("摘要不吃 args 那格", "额外参数" not in summary([p.brief() for p in PS]))
chk("改过的值压住默认", "上下文 8192" in summary([p.brief() for p in PS], {"ctx": 8192}))
chk("bool 关掉就不写", "Flash" not in summary([p.brief() for p in PS], {"flash": False}))
many = pm.parse([{"key": f"k{i}", "label": f"项{i}", "type": "int", "default": i}
                 for i in range(6)])
chk("超过四项折成省略号", summary([p.brief() for p in many]).endswith("…"),
    summary([p.brief() for p in many]))
chk("一项都没有就说没开放", summary([]) == "没开放参数")

print("\n— 卡片：没装 / 装了 / 在跑 —")
tmp = Path(tempfile.mkdtemp(prefix="engcard-"))
mgr = EngineManager(root=tmp / "engines")

bare = {"name": "demo", "label": "演示引擎", "installed": False, "port": 9999,
        "url": "http://127.0.0.1:9999/v1", "binary": "demo.exe",
        "args": ["-m", "D:\\m\\a.gguf"], "params": [p.brief() for p in PS],
        "versions": [], "current": None, "used_text": "0 B"}
c1 = EngineCard(bare, ctl={})
chk("没装说「未安装」", c1.state.text() == "未安装", c1.state.text())
chk("没装那颗「启动」是按不动的", not c1.go.isEnabled())
chk("没装时副标说还没装", "还没装" in c1.sub.text(), c1.sub.text())
chk("没装时右上说往哪放", "engines/demo/" in c1.where.text(), c1.where.text())

ver = mgr.engine_dir("demo") / "b1-cuda-12.4"
ver.mkdir(parents=True)
(ver / "demo.exe").write_bytes(b"x")
mgr.activate("demo", "b1", "cuda-12.4", "demo.exe")
from core.infra.engine import overview as ov                   # noqa: E402
from core.infra.engine.registry import Registry               # noqa: E402

(tmp / "manifests").mkdir(parents=True, exist_ok=True)
(tmp / "manifests" / "demo.json").write_text(
    '{"name":"demo","label":"演示引擎","kind":"llm","exe":"%s","binary":"demo.exe",'
    '"args":["-m","D:\\\\m\\\\a.gguf"],"port":9999,"params":[{"key":"ctx","type":"int",'
    '"arg":"-c","default":32768}]}' % str(tmp / "nope" / "demo.exe").replace("\\", "\\\\"),
    encoding="utf-8")
reg = Registry(tmp / "manifests").load(root=tmp, models=tmp / "models")
full = ov.describe(reg.get("demo"), mgr)
c2 = EngineCard(full, ctl={})
chk("装了：启动按得动", c2.go.isEnabled() and c2.go.text() == "启动", c2.go.text())
chk("装了：副标报当前那版", "b1 · cuda-12.4" in c2.sub.text(), c2.sub.text())
chk("装了：右上报几版多大", "1 版" in c2.where.text(), c2.where.text())
chk("版本抽屉默认藏着", not c2.drawer.isVisible())
c2._toggle_drawer()
chk("点开抽屉，按钮改文案", c2.ver_btn.text() == "收起版本", c2.ver_btn.text())

c2.set_state("ok", "", "00:01:02")
chk("在跑：按钮变「停止」", c2.go.text() == "停止", c2.go.text())
chk("在跑：胶囊说运行中", c2.state.text() == "运行中", c2.state.text())
chk("在跑：灯是实心绿那一档", c2.dot.property("state") == "ok")
chk("在跑：计时显示在卡上", c2.uptime.text() == "00:01:02", c2.uptime.text())
c2.set_state("down")
chk("停了：计时清掉、按钮回「启动」",
    c2.uptime.text() == "" and c2.go.text() == "启动")

print("\n— 升级段：问上游 / 下 / 装完 —")
calls = []
rel_brief = dict(bare, release={"repo": "x/y", "tag_re": "^b\\d+$", "variant": "cuda-12.4"})
c3 = EngineCard(rel_brief, ctl={"install": lambda: calls.append("install")})
chk("没配发布源：整段不占地方", c1.up.isHidden() and c1.up_bar.isHidden())
chk("配了发布源：先站着「正在问上游」",
    not c3.up.isHidden() and c3.up_text.text() == "正在问上游…", c3.up_text.text())
chk("还没问回来，安装按不动", not c3.up_btn.isEnabled())

c3.set_release({"tag": "b13806", "total": 748 * 1024 * 1024, "newer": True})
chk("问回来了：报 tag 与大小",
    "b13806" in c3.up_text.text() and "748" in c3.up_text.text(), c3.up_text.text())
chk("有新版本：提示 + 安装可按", c3.up_hint.text() == "有新版本" and c3.up_btn.isEnabled())
c3.up_btn.click()
chk("点「安装」把话说给页面", calls == ["install"], calls)

c3.set_release({"tag": "b13806", "total": 748 * 1024 * 1024, "newer": False})
chk("已是最新：按钮改「已是这版」且按不动",
    c3.up_hint.text() == "已是最新" and not c3.up_btn.isEnabled(), c3.up_btn.text())

c3.set_release({"tag": "b13806", "total": 1, "newer": True, "have_it": True})
chk("磁盘上已有这版：说「已装过」不让人再下一次",
    c3.up_hint.text() == "已装过这版" and not c3.up_btn.isEnabled(), c3.up_hint.text())

c3.set_release({"error": "API 限流"})
chk("问不到：报原因并给「重试」",
    c3.up_text.text() == "问不到" and c3.up_btn.text() == "重试" and c3.up_btn.isEnabled())

c3.set_release({"tag": "b13806", "total": 1000, "newer": True})
c3.set_progress(620, 1000, 3 * 1024 * 1024, "llama-b13806.zip")
chk("下载中：条子走到 62%", abs(c3.up_bar.value() - 0.62) < 0.01, c3.up_bar.value())
chk("下载中：条子显出来、按钮锁住",
    not c3.up_bar.isHidden() and not c3.up_btn.isEnabled())
chk("下载中：文案报百分比与速度",
    "62%" in c3.up_text.text() and "MB/s" in c3.up_hint.text(),
    c3.up_text.text() + " | " + c3.up_hint.text())

c3.set_install_done("b13806")
chk("装完：条子收起、按钮「已装」按不动",
    c3.up_bar.isHidden() and c3.up_btn.text() == "已装" and not c3.up_btn.isEnabled())
chk("装完：告诉人去切换版本", "切换版本" in c3.up_hint.text(), c3.up_hint.text())

c3.set_install_failed("磁盘满了")
chk("装失败：条子收起、给「重试」",
    c3.up_bar.isHidden() and c3.up_btn.text() == "重试" and c3.up_btn.isEnabled())
chk("装失败：失败原因写在卡上", "磁盘满了" in c3.up_hint.text(), c3.up_hint.text())

c3.brief = dict(rel_brief)
c3.set_release({"tag": "b13807", "total": 700 * 1024 * 1024, "newer": True})
c3._draw()
chk("重画之后上游那一段还在（不回到「正在问」）",
    "b13807" in c3.up_text.text() and c3.up_btn.isEnabled(), c3.up_text.text())

print("\n— 装完之后：切过去 / 清旧版 / 在跑就重启 —")
from core.infra.engine.host import EngineHost                     # noqa: E402
from ui.dialogs.engine_center import _AfterInstall, KEEP_VERSIONS  # noqa: E402


class _FakeHost:
    """只记「让它重启过几次」，不真起进程。"""

    def __init__(self, ok=True):
        self.calls = []
        self.ok = ok

    def restart(self, name):
        from core.infra.supervisor import Booted
        self.calls.append(name)
        return Booted(name, self.ok, "" if self.ok else "起不来（装好的包缺 dll）")


aft = Path(tempfile.mkdtemp(prefix="engaft-"))
amgr = EngineManager(root=aft / "engines")
for tag in ("b13798", "b13799", "b13800"):          # 越往后越新：刚装上的那版是最后建的
    d = amgr.engine_dir("demo") / f"{tag}-cuda-12.4"
    d.mkdir(parents=True)
    (d / "demo.exe").write_bytes(b"x")
    time.sleep(0.02)                                # 让 mtime 拉开，prune 才排得出新旧

asks = []
asker = _AfterInstall(amgr, _FakeHost(), "demo", "b13800", "cuda-12.4", "demo.exe",
                      was_running=False, keep=KEEP_VERSIONS)
asker.done.connect(lambda n, r: asks.append((n, r)))
asker.run()                                         # 同步跑
res = asks[0][1]
chk("装完就切：指针指到新这版", amgr.current_version("demo") == ("b13800", "cuda-12.4"),
    str(amgr.current_version("demo")))
chk("装完就切：回执说切成了", res["activated"] is True)
chk("顺手清旧版：留 2 版删掉最旧的", res["dropped"] == ["b13798-cuda-12.4"], res["dropped"])
chk("没在跑就不去重启", res["restarted"] is False and not res["was_running"])
chk("磁盘上真只剩两版", len(amgr.versions("demo")) == KEEP_VERSIONS,
    [v["dir"] for v in amgr.versions("demo")])

fh = _FakeHost(ok=True)
asker2 = _AfterInstall(amgr, fh, "demo", "b13799", "cuda-12.4", "demo.exe",
                       was_running=True, keep=KEEP_VERSIONS)
res2 = {}
asker2.done.connect(lambda n, r: res2.update(r))
asker2.run()
chk("在跑就重启：host 被叫了一次", fh.calls == ["demo"], fh.calls)
chk("在跑就重启：回执 restarted=True", res2["restarted"] is True, str(res2))

fh2 = _FakeHost(ok=False)
asker3 = _AfterInstall(amgr, fh2, "demo", "b13800", "cuda-12.4", "demo.exe",
                       was_running=True, keep=KEEP_VERSIONS)
res3 = {}
asker3.done.connect(lambda n, r: res3.update(r))
asker3.run()
chk("重启失败：切还是切好了（不跟着回滚）", res3["activated"] is True)
chk("重启失败：原因带回界面", "缺 dll" in (res3.get("error") or ""), res3.get("error"))

asker4 = _AfterInstall(amgr, _FakeHost(), "demo", "", "", "demo.exe", was_running=False)
res4 = {}
asker4.done.connect(lambda n, r: res4.update(r))
asker4.run()
chk("tag 空：切不过去就说清", res4["activated"] is False and "tag" in res4["error"].lower(),
    res4.get("error"))

print("\n— 切版后重启（线程版）—")
from ui.dialogs.engine_center import _Restart                   # noqa: E402

fh3 = _FakeHost(ok=True)
rst = _Restart(fh3, "demo")
got3 = {}
rst.done.connect(lambda n, ok, d: got3.update(name=n, ok=ok, detail=d))
rst.run()
chk("重启线程：叫了 host.restart 一次", fh3.calls == ["demo"], fh3.calls)
chk("重启线程：成功回执", got3.get("ok") is True and got3.get("detail") == "", str(got3))

fh4 = _FakeHost(ok=False)
rst2 = _Restart(fh4, "demo")
got4 = {}
rst2.done.connect(lambda n, ok, d: got4.update(name=n, ok=ok, detail=d))
rst2.run()
chk("重启线程：失败把原因带回来",
    got4.get("ok") is False and "缺 dll" in (got4.get("detail") or ""), str(got4))

print("\n— 卸载线程（2c-8）—")
from ui.dialogs.engine_center import _Uninstall                  # noqa: E402

umgr = EngineManager(root=tmp / "uninst")
udir = umgr.engine_dir("demo")
(udir / "b13900-cuda-12.4").mkdir(parents=True, exist_ok=True)
(udir / "b13900-cuda-12.4" / "demo.exe").write_bytes(b"x" * 512)
(udir / "downloads").mkdir(parents=True, exist_ok=True)
(udir / "downloads" / "p.part").write_bytes(b"y" * 1024)
umgr.activate("demo", "b13900", "cuda-12.4", "demo.exe")
umgr.save_params("demo", {"ctx": 4096})

un = _Uninstall(umgr, "demo")
got5 = {}
un.done.connect(lambda n, ok, d, f: got5.update(name=n, ok=ok, detail=d, freed=f))
un.run()
chk("卸载线程：成功回执", got5.get("ok") is True, str(got5))
chk("卸载线程：腾出多少字节也带回来", got5.get("freed", 0) > 1024, got5.get("freed"))
chk("卸载线程：版本真没了", umgr.versions("demo") == [], umgr.versions("demo"))
chk("卸载线程：参数还在", umgr.load_params("demo") == {"ctx": 4096}, umgr.load_params("demo"))

un2 = _Uninstall(object(), "demo")           # 让 manager 抛错，看回执
got6 = {}
un2.done.connect(lambda n, ok, d, f: got6.update(ok=ok, detail=d))
un2.run()
chk("卸载线程：manager 抛错时回执失败并带原因",
    got6.get("ok") is False and got6.get("detail"), str(got6))

print("\n— 参数页 —")
page = ParamsDialog(full, reg.get("demo").manifest.params, {"ctx": 8192})
chk("标题带引擎名", page.windowTitle() == "调整参数 · 演示引擎", page.windowTitle())
chk("控件按 key 收好", list(page._fields) == ["ctx"])
chk("存下的值填进去了", page.values() == {"ctx": 8192}, page.values())
field = page._fields["ctx"][1]
field.setValue(4096)
chk("改了就跟着变", page.values() == {"ctx": 4096}, page.values())
page._reset()
chk("恢复默认不动磁盘也回默认", page.values() == {"ctx": 32768}, page.values())

blank = ParamsDialog({"name": "白板"}, (), {})
chk("没 params 的引擎也能开一页", blank.values() == {})

print("\n— 整页 —")
ec = EngineCenter({"models_dir": str(tmp / "models"), "launchers": []}, None,
                  on_switch=None, manager=mgr)
chk("四份清单都在页上（2027-01-03 起多了内置的 strata）",
    sorted(ec.cards) == ["comfyui", "llama-server", "sd-server", "strata"],
    sorted(ec.cards))
chk("每张卡都拿到了总览",
    all("installed" in c.brief and "params" in c.brief for c in ec.cards.values()))
chk("四张指标卡", len(ec.stat_cards) == 4, len(ec.stat_cards))
chk("指标卡第一张报在跑/已装", "/" in ec.stat_cards[0].num.text(),
    ec.stat_cards[0].num.text())
chk("外部启动器那半段还在", isinstance(ec.bar, LauncherBar))
chk("探活只探装上的那几台", isinstance(ec._urls, dict))

print("\n— 整页：外部端点念名字（Strata 那种）—")
# 以前这里只报个数（「另有 1 个其它本机端点」），用户不知道该是哪个；
# 现在名字 + 地址都念出来，挂了启动器的那条说明「起法在下面那行」。
_ecp = EngineCenter({"models_dir": str(tmp / "models"), "launchers": [
    {"label": "Strata 引擎（8080）",
     "path": r"C:\AI-Models\strata\launcher\启动.vbs",
     "probe": "http://127.0.0.1:8080/v1",
     "provider": "strata"}],
    "providers": {
        "local": {"label": "本机", "managed": True,
                  "base_url": "http://127.0.0.1:8686/v1"},
        "strata": {"label": "Strata（本机 8080）", "managed": False, "engine": "external",
                   "base_url": "http://127.0.0.1:8080/v1"}},
    "provider": "local"}, None, on_switch=None, manager=mgr)
_note = _ecp.ext_note.text()
chk("本机端点念出名字，不再只说个数", "Strata" in _note, _note)
chk("端点地址也念出来", "8080" in _note and "http" in _note, _note)
chk("挂了启动器的那条说明起法在哪", "起法见下面那行启动器" in _note, _note)
chk("启动器那一行真画出来了", _ecp.bar.rows.count() == 1, _ecp.bar.rows.count())
chk("本机那一家（managed）不列进「其它」", "8686" not in _note, _note)
_ecp.shutdown(ms=100, quick_ms=50)

print("\n— 整页：把上游接到卡上（打桩，不碰外网）—")
from core.infra.engine import release as rlx                     # noqa: E402
_real_latest = rlx.latest
rlx.latest = lambda rel, timeout=12.0, allow_pre=True: {
    "tag": "b99999", "assets": [], "total": 100 << 20}
rows = [(n, ec.reg.get(n).manifest.release, ec.reg.get(n).manifest.binary)
        for n in ec.reg.names() if ec.reg.get(n).manifest.release is not None]
chk("两份清单都配了发布源", len(rows) == 2, len(rows))
got = {}
asker = _CheckReleases(rows, mgr)
asker.done.connect(got.update)
asker.run()                       # 同步跑：不 exec 事件循环也能收到 done
chk("检测线程把两台都问回来", sorted(got) == ["llama-server", "sd-server"], sorted(got))
chk("问回来的记着 tag 与总大小", got["llama-server"]["tag"] == "b99999")
chk("没装过这版就判成「有新版本」", got["llama-server"]["newer"] is True)
ec._on_releases(got)
card_l = ec.cards["llama-server"]
chk("整页把上游摆到卡上", "b99999" in card_l.up_text.text(), card_l.up_text.text())
chk("卡上那颗「安装」能按了", card_l.up_btn.isEnabled())
rlx.latest = _real_latest

ec.shutdown()
chk("shutdown 之后 timer 停了", not ec._timer.isActive() and not ec._tick.isActive())
ec.close()

print()
# 模型这一行 + 「＋ 目录」（2c-9）：卡上跟着选中值走，参数页能加根
chk("卡上的模型先认 params 里的值",
    model_of({"params": [{"key": "model", "type": "model", "default": "a.gguf"}],
              "values": {"model": "b.gguf"}}) == "b.gguf")
chk("没调过就显示清单默认",
    model_of({"params": [{"key": "model", "type": "model", "default": "a.gguf"}],
              "values": {}}) == "a.gguf")
chk("老清单（模型还在 args 里）照样认得出来",
    model_of({"params": [], "args": ["-m", "c.gguf"]}) == ""
    and model_arg(["-m", "c.gguf"]) == "c.gguf")

_tmp = Path(tempfile.mkdtemp(prefix="ecmodels-"))
(_tmp / "m.gguf").write_bytes(b"\0" * 1024)
from PySide6.QtWidgets import QComboBox                        # noqa: E402
_ps = pm.parse([{"key": "model", "label": "模型", "type": "model", "arg": "-m",
                 "default": "m.gguf"}], owner="demo")
_pg = ParamsDialog({"name": "demo", "label": "演示"}, _ps, {"model": "m"},
                   None, roots=[_tmp])
_cb = _pg._picks["model"]
chk("参数页给模型长的是下拉", isinstance(_cb, QComboBox))
chk("下拉里扫到了那个模型", _cb.currentData() == str(_tmp / "m.gguf"), _cb.currentData())
chk("存的是短名，读出来是真路径",
    _pg.values()["model"] == str(_tmp / "m.gguf"), _pg.values())

# 按引擎类型筛后缀（2c-11）：llama 只该看见 .gguf，safetensors 别混进来
(_tmp / "s.safetensors").write_bytes(b"\0" * 1024)
_pg_all = ParamsDialog({"name": "demo", "kind": "other"}, _ps, {"model": "m"}, None,
                       roots=[_tmp])
_pg_llm = ParamsDialog({"name": "demo", "kind": "llm"}, _ps, {"model": "m"}, None,
                       roots=[_tmp])
_pg_img = ParamsDialog({"name": "demo", "kind": "image"}, _ps, {"model": "m"}, None,
                       roots=[_tmp])
_chk_tail = lambda pg: [pg._picks["model"].itemData(i)                # noqa: E731
                        for i in range(pg._picks["model"].count())]
chk("没写 kind 时两个后缀都列（不替它猜）",
    any(x.endswith(".safetensors") for x in _chk_tail(_pg_all)), _chk_tail(_pg_all))
chk("llm 那台的下拉里没有 safetensors",
    not any(x.endswith(".safetensors") for x in _chk_tail(_pg_llm)), _chk_tail(_pg_llm))
chk("image 那台的下拉里有 safetensors",
    any(x.endswith(".safetensors") for x in _chk_tail(_pg_img)), _chk_tail(_pg_img))

_saved = {}
_real_save, _real_load = config.save, config.load
config.save = lambda c: _saved.update(c or {})
config.load = lambda: dict(_saved) or {"models_dir": str(_tmp), "model_roots": []}
ec3 = EngineCenter({"models_dir": str(_tmp), "model_roots": [], "launchers": []},
                   None, on_switch=None, manager=EngineManager(root=_tmp / "eng"))
_new = ec3._add_model_root(str(_tmp / "second"))
chk("＋目录把新根写进配置", str(_tmp / "second") in (_saved.get("model_roots") or []),
    _saved.get("model_roots"))
chk("返回的根列表首根还是 models_dir", str(_new[0]) == str(_tmp), _new)
ec3.shutdown()
ec3.close()
config.save, config.load = _real_save, _real_load

print()
# 预设那一行（2c-10）：清单写了 presets 才长出来；人选一档才回调，程序改不动账
_pb = {"name": "demo", "label": "演示", "installed": True,
       "params": [{"key": "ctx", "label": "上下文", "type": "int", "default": 4096}],
       "values": {"ctx": 4096},
       "presets": [{"key": "big", "label": "大档", "note": "26 tok/s"},
                   {"key": "small", "label": "小档", "note": "33 tok/s"}],
       "preset": "small"}
_calls = []
_card = EngineCard(_pb, {"preset": lambda k: _calls.append(k)}, None)
chk("有 presets 才长这一行（对得上一档就不插「自定义」）",
    _card.preset is not None and _card.preset.count() == 2,
    None if _card.preset is None else _card.preset.count())
chk("默认停在 brief 说的那一档", _card.preset.currentData() == "small", _card.preset.currentData())
chk("右边写着这一档的实测数", _card.preset_note.text() == "33 tok/s", _card.preset_note.text())
_card.preset.setCurrentIndex(1)
chk("程序改下拉不算人选（不回调）", _calls == [], _calls)
_card.preset.setCurrentIndex(0)          # 真人点第一项：Qt 先改 index 再发 activated
_card.preset.activated.emit(0)
chk("人点了才把 key 交回页面", _calls == ["big"], _calls)

_pb2 = dict(_pb, preset="")
_card2 = EngineCard(_pb2, {"preset": lambda k: _calls.append(k)}, None)
chk("手调过（对不上任何一档）→ 第一项是自定义", _card2.preset.count() == 3
    and _card2.preset.currentData() == "" and _card2.preset_note.text() == "",
    _card2.preset.currentData())
_card2.preset.setCurrentIndex(0)         # 「自定义」那一项
_card2.preset.activated.emit(0)
chk("选「自定义」不回调", _calls == ["big"], _calls)

_pb3 = {k: v for k, v in _pb.items() if k != "presets"}
_card3 = EngineCard(_pb3, {}, None)
chk("清单没写 presets 就不长这一行", _card3.preset is None)

# #52：真清单里的自用预设（qwen4u / qwen4iq2）已经全部移除，所以「换档」这套机制
# 改成拿一份临时清单来测 —— 测的是机制，不是作者那两档的数据。
import json                                                      # noqa: E402
from core.infra.engine import registry as _regmod               # noqa: E402
from core.infra.engine.host import EngineHost                   # noqa: E402

_tpe = Path(tempfile.mkdtemp(prefix="ecpreset-"))
_mdir = _tpe / "manifests"
_mdir.mkdir()
(_mdir / "demo-server.json").write_text(json.dumps({
    "name": "demo-server", "label": "演示引擎", "kind": "llm",
    "params": [
        {"key": "ctx", "label": "上下文", "type": "int", "arg": "-c", "default": 4096},
        {"key": "n_cpu_moe", "label": "专家层", "type": "int", "arg": "--n-cpu-moe", "default": 0},
        {"key": "moe_cache", "label": "缓存", "type": "int", "arg": "--moe-cache-mib", "default": 0},
    ],
    "presets": {
        "big": {"label": "大档", "note": "33 tok/s",
                "values": {"ctx": 65536, "n_cpu_moe": 40, "moe_cache": 5632}},
        "slim": {"label": "轻档", "note": "轻",
                 "values": {"ctx": 8192, "n_cpu_moe": 11, "moe_cache": 0}},
    },
}), encoding="utf-8")

_mgr4 = EngineManager(root=_tpe / "eng")
_host4 = EngineHost(manager=_mgr4, registry=_regmod.Registry(folder=_mdir).load())
_ec4 = EngineCenter({"models_dir": str(_tpe), "launchers": []}, None,
                    on_switch=None, manager=_mgr4, host=_host4)
_bs4 = {d["name"]: d for d in _ec4._briefs()}
chk("页面把清单里的预设带进 brief",
    [p["key"] for p in _bs4["demo-server"]["presets"]] == ["big", "slim"],
    [p["key"] for p in _bs4["demo-server"]["presets"]])
chk("没选过时 preset 是空串", _bs4["demo-server"]["preset"] == "")
_mgr4.save_params("demo-server", {"ctx": 4096, "n_cpu_moe": 0})
_ec4._preset("demo-server", "big")
chk("换到大档：参数写进 params.json",
    _mgr4.load_params("demo-server")["n_cpu_moe"] == 40
    and _mgr4.load_params("demo-server")["moe_cache"] == 5632,
    _mgr4.load_params("demo-server"))
chk("换档记住了是哪一档", _mgr4.load_preset("demo-server") == "big")
chk("停着的时候话术是「下次启动就按这一档跑」（不催人重启）",
    "按这一档跑" in _ec4.say.text(), _ec4.say.text())
_ec4._preset("demo-server", "不存在的档")
chk("假档位只说话、不改盘", _mgr4.load_preset("demo-server") == "big"
    and "没有这一档" in _ec4.say.text(), _ec4.say.text())
_ec4.shutdown()
_ec4.close()

# 真清单那两台：一台不带预设（#52 清空），一台本来就没有 —— 这条才是发版的判据
_ec5 = EngineCenter({"models_dir": str(_tpe), "launchers": []}, None, on_switch=None)
_bs5 = {d["name"]: d for d in _ec5._briefs()}
chk("真清单的 llama-server 不再带任何预设", _bs5["llama-server"]["presets"] == [],
    _bs5["llama-server"]["presets"])
chk("真清单的 sd-server 也没有预设段", _bs5["sd-server"]["presets"] == [],
    _bs5["sd-server"]["presets"])
_ec5.close()          # 不 close 的话 Qt 在解释器退出时析构会 abort（退出码 0xC0000409）

print()
if not all(checks):
    print(f"有失败（{checks.count(False)} 个）")
    sys.stdout.flush()
    os._exit(1)                     # 绕过 Qt 析构（0xC0000409），直接用带码退出
print(f"全绿：{len(checks)} 项")
sys.stdout.flush()
os._exit(0)
