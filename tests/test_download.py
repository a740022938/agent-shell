"""下载器的回归测试：真起一个本地服务器，把「下大文件」会出的岔子全演一遍。

要钉死的错（每一条都是真实会坑到人的）：

  1. **半截文件冒充完整文件**——没下全就改名，下次当成好模型加载，症状是「加载成功但胡言乱语」
  2. **续传接错位置**——服务器忽略 Range 时，把新字节接在旧 .part 后面，凑出一个坏文件
  3. **盘满才发现**——下到 90% 报「空间不足」，比压根不开始糟得多
  4. **4xx 无限重试**——404 重试三次只是浪费用户 3 倍时间
  5. **进度回调崩了把工具带崩**——回调是给人看的，坏了不许影响下载本身

全部跑在 127.0.0.1 的临时端口上，不联网。

跑法：venv\\Scripts\\python.exe tests\\test_download.py
"""
from __future__ import annotations

import hashlib
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core import download as dl                       # noqa: E402
from core.tools import registry                       # noqa: E402

PASS = FAIL = 0

PAYLOAD = bytes(range(256)) * 8192                    # 2MB，内容有规律但不好蒙
PAYLOAD_MD5 = hashlib.md5(PAYLOAD).hexdigest()

HITS: list = []                                       # 每个请求的 path + Range
FLAKY = {"n": 0}


def ok(cond, what: str) -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {what}")
    else:
        FAIL += 1
        print(f"  FAIL  {what}")


