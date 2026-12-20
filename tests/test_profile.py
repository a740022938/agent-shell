"""自建浏览器档案的清理测试：能清的清了、不能动的原样还在。

这一刀的事故形态只有一个——**把登录态或扩展当缓存删了**，
所以断言的重点是「删完之后东西还在」：Cookies / Login Data / 扩展目录 / 历史，
一个字节都不能少。
"""
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import profile  # noqa: E402

PASS = FAIL = 0


def chk(name, ok, extra=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  ok  {name}")
    else:
        FAIL += 1
        print(f" FAIL {name}  {extra}")


def put(p: Path, n: int = 1024) -> Path:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"x" * n)
    return p


root = Path(tempfile.mkdtemp(prefix="prof-")) / "browser-profile"

# 能清的（这里顺手把它们的字节数记下来，断言就不用再抄一遍数字）
clear_paths = [
    put(root / "Cache" / "abc_0", 1024),
    put(root / "Cache" / "abc_1", 1024),
    put(root / "Code Cache" / "js" / "index", 1024),
    put(root / "component_crx_cache" / "blob", 4096),
    put(root / "BrowserMetrics" / "dump.pma", 1024),
    put(root / "BrowserMetrics-spare.pma", 1024),
    put(root / "Default" / "Service Worker" / "CacheStorage" / "sw", 1024),
    put(root / "Profile 1" / "Service Worker" / "ScriptCache" / "s1", 1024),
]

# 绝对不能动的
put(root / "Default" / "Cookies", 512)
put(root / "Default" / "Login Data", 512)
put(root / "Default" / "Preferences", 256)
put(root / "Default" / "Secure Preferences", 256)
put(root / "Local State", 128)
put(root / "Default" / "Extensions" / "abcd" / "1.0" / "manifest.json", 8192)
put(root / "Default" / "History", 2048)
put(root / "ProvenanceData" / "big.bin", 6 * 1024 * 1024)   # 够大，才会被点名
put(root / "Edge Wallet" / "wallet.db", 3000)

total = sum(f.stat().st_size for f in root.rglob("*") if f.is_file())
clearable = sum(p.stat().st_size for p in clear_paths)
chk("预置数据搭好了", total > clearable, (total, clearable))

print("— 盘点 —")
st = profile.stats(root)
chk("档案存在", st["exists"] is True)
chk("总量对得上", st["total_bytes"] == total, (st["total_bytes"], total))
chk("能清的字节数只算白名单", st["clear_bytes"] == clearable,
    (st["clear_bytes"], clearable))
chk("剩下的都算不敢动", st["keep_bytes"] == total - clearable)
chk("不敢动的里头点了名（ProvenanceData）",
    any(k == "ProvenanceData" for k, _ in st["keeps"]), st["keeps"])
chk("扩展目录不在「不敢动」的点名里（它在 Default 下面，算整体）",
    all(k != "Default" for k, _ in st["keeps"]), st["keeps"])
chk("登录态标志物认得出来",
    {"Login Data", "Preferences"} <= set(st["state"]), st["state"])
chk("白名单里 7 处（6 个目录 + 1 个文件）", st["clear_dirs"] == 7, st["clear_dirs"])

print("— 只算不删是默认 —")
got = profile.clear(root)
chk("dry_run 不删", got["freed"] == 0 and (root / "Cache").is_dir())
chk("dry_run 报出计划量", got["planned_bytes"] == clearable, got["planned_bytes"])

print("— 真清 —")
got = profile.clear(root, dry_run=False)
chk("释放量对得上", got["freed"] == clearable, (got["freed"], clearable))
chk("网页缓存没了", not (root / "Cache").exists())
chk("脚本编译缓存没了", not (root / "Code Cache").exists())
chk("组件包缓存没了", not (root / "component_crx_cache").exists())
chk("统计转储没了", not (root / "BrowserMetrics").exists()
    and not (root / "BrowserMetrics-spare.pma").exists())
chk("离线缓存没了", not (root / "Default" / "Service Worker" / "CacheStorage").exists())
chk("Profile 1 的离线脚本缓存也没了",
    not (root / "Profile 1" / "Service Worker" / "ScriptCache").exists())

print("— 该在的一个都不能少 —")
chk("Cookies 还在", (root / "Default" / "Cookies").is_file()
    and (root / "Default" / "Cookies").stat().st_size == 512)
chk("Login Data 还在", (root / "Default" / "Login Data").stat().st_size == 512)
chk("Preferences / Secure Preferences 还在",
    (root / "Default" / "Preferences").is_file()
    and (root / "Default" / "Secure Preferences").is_file())
chk("Local State 还在", (root / "Local State").is_file())
chk("扩展一个没删", (root / "Default" / "Extensions" / "abcd" / "1.0"
                     / "manifest.json").is_file())
chk("历史还在", (root / "Default" / "History").is_file())
chk("来源数据没动", (root / "ProvenanceData" / "big.bin").stat().st_size == 6 * 1024 * 1024)
chk("钱包没动", (root / "Edge Wallet" / "wallet.db").is_file())

st2 = profile.stats(root)
chk("清完能清的归零", st2["clear_bytes"] == 0, st2["clear_bytes"])
chk("清完登录态还在", "Login Data" in st2["state"])

print("— 边界 —")
chk("没有档案时 stats 不炸", profile.stats(root / "nowhere")["exists"] is False)
chk("没有档案时 clear 不炸", profile.clear(root / "nowhere", dry_run=False)["freed"] == 0)
chk("空档案也能算", isinstance(profile.stats(tempfile.mkdtemp(prefix="empty-")), dict))

import shutil  # noqa: E402
shutil.rmtree(root.parent, ignore_errors=True)

print(f"\n{PASS} 通过 / {FAIL} 失败")
sys.exit(1 if FAIL else 0)
