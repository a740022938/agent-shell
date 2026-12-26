"""proxy 探测回归测试：环境变量优先、活代理才用、死代理跳过、全死直连。

钉死的口径：
  1. 环境变量里的代理优先；端口探活通过才进代理表；
  2. 探不通的死代理跳过，所有候选都不通 → 空表（直连）；
  3. 本机常见代理端口自动探活；socks 这类 urllib 吃不下的协议过滤掉；
  4. opener 跟探测结果绑定缓存，结果变了才重建。

全部跑在 127.0.0.1 临时端口上，不联网、不扫外网。

跑法：venv\\Scripts\\python.exe tests\\test_proxy.py
"""
from __future__ import annotations

import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core import proxy  # noqa: E402

PASS = FAIL = 0
ENV_KEYS = ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY",
            "http_proxy", "https_proxy", "all_proxy")


def ok(cond, what: str) -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {what}")
    else:
        FAIL += 1
        print(f"  FAIL  {what}")


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"{}")


def _fresh() -> None:
    proxy._cache.update(ts=0.0, proxies={}, snap="")


def main() -> int:
    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    live = f"http://127.0.0.1:{port}"

    saved = {k: os.environ.get(k) for k in ENV_KEYS}
    saved_ports = proxy.LOCAL_PROXY_PORTS

    try:
        # ------------------------------------------------ 1. 环境变量活代理优先
        print("\n[1] 环境变量里的活代理被认出")
        for k in ENV_KEYS:
            os.environ.pop(k, None)
        os.environ["HTTP_PROXY"] = live
        _fresh()
        d = proxy.detect(force=True)
        ok(d.get("http") == live, f"环境变量活代理进表（{d}）")
        ok(d.get("https") == live, "https 兜底用同一个活端点")

        # ------------------------------------------------ 2. 死代理跳过，全死直连
        print("\n[2] 死代理跳过；都不通返回空表（直连）")
        proxy.LOCAL_PROXY_PORTS = ()
        os.environ["HTTP_PROXY"] = "http://127.0.0.1:59999"
        _fresh()
        d = proxy.detect(force=True)
        ok(not d, f"死代理被剥掉、空表直连（{d}）")

        # ------------------------------------------------ 3. 本机端口候选自动探活
        print("\n[3] 本机常见端口候选探活")
        for k in ENV_KEYS:
            os.environ.pop(k, None)
        proxy.LOCAL_PROXY_PORTS = (port,)
        _fresh()
        d = proxy.detect(force=True)
        ok(d.get("http", "").endswith(f":{port}"), f"本机活端口被认出（{d}）")

        # ------------------------------------------------ 4. socks 候选过滤
        print("\n[4] socks 协议不进 http 代理表")
        proxy.LOCAL_PROXY_PORTS = ()
        os.environ["HTTP_PROXY"] = "socks5://127.0.0.1:1080"
        _fresh()
        d = proxy.detect(force=True)
        ok(not d, f"socks 候选被过滤（{d}）")

        # ------------------------------------------------ 5. opener 绑定结果缓存
        print("\n[5] opener 随探测结果缓存，变了才重建")
        proxy.LOCAL_PROXY_PORTS = saved_ports
        for k in ENV_KEYS:
            os.environ.pop(k, None)
        _fresh()
        opener1 = proxy.proxy_opener()
        opener2 = proxy.proxy_opener()
        ok(opener1 is opener2, "代理结果不变时复用同一 opener")

        # ------------------------------------------------ 6. _split 解析口径
        print("\n[6] 地址解析")
        ok(proxy._split("127.0.0.1:7897") == ("http", "127.0.0.1", 7897),
           "裸 host:port 补 http 方案")
        ok(proxy._split("http://127.0.0.1:7897")[1:] == ("127.0.0.1", 7897),
           "带 scheme 正常解析")
        ok(proxy._split("socks5://127.0.0.1:1080") is None, "socks 判为不可用")
        ok(proxy._split("") is None, "空地址返回 None")
    finally:
        proxy.LOCAL_PROXY_PORTS = saved_ports
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        srv.shutdown()

    print(f"\n{'=' * 46}\n  PASS {PASS}   FAIL {FAIL}\n{'=' * 46}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
