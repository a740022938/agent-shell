"""下文件：断点续传 + 进度 + 磁盘预检。纯标准库，零第三方依赖。

和 `net.py` 的分工：net 是「发一次请求、看答复」，读完 4MB 就截断，二进制要么进
附件要么得自己 save_to；这里是「把一个文件完整搬下来」，几个 GB 也照搬，边搬边报
进度。两者都走 urllib，但取舍相反，别合并。

三条规矩，都是踩过坑才立的：
1. **先探大小、再比磁盘**。下到一半发现盘满，比压根不开始糟得多。
2. **写 .part，成功才改名**。半截文件叫 `.gguf` 比没有更坑——下次会当成好模型加载。
3. **服务器不支持续传就从头下**，不许把新字节接在旧 .part 后面凑一个坏文件。
   判据是 206；回 200 就说明 Range 被忽略，旧的前缀一律作废。
"""
from __future__ import annotations

import os
import ssl
import time
import urllib.error
import urllib.request
from pathlib import Path

CHUNK = 1 << 20                  # 1MB 一读
UA = "doubao-agent-shell/1.0 (+local agent)"
TICK = 0.5                       # 进度回调最小间隔（秒），太密界面刷不动
DISK_MARGIN = 64 << 20           # 给目标盘多留 64MB，别把系统盘钉死


class DownloadError(Exception):
    """下载失败。消息直接给人看，写清楚是网络、磁盘还是校验的问题。"""


def human(n: float) -> str:
    """人话单位。字节按整数说——状态栏出现「0.0 字节」会让人以为没读到数；
    到了 KB 以上才有一位小数，那时半兆、3.2G 的小数是有意义的。"""
    n = float(n)
    if abs(n) < 1024:
        return f"{int(round(n))} 字节"
    for unit in ("KB", "MB", "GB"):
        n /= 1024
        if abs(n) < 1024 or unit == "GB":
            return f"{n:.1f} {unit}"
    return f"{n:.1f} GB"


def _opener(allow_insecure: bool):
    if not allow_insecure:
        return urllib.request.build_opener()
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    return urllib.request.build_opener(urllib.request.HTTPSHandler(context=ctx))


def _check_url(url: str) -> None:
    low = (url or "").strip().lower()
    if not (low.startswith("http://") or low.startswith("https://")):
        raise DownloadError(f"只认 http:// 或 https:// 开头的网址，收到的是：{url[:120]}")


def _probe(opener, url: str, timeout: float, headers: dict) -> int:
    """问服务器这个文件多大。探不到就返回 0（照样下，只是没有百分比）。

    先试 HEAD；不少静态托管不支持 HEAD，退一步发 `Range: bytes=0-0` 读 Content-Range。
    """
    try:
        req = urllib.request.Request(url, headers=dict(headers), method="HEAD")
        with opener.open(req, timeout=timeout) as r:
            n = int(r.headers.get("Content-Length") or 0)
            if n:
                return n
    except Exception:                    # noqa: BLE001
        pass
    try:
        h = dict(headers)
        h["Range"] = "bytes=0-0"
        req = urllib.request.Request(url, headers=h)
        with opener.open(req, timeout=timeout) as r:
            cr = r.headers.get("Content-Range") or ""
            if "/" in cr:
                tail = cr.rsplit("/", 1)[1].strip()
                if tail.isdigit():
                    return int(tail)
            return int(r.headers.get("Content-Length") or 0)
    except Exception:                    # noqa: BLE001
        return 0


def _free_bytes(path: Path) -> int:
    """目标盘还剩多少字节。目录还没建就往上找到存在的祖先，探不到返回 -1。"""
    import shutil
    anchor = path
    while not anchor.exists() and anchor.parent != anchor:
        anchor = anchor.parent
    try:
        return int(shutil.disk_usage(str(anchor)).free)
    except Exception:                    # noqa: BLE001
        return -1


def _tick(progress, done: int, total: int, note: str = "") -> None:
    """调一次进度回调。回调是给人看的，它坏了不许把下载带停。"""
    if progress is None:
        return
    try:
        progress(done, total, note)
    except Exception:                    # noqa: BLE001
        pass


