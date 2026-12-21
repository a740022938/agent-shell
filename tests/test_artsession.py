"""会话私有产物目录 + 删会话真删（第八十刀）。

用户口径：
- 「不删除对话的话，文件就让他存在，这样以后还可以去查东西」
- 「删除那就真删除了，除非提前保存」

这里盯五件事：
1. 目录天生确定：data\\artifacts\\<会话id>，光算不建
2. 记过的产物按会话捞出来、去重
3. **边界**：只有真在会话目录里的才跟着删，用户放在别处的文件一个不动
4. 提示词里报了产物目录（否则模型永远不知道往这儿写）
5. 主窗口：删除弹窗报件数/体积；点「否」什么都不动；点「是」才真删

跑法：venv\\Scripts\\python.exe tests\\test_artsession.py
"""
from __future__ import annotations

import copy
import os
import shutil
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")      # 不弹窗

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core import artifacts, config, store                      # noqa: E402
from core.agent import SYSTEM_CHAT_TMPL, SYSTEM_TMPL, _local_identity  # noqa: E402
from core.session import Session                               # noqa: E402

PASS = FAIL = 0


def ok(cond, what: str) -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ok   {what}")
    else:
        FAIL += 1
        print(f"  FAIL {what}")


# 全程在临时 data 目录里做：绝不碰用户的 data\\sessions 和 data\\artifacts
REAL_DATA = config.DATA_DIR
TMP = Path(tempfile.mkdtemp(prefix="artsession-test-"))
config.DATA_DIR = TMP
print(f"临时 data：{TMP}")

print("\n[1] 目录天生确定：光算不建")
d1 = artifacts.dir_of("2026-12-21-abcd")
ok(d1 == TMP / "artifacts" / "2026-12-21-abcd", f"落在 data\\artifacts\\<id>，实际 {d1}")
ok(not d1.exists(), "算路径不该顺手建目录")
ok(artifacts.dir_of("") == TMP / "artifacts" / "_", "空 id 兜成 _（不炸）")
d1 = artifacts.dir_of("2026-12-21-abcd", create=True)
ok(d1.is_dir(), "create=True 才建")

print("\n[2] 从会话里捞产物：按顺序、去重、不查盘")
f1 = d1 / "测试.md"
f1.write_text("# 你好\n", encoding="utf-8")
ghost = str(f1) + ".ghost"
msgs = [
    {"role": "assistant", "content": "写好了", "ui": {"arts": [
        {"path": str(f1), "name": "测试.md"}, {"path": ghost, "name": "x"}]}},
    {"role": "user", "content": "再来"},
    {"role": "assistant", "content": "又写好了", "ui": {"arts": [{"path": str(f1), "name": "测试.md"}]}},
]
got = artifacts.of_session(msgs)
ok(got == [str(f1), ghost], f"两次都记了、只留一份，实际 {got}")
ok(artifacts.of_session([]) == [], "空会话给空表")
ok(artifacts.of_session([{"role": "user", "content": "无 ui"}]) == [], "没有 ui 段的也别炸")

print("\n[3] 边界：只认目录——目录外的文件永远不动")
outside = TMP / "别处"
outside.mkdir(parents=True, exist_ok=True)
keep = outside / "用户的宝贝.txt"
keep.write_text("别动我", encoding="utf-8")
ok(artifacts.inside(d1, [str(f1), str(keep)]) == [str(f1)], "路径表这条边界还在（只留目录里的）")
fake = d1 / ".." / "逃出去.txt"
fake.write_text("x", encoding="utf-8")
ok(artifacts.inside(d1, [str(d1 / ".." / "逃出去.txt")]) == [], "`..` 绕不出去")
fake.unlink()
ok(artifacts.inside(d1, [str(d1 / "不存在.md")]) == [], "记着但盘上没有的，不算数")
ok(artifacts.inside(d1 / "没这个目录", [str(f1)]) == [], "目录都没了就给空表")

print("\n[4] size_of 报数、drop_dir 清干净")
(d1 / "子目录").mkdir()
(d1 / "子目录" / "a.bin").write_bytes(b"0" * 10)
n, sz = artifacts.size_of(d1)
ok((n, sz) == (2, f1.stat().st_size + 10), f"数到 2 个文件 {sz} 字节，实际 {(n, sz)}")
ok(artifacts.size_of(d1 / "没这个目录") == (0, 0), "目录没有就给 (0, 0)")
ok(artifacts.drop_dir(d1) == 2, "删掉 2 个文件（含子目录里的）")
ok(not d1.exists(), "目录整块没了")
ok(keep.exists(), "别处那份毫发无损")
ok(artifacts.drop_dir(d1) == 0, "已经没了也不报错")

print("\n[5] 提示词报了产物目录，且能补进额外目录（不然模型写不进去）")
cfg = config.load() if config.DATA_DIR == REAL_DATA else None
if cfg is None:                       # 临时 data 会把默认额外目录也带偏，按真目录算
    config.DATA_DIR = REAL_DATA
    cfg = config.load()
    config.DATA_DIR = TMP
