"""下 gguf：支持断点续传，边下边报进度。

为什么自己写而不是 pip 装 huggingface_hub：这套 venv 是纯标准库的风格
（整个项目零第三方依赖跑起来的），下一个文件不值得引一条重依赖链。
urllib + Range 请求就够，断了重跑会接着下，不会从头再来。

跑法：
    python scripts/dl_gguf.py <url> <目标路径>
"""
from __future__ import annotations

import sys
import time
import urllib.request
from pathlib import Path

CHUNK = 1 << 20                 # 1MB 一读，进度够细也够快
UA = "doubao-agent-shell/1.0"


def human(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if abs(n) < 1024 or unit == "GB":
            return f"{n:.2f} {unit}"
        n /= 1024
    return f"{n:.2f} GB"


def main() -> int:
    if len(sys.argv) < 3:
        print("用法: dl_gguf.py <url> <目标路径>")
        return 2
    url, dst = sys.argv[1], Path(sys.argv[2])
    dst.parent.mkdir(parents=True, exist_ok=True)
    part = dst.with_suffix(dst.suffix + ".part")
    have = part.stat().st_size if part.exists() else 0

    req = urllib.request.Request(url, headers={"User-Agent": UA})
    if have:
        req.add_header("Range", f"bytes={have}-")
    try:
        resp = urllib.request.urlopen(req, timeout=60)
    except Exception as e:                        # noqa: BLE001
        print(f"连不上：{type(e).__name__}: {e}")
        return 1

    total = 0
    cr = resp.headers.get("Content-Range")
    if cr and "/" in cr:
        total = int(cr.rsplit("/", 1)[1])
    elif resp.headers.get("Content-Length"):
        total = int(resp.headers["Content-Length"]) + have
    if have and resp.status != 206:
        print("服务器不支持续传，从头下")
        have = 0
        part.unlink(missing_ok=True)

    print(f"开始：已有 {human(have)} / 共 {human(total) if total else '未知'}")

    t0 = time.time()
    done = have
    last = 0.0
    with open(part, "ab") as f:
        while True:
            buf = resp.read(CHUNK)
            if not buf:
                break
            f.write(buf)
            done += len(buf)
            now = time.time()
            if now - last >= 2:
                last = now
                speed = (done - have) / max(0.01, now - t0)
                pct = f"{done * 100 / total:.1f}%" if total else "?"
                eta = ""
                if total and speed > 0:
                    eta = f" 剩 {max(0, total - done) / speed / 60:.1f} 分钟"
                print(f"  {pct}  {human(done)}  {human(speed)}/s{eta}", flush=True)

    if total and done != total:
        print(f"没下完：{done} / {total}，重跑会接着下")
        return 3
    part.replace(dst)
    print(f"完成：{dst}  {human(dst.stat().st_size)}  用了 {(time.time() - t0) / 60:.1f} 分钟")
    return 0


if __name__ == "__main__":
    sys.exit(main())