def md5(p: Path) -> str:
    return hashlib.md5(p.read_bytes()).hexdigest()


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _head(self, n: int) -> None:
        self.send_response(200)
        self.send_header("Content-Length", str(n))
        self.send_header("Accept-Ranges", "bytes")
        self.end_headers()

    def do_HEAD(self):                                # noqa: N802
        if self.path.startswith("/lying"):
            self._head(3 << 20)
        elif self.path.startswith("/nosize"):
            # 服务器不报大小：只能靠"连接关掉"界定结尾
            self.send_response(200)
            self.send_header("Connection", "close")
            self.end_headers()
        elif self.path.startswith("/404"):
            self.send_response(404)
            self.end_headers()
        else:
            self._head(len(PAYLOAD))

    def do_GET(self):                                 # noqa: N802
        HITS.append((self.path, self.headers.get("Range") or ""))
        p = self.path.split("?")[0]

        if p == "/404":
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return

        if p == "/norange":
            # 故意的：无视 Range，永远整份发 200
            self.send_response(200)
            self.send_header("Content-Length", str(len(PAYLOAD)))
            self.end_headers()
            self.wfile.write(PAYLOAD)
            return

        if p == "/lying":
            # 声称 3MB，只发 1MB 就断：模拟中途掉线
            self.send_response(200)
            self.send_header("Content-Length", str(3 << 20))
            self.end_headers()
            self.wfile.write(PAYLOAD[: 1 << 20])
            self.close_connection = True
            return

        if p == "/nosize":
            # 报头里不给大小（HTTP/1.0 靠关连接界定结尾）——真实世界里对着
            # 某些 CDN / 流式接口就是这个样子，这时只能拿人给的估计去比量级
            self.send_response(200)
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(PAYLOAD)
            self.close_connection = True
            return

        if p == "/flaky":
            FLAKY["n"] += 1
            if FLAKY["n"] == 1:
                self.send_response(500)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Length", str(len(PAYLOAD)))
            self.end_headers()
            self.wfile.write(PAYLOAD)
            return

        # /file 支持 Range
        rng = self.headers.get("Range") or ""
        start = 0
        if rng.startswith("bytes=") and "-" in rng:
            a, b = rng[6:].split("-", 1)
            if a.isdigit():
                start = int(a)
        body = PAYLOAD[start:]
        if start:
            self.send_response(206)
            self.send_header("Content-Range",
                             f"bytes {start}-{len(PAYLOAD) - 1}/{len(PAYLOAD)}")
        else:
            self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Accept-Ranges", "bytes")
        self.end_headers()
        # 分三次发，逼进度回调多走几次
        step = max(1, len(body) // 3)
        for i in range(0, len(body), step):
            self.wfile.write(body[i:i + step])
            self.wfile.flush()
            time.sleep(0.01)


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="dl-"))
    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{port}"

    old_tick = dl.TICK
    dl.TICK = 0.0                     # 让每次读块都回调，方便数次数
    try:
        # ---------------------------------------------------- 1. 协议与参数
        print("\n[1] 协议把关")
        for bad, why in (("file:///C:/Windows/win.ini", "file://"),
                         ("ftp://a.com/x", "ftp://"),
                         ("", "空网址"),
                         ("C:\\a.txt", "本地路径")):
            try:
                dl.download(bad, tmp / "x.bin")
                ok(False, f"{why} 应该被拒")
            except dl.DownloadError:
                ok(True, f"{why} 被拒")
            except Exception as e:                     # noqa: BLE001
                ok(False, f"{why} 抛的不是 DownloadError：{type(e).__name__}")

        # ---------------------------------------------------- 2. 正常下载
        print("\n[2] 正常下载")
        prog = []
        dst = tmp / "a" / "file.bin"
        r = dl.download(f"{base}/file", dst, progress=lambda d, t, s: prog.append((d, t)))
        ok(r["ok"], "下成功")
        ok(dst.exists() and md5(dst) == PAYLOAD_MD5, "内容逐字节对上")
        ok(r["part"] == "", "账里没有留下 .part")
        ok(not (tmp / "a" / "file.bin.part").exists(), "盘上也没有 .part")
        ok(r["size"] == len(PAYLOAD), f"大小 {r['size']} == {len(PAYLOAD)}")
        ok(len(prog) >= 2, f"进度回调走了 {len(prog)} 次（期望 ≥2）")
        ok(prog and prog[-1][0] == len(PAYLOAD), "最后一次回调的 done 等于总大小")

        # ---------------------------------------------------- 3. 续传
        print("\n[3] 断点续传")
        dst2 = tmp / "b" / "file.bin"
        dst2.parent.mkdir(parents=True, exist_ok=True)
        part2 = dst2.with_name(dst2.name + ".part")
        part2.write_bytes(PAYLOAD[: 1 << 20])           # 假装上次下到 1MB
        HITS.clear()
        r = dl.download(f"{base}/file", dst2)
        ok(r["ok"], "续传下成功")
        ok(md5(dst2) == PAYLOAD_MD5, "续传后内容逐字节对上")
        ok(r["resumed_from"] == 1 << 20, f"账里记着从 {r['resumed_from']} 处接的")
        ok(any("bytes=1048576-" in h for _, h in HITS), "真发了 Range: bytes=1048576-")
        ok(any(p == "/file" for p, _ in HITS), "请求打到了服务器")

        # ---------------------------------------------------- 4. 不支持续传
        print("\n[4] 服务器不支持 Range")
        dst3 = tmp / "c" / "file.bin"
        dst3.parent.mkdir(parents=True, exist_ok=True)
        part3 = dst3.with_name(dst3.name + ".part")
        part3.write_bytes(b"GARBAGE" * 1000)            # 旧 .part 是垃圾
        r = dl.download(f"{base}/norange", dst3)
        ok(r["ok"], "下成功")
        ok(md5(dst3) == PAYLOAD_MD5, "旧 .part 作废、整份重下（没把新字节接在垃圾后面）")

        # ---------------------------------------------------- 5. 中途断流
        print("\n[5] 中途断流")
        dst4 = tmp / "d" / "file.bin"
        r = dl.download(f"{base}/lying", dst4, retries=2)
        ok(not r["ok"], "断流判失败")
        ok("error" in r and r["error"], f"错误写清了原因：{r['error'][:60]}")
        ok(Path(r["part"]).exists(), ".part 留着，下次能接着下")
        ok(not dst4.exists(), "没把半截文件冒充成成品")

        # ---------------------------------------------------- 6. 4xx 不重试
        print("\n[6] 404 不重试")
        HITS.clear()
        dst5 = tmp / "e" / "file.bin"
        r = dl.download(f"{base}/404", dst5, retries=3)
        ok(not r["ok"], "404 判失败")
        ok("404" in r["error"], f"错误里有状态码：{r['error']}")
        gets = [h for p, h in HITS if p.startswith("/404") and h == ""]
        ok(len(HITS) <= 2, f"没反复重试（共 {len(HITS)} 次请求，HEAD 探大小那 1 次也算）")

        # ---------------------------------------------------- 7. 大小核对
        # 谁是事实、谁是估计，得分清楚：服务器报的 Content-Length 是事实，
        # expected_bytes 是人（或模型）按 MB 估出来的数，会差个 1%。
        # 真机踩过：模型把 28808040 字节估成 27.2MB，实际 27.47MiB，差 1% 就整份判失败，
        # 可文件明明下全了 —— 拿估计当尺子，就会把好文件判成坏文件。
        print("\n[7] 大小核对：服务器说的算，估计的只比量级")
        dst6 = tmp / "f" / "file.bin"
        r = dl.download(f"{base}/file", dst6, expected_bytes=len(PAYLOAD) + 4096)
        ok(r["ok"], "服务器给了真实大小 → 下完了就算成，估计差 4KB 不判死")
        ok(dst6.exists() and md5(dst6) == PAYLOAD_MD5, "落盘内容也对得上")

        dst6b = tmp / "f1" / "file.bin"
        r = dl.download(f"{base}/file", dst6b, expected_bytes=len(PAYLOAD) * 3)
        ok(r["ok"], "服务器给了真实大小 → 估计差 3 倍也不判死（以服务器为准）")

        # 服务器不报大小，只剩估计：比量级，差 1% 算对，差 3 倍算错
        dst7 = tmp / "f2" / "file.bin"
        r = dl.download(f"{base}/nosize", dst7, expected_bytes=int(len(PAYLOAD) * 1.01))
        ok(r["ok"], "没给大小时，估差 1% 仍算下完了")

        dst8 = tmp / "f3" / "file.bin"
        r = dl.download(f"{base}/nosize", dst8, expected_bytes=len(PAYLOAD) * 3)
        ok(not r["ok"], "没给大小时，差 3 倍要判死")
        ok(not dst8.exists() and Path(r["part"]).exists(), "判死时半成品留成 .part")

        # ---------------------------------------------------- 8. 磁盘预检
        print("\n[8] 磁盘预检")
        real_free = dl._free_bytes
        dl._free_bytes = lambda p: 1024 * 1024        # 只剩 1MB
        HITS.clear()
        try:
            dl.download(f"{base}/file", tmp / "g" / "file.bin")
            ok(False, "空间不够应该提前拒绝")
        except dl.DownloadError as e:
            ok("空间" in str(e), f"提前拒绝并说清原因：{str(e)[:50]}")
        finally:
            dl._free_bytes = real_free
        ok(not HITS, "拒绝发生在发请求之前（一个字节都没下）")

        # ---------------------------------------------------- 9. 重试
        print("\n[9] 5xx 自动重试")
        dst7 = tmp / "h" / "file.bin"
        r = dl.download(f"{base}/flaky", dst7, retries=3)
        ok(r["ok"], "第一次 500、第二次成功，最终下到")
        ok(r["attempts"] >= 2, f"账里记着试了 {r['attempts']} 次")
        ok(md5(dst7) == PAYLOAD_MD5, "内容对")

        # ---------------------------------------------------- 10. 回调坏了不影响下载
        print("\n[10] 进度回调抛异常")
        def boom(d, t, s):
            raise RuntimeError("界面挂了")
        dst8 = tmp / "i" / "file.bin"
        try:
            r = dl.download(f"{base}/file", dst8, progress=boom)
            ok(r["ok"], "回调抛异常也不影响下载本身")
        except Exception as e:                         # noqa: BLE001
            ok(False, f"回调的异常漏出来了：{type(e).__name__}: {e}")

        # ---------------------------------------------------- 11. 工具层
        print("\n[11] 工具层（含沙箱）")
        registry.configure({"work_dir": str(tmp), "extra_roots": [], "access": "full"})
        from core.tools.builtin import download as dl_tool   # noqa: F401  注册
        from core.tools import registry as reg
        text = reg.call("download_file", {"url": f"{base}/file", "save_to": "j/x.bin"})
        ok("下完了" in text, "工具返回人话")
        ok((tmp / "j" / "x.bin").exists(), "真落在工作目录里")
        msg = ""
        try:
            reg.call("download_file", {"url": f"{base}/file", "save_to": "C:\\Windows\\evil.bin"})
        except PermissionError as e:
            msg = str(e)
        ok("越界" in msg, "越界路径被沙箱拦住")
        bad = reg.call("download_file", {"url": "file:///C:/a.txt", "save_to": "k.bin"})
        ok("没下成" in bad and "http" in bad, "工具层把协议错误翻了人话")
        notfound = reg.call("download_file", {"url": f"{base}/404", "save_to": "l.bin"})
        ok("没下成" in notfound and "404" in notfound, "404 也翻成人话")
    finally:
        dl.TICK = old_tick
        srv.shutdown()

    print(f"\n下载器测试：{PASS} 通过 / {FAIL} 失败")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