roots = [Path(x) for x in (cfg.get("extra_roots") or [])]
ok(any(p.name == "artifacts" and p.parent.name == "data" for p in roots),
   f"data\\artifacts 进了额外目录名单，实际 {[p.name for p in roots]}")
ident = _local_identity()
text = SYSTEM_TMPL.format(work_dir="W", max_steps=8, art_dir="A\\art", access="完全",
                          access_hint="", memory="", pending="",
                          host=ident["host"], user=ident["user"],
                          home=ident["home"], os=ident["os"], engine=ident["engine"])
ok("这次会话的产物目录：A\\art" in text, "模板里带上了产物目录这一行")
ok("删掉这个会话" in text, "顺手说清了「删会话会连文件一起删」")
ok(ident["user"] in text and ident["home"] in text and "当前用户" in text,
   "模板带上了真实主机名 / 用户 / 用户目录，拼路径不用猜")
if ident["engine"]:
    ok(ident["engine"] in text and "本机引擎配置/日志目录" in text,
       "模板带上了本机引擎目录，别凭记忆编别的路径")
else:
    ok("本机引擎配置/日志目录" not in text, "没装引擎时不留空路径行")
ok(any(Path(x).resolve() == config.ROOT for x in roots),
   f"壳根目录进了额外名单，实际 {[Path(x).name for x in roots]}")
ok("不要去翻引擎脚本、旧面板目录" in text, "提示词要求核对服务优先调接口、不翻旧目录")
ok("密钥、口令、token 不要全串复述" in text, "提示词要求密钥不全串写进聊天记录")
SYSTEM_CHAT_TMPL.format(work_dir="W", max_steps=8, art_dir="A", access="完全",
                        access_hint="", memory="", pending="")     # 多传不多传都不许炸
ok(True, "不支持工具的模型那套模板照样能填")

print("\n[6] 主窗口：删除弹窗报件数，点否不动，点是真删")
from PySide6.QtWidgets import QApplication, QMessageBox         # noqa: E402
from ui.main_window import MainWindow                            # noqa: E402

# 窗口 resize / 关窗会落配置（右栏宽度）；此刻 DATA_DIR 还是临时目录，
# 不打桩就会把 TMP 产物目录写进用户真 config.json，攒成一堆残留名单。
saved_cfg = []
real_save = config.save
config.save = lambda c: saved_cfg.append(copy.deepcopy(c))

app = QApplication.instance() or QApplication([])
w = MainWindow()
w.resize(1200, 800)
app.processEvents()

sid = "2026-12-21-test1"
s = Session(sid=sid)
s.title = "测试场"
folder = artifacts.dir_of(sid, create=True)
a1 = folder / "成品.txt"
a1.write_text("好" * 4096, encoding="utf-8")          # 约 12 KB，够验到 KB 这一档
s.messages = [{"role": "assistant", "content": "写好了",
               "ui": {"arts": [{"path": str(a1), "name": "成品.txt", "size": a1.stat().st_size}]}}]
store.save(s)
w._metas = store.list_meta()

asked = []


def say(answer):
    def f(parent, title, text, *a, **k):
        asked.append(text)
        return answer
    return f


QMessageBox.question = say(QMessageBox.No)
w._delete_session(sid)
ok(len(asked) == 1, "问了一次")
ok("1 个产物" in asked[-1] and "KB" in asked[-1].upper(), f"弹窗报了件数与体积：{asked[-1]!r}")
ok(store.path_of(sid).exists() and a1.exists(), "点「否」：记录和文件都在")

QMessageBox.question = say(QMessageBox.Yes)
w._delete_session(sid)
ok(not store.path_of(sid).exists(), "点「是」：会话 json 真没了")
ok(not folder.exists(), "产物目录整块没了")
ok(keep.exists(), "别处的文件还是没动（这条最重要）")
ok(all(m["id"] != sid for m in w._metas), "侧栏列表里也清掉了")

print("\n[7] 删当前这一场：内存里的会话也得换掉，别又被存回去")
sid2 = "2026-12-21-test2"
s2 = Session(sid=sid2)
s2.title = "当前场"
s2.messages = [{"role": "user", "content": "你好"}]
store.save(s2)
f2 = artifacts.dir_of(sid2, create=True) / "图.txt"
f2.write_text("x", encoding="utf-8")
w.agent.use_session(s2)
w._metas = store.list_meta()
QMessageBox.question = say(QMessageBox.Yes)
w._delete_session(sid2)
app.processEvents()
ok(not store.path_of(sid2).exists(), "当前会话的 json 没了")
ok(w.agent.session.id != sid2, "内存里换成了新会话（不会一保存又写回来）")
ok(not artifacts.dir_of(sid2).exists(), "产物目录也没了")

w.close()
config.save = real_save
config.DATA_DIR = REAL_DATA
print(f"\n{PASS}/{PASS + FAIL} 通过，{FAIL} 失败")
shutil.rmtree(TMP, ignore_errors=True)
sys.exit(1 if FAIL else 0)

