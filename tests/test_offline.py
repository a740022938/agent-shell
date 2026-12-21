"""断网后手：认得出"没网"，也说得清"本机那条路通不通"。

核法：① 归类——三种英文报错各归对一类；② 真探——本机那两台现在都没起，
提示里就得说"没起、去点启动器"；③ 起一台假的本地服务（真的 /v1/models 回 200），
提示里就得说"起着、切过去就能干"；④ 真打客户端——指向一个没人听的端口，
异常文本里不该再出现裸的 Errno。
"""
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import config, offline  # noqa: E402
from core.client import LLMClient, ModelError  # noqa: E402

checks = []


def chk(name, ok, detail=""):
    checks.append(bool(ok))
    print(("  ok  " if ok else "  NG  ") + name + (f"   [{detail}]" if detail else ""))


class _Srv(BaseHTTPRequestHandler):
    def do_GET(self):
        body = json.dumps({"data": [{"id": "qwen4-35b-a3b-balanced"}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


def cfg_with(local_url: str, provider: str = "deepseek",
             cloud_url: str = "http://127.0.0.1:9/v1",
             strata_url: str = "http://127.0.0.1:9/v1") -> dict:
    return {
        "provider": provider,
        "providers": {
            "local": {"label": "本地 llama.cpp", "base_url": local_url,
                      "model": "qwen4", "api_key": "sk-local"},
            "strata": {"label": "Strata（本机 8080）", "base_url": strata_url,
                       "model": "qwen4-35b-a3b-balanced", "api_key": "sk-strat"},
            "deepseek": {"label": "DeepSeek", "base_url": cloud_url,
                         "model": "deepseek-flash", "api_key": "sk-x"},
        },
    }


def main():
    print("1. 归类")
    cases = [
        ("<urlopen error [Errno 11001] getaddrinfo failed>", "offline"),
        ("[Errno -2] Name or service not known", "offline"),
        ("[WinError 10051] 网络不可达", "offline"),
        ("<urlopen error [WinError 10061] 由于目标计算机积极拒绝，无法连接。>", "refused"),
        ("Connection refused", "refused"),
        ("The read operation timed out", "slow"),
        ("[WinError 10060] 连接尝试失败", "slow"),
        ("HTTP Error 500: Internal Server Error", "other"),
        ("", "other"),
    ]
    for text, want in cases:
        got = offline.classify(text)
        chk(f"{text[:38] or '（空）'} → {want}", got == want, got)

    # 本机地址一律给死端口（9 号从来没人听）：测试自己造"都没起"，不借这台机器的现状——
    # 演练当晚 Strata 真起着，这三条立刻挂过。
    print("\n2. 本机没起时，提示指向启动器")
    c = cfg_with("http://127.0.0.1:8686/v1")
    say = offline.hint(c, "deepseek", "<urlopen error [Errno 11001] getaddrinfo failed>")
    chk("认成「没网」", "没网" in say, say)
    chk("说了云端要网、该换本机", "换本机" in say, say)
    chk("点名本机两台，并说都没起", "没起" in say and "本地 llama.cpp" in say and "Strata" in say, say)
    chk("指向桌面启动器", "启动器" in say, say)
    chk("没有裸的 Errno 甩给用户", "Errno" not in say, say)

    print("\n3. 本机起着时，提示指向「切过去」")
    srv = HTTPServer(("127.0.0.1", 0), _Srv)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        c2 = cfg_with(f"http://127.0.0.1:{port}/v1")
        say2 = offline.hint(c2, "deepseek", "<urlopen error [Errno 11001] getaddrinfo failed>")
        chk("认出本机那台起着", "起着" in say2, say2)
        chk("说「切过去就能不靠网接着干」", "切过去" in say2 and "不靠网" in say2, say2)
        say3 = offline.hint(c2, "local", "<urlopen error [WinError 10061] refused>")
        chk("本机自己不通时说「没起」", "没起" in say3, say3)
        chk("没有一台起着，就不劝人「切过去」", "起着" not in say3, say3)
    finally:
        srv.shutdown()

    print("\n4. 真打客户端：异常文本是人话")
    # .invalid 是保留域名，永远解析不出来——这就是"没网"那一刻的真实样子
    c3 = cfg_with("http://127.0.0.1:8686/v1", cloud_url="http://no-such-host.invalid/v1")
    cli = LLMClient(c3)
    try:
        cli.stream([{"role": "user", "content": "在吗"}], [])
        chk("该失败却成功了", False, "没抛异常")
    except ModelError as e:
        msg = str(e)
        chk("抛的是 ModelError", True, msg[:100])
        chk("说清连的是哪台", "DeepSeek" in msg, msg[:100])
        chk("带上后手建议", "后手" in msg, msg[:160])
        chk("没网时不说成「没起」", "没网" in msg, msg[:160])
        chk("不把英文异常名甩给用户", "Errno" not in msg and "WinError" not in msg, msg[:160])

    ok = all(checks)
    print(f"\n断网后手测试 {sum(checks)}/{len(checks)}:", "通过" if ok else "失败")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
