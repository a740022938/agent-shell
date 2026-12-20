"""自建浏览器的档案（data/browser-profile）：哪些能清、哪些一个字节都别动。

这跟「清缓存」一键清空不是一回事。这个 profile 是 `mcp/browser_server.py` 用
`--user-data-dir` 自己造的一份 Edge 档案，里头同时住着两类东西：

  能清的：网页缓存、脚本编译缓存、GPU 缓存、组件包下载缓存、崩溃转储、广告过滤规则表
          ——删了浏览器自己重建，代价只是下次打开网页慢一点。
  不能动的：**登录态**（Cookies / Login Data / Preferences）、**装过的扩展**、
          历史、钱包、Sync 数据 ——删了要重登、扩展要重装，这是真损失。

所以这里只给一张白名单：白名单里的才删，其余一律报大小不动手。
判断标准一句话：**删掉之后用户需不需要重新做一遍什么？** 需要，就不在白名单里。
"""
import shutil
from pathlib import Path

from . import config


def path() -> Path:
    return config.data_dir("browser-profile")


# 档案根下的整目录：纯缓存 / 可重建
CLEAR_DIRS = (
    "Cache",                    # 网页缓存（新旧 Edge 都可能有）
    "Code Cache",               # JS 编译缓存
    "GPUCache",
    "GPUPersistentCache",
    "ShaderCache",
    "GrShaderCache",
    "DawnCache",
    "DawnGraphiteCache",
    "DawnWebGPUCache",
    "GraphiteDawnCache",
    "component_crx_cache",      # Edge 组件包下载缓存，会重新下
    "Subresource Filter",       # 广告过滤规则表，会重新下
    "Safe Browsing",            # 安全名单，会重新下
    "Crashpad",                 # 崩溃现场
    "BrowserMetrics",           # 使用统计转储
)

# 档案根下的单文件
CLEAR_FILES = ("BrowserMetrics-spare.pma",)

# 每个 Default / Profile N 下面还能清的（跟站点有关，不含站点数据本身）
PROFILE_SUBDIRS = ("Service Worker/CacheStorage", "Service Worker/ScriptCache")

# 给人看的一句话说明，按目录名取
WHY = {
    "Cache": "网页缓存",
    "Code Cache": "脚本编译缓存",
    "GPUCache": "GPU 缓存",
    "GPUPersistentCache": "GPU 持久缓存",
    "ShaderCache": "着色器缓存",
    "GrShaderCache": "着色器缓存",
    "DawnCache": "图形缓存",
    "DawnGraphiteCache": "图形缓存",
    "DawnWebGPUCache": "图形缓存",
    "GraphiteDawnCache": "图形缓存",
    "component_crx_cache": "组件包下载缓存",
    "Subresource Filter": "广告过滤规则",
    "Safe Browsing": "安全名单",
    "Crashpad": "崩溃现场",
    "BrowserMetrics": "使用统计转储",
    "Service Worker/CacheStorage": "离线缓存",
    "Service Worker/ScriptCache": "离线脚本缓存",
}

# 登录态的「标志物」：只要它们在，就说明不用重登
STATE_FILES = ("Cookies", "Login Data", "Login Data For Account",
               "Preferences", "Secure Preferences", "Local State")


def exists() -> bool:
    return path().is_dir()


def _profiles(root: Path) -> list:
    try:
        return [p for p in root.iterdir()
                if p.is_dir() and (p.name == "Default" or p.name.startswith("Profile"))]
    except OSError:
        return []


def _size(p: Path) -> int:
    """目录或文件的字节数；读不了就算 0，不炸。"""
    try:
        if p.is_file():
            return p.stat().st_size
        total = 0
        for f in p.rglob("*"):
            try:
                if f.is_file():
                    total += f.stat().st_size
            except OSError:
                continue
        return total
    except OSError:
        return 0


def clearables(root=None) -> list:
    """白名单里的那些路径（存在才算）。"""
    r = Path(root) if root else path()
    out = []
    for name in CLEAR_DIRS:
        p = r / name
        if p.is_dir():
            out.append(p)
    for name in CLEAR_FILES:
        p = r / name
        if p.is_file():
            out.append(p)
    for prof in _profiles(r):
        for sub in PROFILE_SUBDIRS:
            p = prof / sub
            if p.is_dir():
                out.append(p)
    return out


def state_ok(root=None) -> list:
    """登录态还在不在：返回找到的标志物名单（空 = 一个都没了，得重新登）。"""
    r = Path(root) if root else path()
    found = []
    for cand in [r / "Local State"] + [p / f for p in _profiles(r) for f in STATE_FILES]:
        try:
            if cand.is_file() and cand.stat().st_size > 0:
                found.append(cand.name)
        except OSError:
            continue
    return found


def stats(root=None) -> dict:
    """盘点：总共多大、能清多少、不能动的里面谁最占地方。"""
    r = Path(root) if root else path()
    if not r.is_dir():
        return {"exists": False, "total_bytes": 0, "clear_bytes": 0,
                "clear_dirs": 0, "keep_bytes": 0, "keeps": [], "state": []}

    total = _size(r)
    clear_list = clearables(r)
    clear_bytes = sum(_size(p) for p in clear_list)

    # 不敢动的：根目录下不在白名单、又不是 Default 那套的
    keeps = []
    try:
        for e in r.iterdir():
            if e.name in CLEAR_DIRS or e.name in CLEAR_FILES:
                continue
            if e.is_dir() and (e.name == "Default" or e.name.startswith("Profile")):
                continue
            n = _size(e)
            if n >= 5 * 1024 * 1024:
                keeps.append((e.name, n))
    except OSError:
        pass
    keeps.sort(key=lambda x: -x[1])

    return {
        "exists": True,
        "total_bytes": total,
        "clear_bytes": clear_bytes,
        "clear_dirs": len(clear_list),
        "keep_bytes": max(0, total - clear_bytes),
        "keeps": keeps[:4],
        "state": state_ok(r),
    }


def clear(root=None, dry_run: bool = True) -> dict:
    """清白名单里的东西。默认只算不删。

    浏览器正在跑的时候有些文件是锁着的——删不掉就跳过，别让整次清理半途炸掉。
    清完再核一遍登录态标志物，返回里带 `state_after`，界面可以照实说。
    """
    r = Path(root) if root else path()
    targets = clearables(r)
    info = stats(r)
    freed = 0
    hit = 0
    if not dry_run:
        for p in targets:
            n = _size(p)
            ok = True
            try:
                if p.is_file():
                    p.unlink()
                else:
                    _rmtree(p)
            except OSError:
                ok = False
            if ok and not p.exists():
                freed += n
                hit += 1
    return {"freed": freed, "dirs": hit if not dry_run else len(targets),
            "planned": len(targets), "planned_bytes": info["clear_bytes"],
            "state": state_ok(r)}


def _rmtree(p: Path) -> None:
    """删整棵树，锁住的跳过。

    用 shutil 的 ignore_errors：浏览器正在跑时总有几个文件被占着，
    为一个文件放弃整棵树不划算；删不掉的那些留着，下次再清。
    """
    shutil.rmtree(p, ignore_errors=True)
