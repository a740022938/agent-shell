"""验证用：节流 HTTP 服务。专门用来在界面上**看清**下载进度。

本地回环下一份文件是几百 MB/s，进度条一闪就没了，看不出到底有没有在上报。
这个服务把速度压到 2MB/s，20MB 的文件要下 10 秒，够看清每一次刷新。

跑法：
    python scripts/serve_slow.py 8799 20     # 端口 8799，造 20MB

支持 Range（要验续传），也支持 HEAD（下载器先探大小）。
只用来验证，别拿它当正经服务。
"""
from __future__ import annotations

import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

RATE = 2 << 20          # 2MB/s
SLICE = 64 << 10        # 64KB 一发
PAUSE = SLICE / RATE    # 每发一片歇多久


def make_handler(size: int):
    # 内容用可校验的规律字节，下完能直接比
    body = bytes((i * 7 + 11) & 0xFF for i in range(size))

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_HEAD(self):                          # noqa: N802
            self.send_response(200)
            self.send_header("Content-Length", str(size))
            self.send_header("Accept-Ranges", "bytes")
            self.end_headers()

        def do_GET(self):                           # noqa: N802
            rng = self.headers.get("Range") or ""
            start = 0
            if rng.startswith("bytes=") and rng[6:].split("-", 1)[0].isdigit():
                start = int(rng[6:].split("-", 1)[0])
            chunk = body[start:]
            if start:
                self.send_response(206)
                self.send_header("Content-Range", f"bytes {start}-{size - 1}/{size}")
            else:
                self.send_response(200)
            self.send_header("Content-Length", str(len(chunk)))
            self.send_header("Accept-Ranges", "bytes")
            self.end_headers()
            for i in range(0, len(chunk), SLICE):
                try:
                    self.wfile.write(chunk[i:i + SLICE])
                    self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError):
                    return                          # 客户端主动断了，正常
                time.sleep(PAUSE)

    return H


def main() -> int:
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8799
    size = int(sys.argv[2]) * (1 << 20) if len(sys.argv) > 2 else 20 << 20
    srv = ThreadingHTTPServer(("127.0.0.1", port), make_handler(size))
    print(f"节流服务：http://127.0.0.1:{port}/big.bin  {size / (1 << 20):.0f}MB  "
          f"2MB/s（约 {size / RATE:.0f} 秒下完）", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