def download(url: str, save_to, *, expected_bytes: int = 0, timeout: float = 60,
             retries: int = 3, resume: bool = True, allow_insecure: bool = False,
             progress=None) -> dict:
    """把 url 完整下到 save_to。返回一份账，不抛异常（除参数错误）。

    progress(done, total, 文本) 大约每 0.5 秒调一次；total 未知时传 0。
    """
    _check_url(url)
    dst = Path(save_to).expanduser()
    dst.parent.mkdir(parents=True, exist_ok=True)
    part = dst.with_name(dst.name + ".part")

    have = part.stat().st_size if (resume and part.exists()) else 0
    if have and not resume:
        part.unlink(missing_ok=True)
        have = 0

    opener = _opener(allow_insecure)
    headers = {"User-Agent": UA, "Accept": "*/*"}

    total = _probe(opener, url, timeout, headers)
    if expected_bytes and total and expected_bytes != total:
        # 不直接判死：有的服务器 Content-Length 是压缩后长度。只记进账里，下完再核。
        pass
    want = expected_bytes or total
    if want:
        free = _free_bytes(dst)
        if free >= 0 and free < want - have + DISK_MARGIN:
            raise DownloadError(
                f"磁盘空间不够：要下 {human(want - have)}，"
                f"{dst.parent} 只剩 {human(free)}（还留了 {human(DISK_MARGIN)} 余量）")

    attempts = 0
    resumed_from = have
    started = have
    t0 = time.time()
    last_tick = 0.0
    done = have
    error = ""
    while attempts < max(1, retries):
        attempts += 1
        req = urllib.request.Request(url, headers=dict(headers))
        if done:
            req.add_header("Range", f"bytes={done}-")
        try:
            resp = opener.open(req, timeout=timeout)
        except urllib.error.HTTPError as e:
            error = f"服务器回 {e.code} {e.reason}"
            if 400 <= e.code < 500 and e.code != 416:
                break                    # 4xx 重试也没用
            time.sleep(min(3, attempts))
            continue
        except Exception as e:           # noqa: BLE001
            error = f"{type(e).__name__}: {e}"
            time.sleep(min(3, attempts))
            continue

        with resp:
            code = getattr(resp, "status", None) or resp.getcode()
            cr = resp.headers.get("Content-Range") or ""
            if "/" in cr:
                tail = cr.rsplit("/", 1)[1].strip()
                if tail.isdigit():
                    total = int(tail)
            elif resp.headers.get("Content-Length"):
                # 206 的 Content-Length 是「剩下多少」，200 的是「整份多大」。
                # 这里混一次，续传就会被算成「永远差一截」，然后一直重下。
                cl = int(resp.headers["Content-Length"])
                total = done + cl if code == 206 else cl
            elif not total:
                total = 0

            if done and code != 206:
                # Range 被忽略：旧的 .part 不可信，整份重来
                done = 0
                part.unlink(missing_ok=True)
                error = "服务器不支持续传，从头下"
                _tick(progress, 0, total or 0, "服务器不支持续传，从头下")
            elif done:
                error = ""

            mode = "ab" if done else "wb"
            try:
                with open(part, mode) as f:
                    while True:
                        buf = resp.read(CHUNK)
                        if not buf:
                            break
                        f.write(buf)
                        done += len(buf)
                        now = time.time()
                        if progress and now - last_tick >= TICK:
                            last_tick = now
                            _tick(progress, done, total or 0)
            except Exception as e:       # noqa: BLE001
                error = f"下到 {human(done)} 时断了：{type(e).__name__}: {e}"
                time.sleep(min(3, attempts))
                continue

        if total and done < total:
            error = f"没下完：{human(done)} / {human(total)}，再试一次会接着下"
            time.sleep(min(3, attempts))
            continue
        break

    size = part.stat().st_size if part.exists() else 0
    if not part.exists():
        # 一个字节都没落下来（404、连不上、探大小后就被拒）：没有可改名的东西
        return {"ok": False, "path": str(dst), "part": "", "size": 0,
                "total": expected_bytes or total, "seconds": time.time() - t0,
                "attempts": attempts, "resumed_from": resumed_from, "speed": 0.0,
                "error": error or "一个字节都没下到"}
    # 谁说了算：服务器给的 Content-Length 是**事实**，expected_bytes 是**估计**。
    # 拿估计当尺子去精确比对，就会把下全的文件判成没下（真机踩过：模型把 28808040 字节
    # 按 1MB=1000000 估成 27.2，实际 27.47 MiB，差 1% 就整份判失败）。
    real = total or 0
    if real and size != real:
        return {"ok": False, "path": str(dst), "part": str(part), "size": size,
                "total": real, "seconds": time.time() - t0, "attempts": attempts,
                "resumed_from": resumed_from, "speed": 0.0,
                "error": error or f"没下完：下到 {human(size)}，服务器说是 {human(real)}"
                                  f"（.part 留着，再跑一次会接着下）"}
    if not real and expected_bytes:
        # 没真实大小、只有估计：比量级，不给字节级要求（差 5% 或 1MB 以内都算对得上）
        slack = max(int(expected_bytes * 0.05), 1 << 20)
        if abs(size - expected_bytes) > slack:
            return {"ok": False, "path": str(dst), "part": str(part), "size": size,
                    "total": expected_bytes, "seconds": time.time() - t0,
                    "attempts": attempts, "resumed_from": resumed_from, "speed": 0.0,
                    "error": error or f"大小差太多：下到 {human(size)}，你说的是 "
                                      f"{human(expected_bytes)}（差超过 5%）"}
    want = real or expected_bytes

    try:
        part.replace(dst)
    except OSError as e:
        return {"ok": False, "path": str(dst), "part": str(part), "size": size,
                "total": want, "seconds": time.time() - t0, "attempts": attempts,
                "resumed_from": resumed_from, "speed": 0.0,
                "error": f"下好了但改名失败（文件可能正被占用）：{e}"}

    seconds = max(0.001, time.time() - t0)
    _tick(progress, size, size)
    return {"ok": True, "path": str(dst), "part": "", "size": size,
            "total": want or size, "seconds": seconds, "attempts": attempts,
            "resumed_from": resumed_from,
            "speed": (size - started) / seconds if resumed_from else size / seconds,
            "error": ""}
