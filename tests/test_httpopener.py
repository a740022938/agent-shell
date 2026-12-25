"""httpopener 回归测试：本机/回环端点必须绕过代理直连。

要钉死的错：

  1. 开了环境/系统代理（HTTP_PROXY 指向另一台机器）后，urllib 默认把
     `127.0.0.1:xxxx` 的本地请求也丢给外部代理；远端代理在它自己机器上找
     回环地址，回 HTTP 503，表现就是"一开代理壳子连不上本地模型"。
  2. 本机判定不能只认 `127.0.0.1`：`localhost`、`::1`、`0.0.0.0`、`127.x`
     整段回环都得算本机；外网域名（api.deepseek.com 等）不能被误判成本机。
  3. 直连 opener 不挂读环境变量的代理处理器；外网端点仍走默认 opener。

全部跑在 127.0.0.1 临时端口上，不联网、不碰外网。

跑法：venv\\Scripts\\python.exe tests\\test_httpopener.py
"""
from __future__ import annotations

import os
import sys
import threading
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core import httpopener  # noqa: E402

PASS = FAIL = 0


def ok(cond, what: str) -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {what}")
    else:
        FAIL += 1
        print(f"  FAIL  {what}")


def _proxy_proxies(opener) -> dict:
    """取 opener 里代理处理器的代理表；没有代理处理器就返回空 dict（纯直连）。"""
    for h in opener.handlers:
        if type(h).__name__ == "ProxyHandler":
            return dict(getattr(h, "proxies", {}) or {})
    return {}


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):                        # 别往 stderr 刷日志
        pass

    def do_GET(self):
        body = b'{"ok": true}'
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def main() -> int:
    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{port}"

    # 记下原值，测完还原，别污染后面的用例
    saved = {k: os.environ.get(k) for k in
             ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY",
              "http_proxy", "https_proxy", "all_proxy",
              "NO_PROXY", "no_proxy")}

    try:
        # ------------------------------------------------ 1. 本机判定
        print("\n[1] 本机/回环判定")
        local_urls = [
            f"http://127.0.0.1:{port}/v1/models",
            f"http://localhost:{port}/v1/models",
            "http://[::1]:8686/v1/models",
            "http://0.0.0.0:8686/health",
            "http://127.5.6.7:8686",
        ]
        for u in local_urls:
            ok(httpopener.is_local_url(u), f"判定为本机：{u}")

        remote_urls = [
            "https://api.deepseek.com/v1",
            "https://example.com/x",
            "http://192.168.31.128:1082",
            "http://10.0.0.5:8080",
        ]
        for u in remote_urls:
            ok(not httpopener.is_local_url(u), f"判定为外网：{u}")

        ok(httpopener.host_of("http://user:pass@127.0.0.1:8686/v1") == "127.0.0.1",
           "host_of 剥掉账号密码和端口")
        ok(httpopener.host_of("http://[::1]:8686/") == "::1",
           "host_of 剥掉 IPv6 方括号")

        # ------------------------------------------------ 2. 伪造代理环境
        print("\n[2] 置坏代理 + 清 NO_PROXY，复现回环被劫持现场")
        bad = "http://127.0.0.1:59999"
        for k in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY",
                  "http_proxy", "https_proxy", "all_proxy"):
            os.environ[k] = bad
        for k in ("NO_PROXY", "no_proxy"):
            os.environ.pop(k, None)

        # 默认 opener 的代理表应当读到坏代理（证明旁路确实必要）
        default_proxies = _proxy_proxies(urllib.request.build_opener())
        ok(bad in default_proxies.values(),
           f"默认 opener 会吃环境里的坏代理（{default_proxies}）")

        # 直连 opener 的代理表必须为空，不看环境变量
        direct_proxies = _proxy_proxies(httpopener.direct_opener())
        ok(not direct_proxies, f"直连 opener 代理表为空（实际：{direct_proxies}）")

        # ------------------------------------------------ 3. 本地仍直连 200
        print("\n[3] 本地端点经直连 opener 拿到 200")
        req = urllib.request.Request(base + "/v1/models")
        with httpopener.open(base, req, 5) as r:
            ok(r.status == 200, "坏代理环境下本地请求仍 200")

        # 对照：默认 opener 在这种现场会把本地请求丢给坏代理，应当失败——
        # 证明旁路确实必要（不是本地服务本身挂了）。
        try:
            with urllib.request.urlopen(
                    urllib.request.Request(base + "/v1/models"), timeout=4):
                default_ok = True
        except Exception:                       # noqa: BLE001
            default_ok = False
        ok(not default_ok, "默认路径在坏代理+无豁免下确实落空（旁路有意义）")

        # ------------------------------------------------ 4. 分流判定
        print("\n[4] 外网端点不被强制走直连 opener")
        ok(httpopener.is_local_url(base), "本地 base 判为本机")
        ok(not httpopener.is_local_url("https://api.deepseek.com/v1"),
           "云端地址不判为本机")
    finally:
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
