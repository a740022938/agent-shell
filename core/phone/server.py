"""局域网手机接入服务：标准库 HTTP + SSE，token 鉴权。

不引第三方 Web 框架：`http.server.ThreadingHTTPServer` 足够一个单会话手机端。
路由：
  GET  /              手机对话页（= /v2，老内联页已下线）
  GET  /v2            手机对话页 v2（真静态资源，见 static/v2/）
  GET  /v2/<asset>    v2 的 css/js（带 ETag，改一行只重下那一块）
  GET  /events        SSE 长连接，回流内核事件
  GET  /api/state     空闲/忙碌 + 会话历史 + 角色清单
  GET  /api/launchers 本机启动器清单 + 各自探活（探活在电脑这侧做）
  GET  /qr            二维码 PNG（软导入 qrcode，缺库回 404）
  POST /api/chat      发消息
  POST /api/approval  审批回送（允许/拒绝）
  POST /api/answer    提问选项回送
  POST /api/grant     目录授权回送
  POST /api/persona   切角色档（下一句生效）
  POST /api/launcher/fire  点「启动」，只认清单里登记过的路径
  POST /api/launcher/close  点「关闭」，只关「从这儿起、且记着了进程」的那几个
  POST /api/models/probe   问服务端 GET /models，把线上模型清单捞回来（只返回、不落盘）

鉴权：三种入口，都比较哈希、不比较明文——
  ① 页面入场券 `?token=`：**只在换票这一刻有效**，验证后立刻发一张 HttpOnly 会话
     cookie（`halm=<票>`）并 302 到不带参数的 `/`，钥匙从此不进地址栏、不留在
     浏览历史和截屏里（S7b-4 / P2-1 后半）；
  ② 会话 cookie——页面之后所有请求（含 SSE、下载、上传）都靠它；
  ③ 请求头 `X-Token` / query `?token=`——保留给脚本与旧的二维码直连，兼容用。
局域网内只防随手连，真要暴露公网必须再加白名单/HTTPS（第二阶段的事，先不做）。
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import sys
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from core import artifacts, attach, convert, launchers, personas, think, tools, tts as tts_engine
from core.infra import config, events, store
from core.infra.logging import log
from core.phone import netutil
from core.phone.remote import RemoteAgent
from core.phone.tokens import COOKIE_NAME, FileTokens, SessionAuth, digest
from core.phone.static import v2_asset, v2_page

# 任务详情下发白名单：只给手机端用得上的字段。goal / acceptance 是用户自己写进去的，
# artifacts 里的 path 会换成 file token；evidence（命令原文 + 本机绝对路径）一律不下发。
TASK_VIEW = ("id", "title", "goal", "state", "round", "rework",
             "updated", "created", "artifacts", "acceptance",
             "acceptance_issues")

MAX_BODY = 64 * 1024            # 普通 JSON 请求（聊天、闸门回送）
MAX_ATTACH_BODY = 12 * 1024 * 1024   # 上传 body（base64 膨胀后放宽）
MAX_ATTACH = 8 * 1024 * 1024    # 单张原图上限
MAX_IMAGES = 6                  # 单条消息最多带图数
CHUNK = 256 * 1024              # 文件下发分块大小（一次读这么多，不整份进内存）

# 手机入场券 / 会话票的有效期（#58）
#
# 以前写死 12 小时：用户把链接存成书签、第二天再点就是「链接未授权或已失效」，
# 还得回电脑上重新扫码。时长该由人定，不该由代码替他挑。
COOKIE_HOURS_DEFAULT = 12       # 没配过就 12 小时（旧行为，不惊动任何人）

# 内置引擎「一进程一档」的换档表：线上模型 id → 官方 launch 的 --family/--model。
#
# 为什么需要这张表：Strata 这类引擎一个进程只加载一个档，请求里的 model 名它
# **直接忽略**（实测点名 qwen4-35b-a3b-balanced，回包仍写 compact）。所以手机上
# 「换模型」不能只改配置里的字符串——那会变成「界面写 Balanced、实际跑 Compact」。
# 真换档只有一条路：关掉引擎、按新档重起。表里每一条都用
# `strata launch --plan --family X --model Y` 验过、且四个档本机 model 全 present。
_ENGINE_TIERS: dict[str, dict[str, tuple[str, str]]] = {
    "strata": {
        "qwen4-35b-a3b-compact": ("qwen4-35b-a3b", "Compact"),
        "qwen4-35b-a3b-balanced": ("qwen4-35b-a3b", "Balanced"),
        "inkling-2-mini-sq-10": ("inkling-2-mini", "SQ-10"),
        "inkling-2-mini-sq-15": ("inkling-2-mini", "SQ-15"),
    },
}
COOKIE_SECONDS_NEVER = 315360000   # 「不过期」= 10 年，够长又不至于真成永久后门
_COOKIE_HOURS_MAX = 24 * 365 * 10  # 上界同样是 10 年，配大了按 10 年算


def _apply_engine_tier(root, family: str, tier: str) -> Path:
    """把档位写进引擎自己的 `params.json`（#78），返回那份文件的路径。

    以前写的是 `var\\strata\\tier.txt`，让启动器的 bat 去读——那是**第二份真相**：
    参数页里调 `--context/--mtp/--vision` 全改了，实际起的还是 bat 里写死的那套。
    现在启动器收成薄壳（`python -m core.infra.engine.run strata`），命令行只认
    「清单 + engines/strata/params.json」，换档就该改同一份。
    """
    from core.infra.engine.manager import EngineManager

    mgr = EngineManager(root=Path(root) / "engines")   # root 传的是引擎目录本身，不是壳根
    vals = mgr.load_params("strata")
    vals["family"] = str(family)
    vals["model"] = str(tier)
    mgr.save_params("strata", vals)
    return mgr.params_path("strata")


def cookie_hours(phone_cfg: dict) -> int:
    """手机链接有效期，单位小时。`0` = 不过期，坏值一律回 12。

    坏值回默认而不是报错：这一栏配坏了只会让手机进不来，人还以为壳坏了。
    """
    raw = (phone_cfg or {}).get("cookie_hours", COOKIE_HOURS_DEFAULT)
    try:
        n = int(raw)
    except (TypeError, ValueError):
        return COOKIE_HOURS_DEFAULT
    if n < 0:
        return COOKIE_HOURS_DEFAULT
    if n == 0:
        return 0
    return min(n, _COOKIE_HOURS_MAX)


def cookie_max_age(hours: int) -> int:
    """有效期（小时）→ Set-Cookie 的 Max-Age 秒数。`0` 给 10 年。"""
    return COOKIE_SECONDS_NEVER if int(hours) == 0 else int(hours) * 3600



class _PhoneHTTPServer(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):
        # 手机/浏览器断开长连接属正常，重置/管道破裂不往 stderr 刷 traceback。
        exc = sys.exc_info()[1]
        if isinstance(exc, (ConnectionResetError, BrokenPipeError)):
            return
        super().handle_error(request, client_address)


class PhoneServer:
    """持有一个远程会话 Agent，起后台 HTTP 线程。"""

    def __init__(self, cfg: dict):
        self.cfg = cfg
        phone_cfg = cfg.get("phone") or {}
        self.host = str(phone_cfg.get("host") or "0.0.0.0")
        self.port = int(phone_cfg.get("port") or 8765)
        self.token = str(phone_cfg.get("token") or secrets.token_hex(8))
        # 入场券只比哈希：明文 token 只在配置里那一份（二维码要用），
        # 内存里留一份摘要，比较走摘要，日志/内存转储都不带明文。
        self._token_hash = digest(self.token)
        self.remote = RemoteAgent(cfg)
        self._httpd: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        # 产物文件 token → 真实路径（LRU + 过期 + 同一文件复用 token，见 tokens.py）
        self._files = FileTokens()
        # 页面会话票（cookie）：落盘到 data/phone/tickets.json，服务重启后旧票仍然有效。
        # 开发期每改一次代码就要重启一次，票只在内存的话每次都得重扫一次码（待修 #23）；
        # 文件里同样只有 sha256，没有明文票。
        # 有效期跟着 `phone.cookie_hours` 走（#58）：票的 TTL 与 Set-Cookie 的 Max-Age
        # 必须是同一个数，只改一头就会出现「浏览器还留着票、服务端已经判它过期」。
        self.cookie_hours = cookie_hours(phone_cfg)
        self._sessions = SessionAuth(
            ttl=cookie_max_age(self.cookie_hours),
            store=Path(config.DATA_DIR) / "phone" / "tickets.json")
        # 内置引擎换档的闸门：一个进程一档，换档要关掉再起，40～90 秒起步。
        # 放在这儿而不是前端，是因为重启期间再来一次就会踩到半起半停的引擎。
        self._switching = False

    def set_cookie_hours(self, hours) -> int:
        """改手机链接有效期，返回实际生效的小时数（`0`=不过期，坏值回 12）。

        桌面弹窗改完立刻调这里：票的 TTL 与后面发出去的 Set-Cookie 必须同一个数，
        只改配置不改内存，得等下次起壳才生效——人刚改完以为生效了，第二天照样被拦。
        """
        self.cookie_hours = cookie_hours({"cookie_hours": hours})
        self._sessions.ttl = float(cookie_max_age(self.cookie_hours))
        return self.cookie_hours

    # ── 产物文件安全 ──────────────────────────────────────────

    def _file_allowed(self, p: Path) -> bool:
        """二次闸门：必须在工具放行根内，或就在附件库里。"""
        try:
            rp = p.resolve()
            if tools.is_inside(str(rp)):
                return True
            att_root = attach.root().resolve()
            return rp == att_root or att_root in rp.parents
        except OSError:
            return False

    def _register_file(self, real) -> str | None:
        if not real:
            return None
        try:
            p = Path(str(real)).resolve()
        except OSError:
            return None
        if not p.is_file() or not self._file_allowed(p):
            return None
        return self._files.put(p)

    def _register_att(self, att_id) -> str | None:
        """附件库的图 id → 文件 token；id 不认或文件不在就返回 None。"""
        p = attach.path_of(str(att_id or ""))
        if p is None:
            return None
        return self._register_file(p)

    # 朗读语速档位 → 后端合成 speed（与前端 Web Speech 三档对齐）
    _TTS_SPEED = {"slow": 0.85, "normal": 1.0, "fast": 1.15}

    def tts_synthesize(self, text: str, rate: str = "normal",
                       voice: int = 0) -> dict:
        """离线合成普通话音频并注册成文件；返回 {file, seconds, size, ext}。

        缺引擎/模型/空文本抛 RuntimeError，原因是人话。压 mp3 失败回落 wav。
        `voice` 是说话人编号（sid）：本机模型只有一个音色时传几都夹回 0。
        """
        err = tts_engine.available()
        if err:
            raise RuntimeError(err)
        wav_dir = Path(config.DATA_DIR) / artifacts.ROOT_NAME / "tts"
        wav_dir.mkdir(parents=True, exist_ok=True)
        wav = wav_dir / f"read-{secrets.token_hex(4)}.wav"
        res = tts_engine.synthesize(text, wav, speed=self._TTS_SPEED.get(rate, 1.0),
                                    sid=int(voice or 0))
        final = wav
        try:
            mp3 = convert.convert(wav, ".mp3", quality="medium")
            final = mp3["dst"]
            wav.unlink(missing_ok=True)
        except Exception:          # noqa: BLE001  缺 ffmpeg / 转码失败回落 wav
            final = wav
        tok = self._register_file(final)
        if not tok:
            raise RuntimeError("合成音频落盘后未通过文件放行校验")
        return {"file": tok, "seconds": res["seconds"],
                "size": final.stat().st_size, "ext": final.suffix.lower()}

    def _rewrite(self, ev: dict) -> dict | None:
        """artifact / image / task_done 事件不下发绝对路径，换成文件 token；打不开的丢掉。"""
        if ev.get("type") == events.ARTIFACT:
            tok = self._register_file(ev.get("path"))
            if not tok:
                return None
            out = dict(ev)
            out["file"] = tok
            out.pop("path", None)
            return out
        if ev.get("type") == events.IMAGE:
            toks = [t for t in (self._register_att(i) for i in ev.get("images") or []) if t]
            if not toks:
                return None
            out = dict(ev)
            out["images"] = toks
            return out
        if ev.get("type") == events.TASK_DONE:
            # 自治任务终态带的产物是真实路径：换成 file token，绝对路径一律不出网关。
            arts = []
            for a in ev.get("artifacts") or []:
                if not isinstance(a, dict):
                    continue
                tok = self._register_file(a.get("path"))
                if not tok:
                    continue
                arts.append({"name": a.get("name") or Path(str(a.get("path"))).name,
                             "kind": a.get("kind") or "file",
                             "size": a.get("size"), "file": tok})
            out = dict(ev)
            out["artifacts"] = arts
            return out
        return ev

    def _wrap_history(self, msgs: list) -> list:
        """历史消息回传前，把附件图 id / 产物路径换成文件 token（同 _rewrite 口径），不下发绝对路径。"""
        out = []
        for m in msgs or []:
            if not isinstance(m, dict):
                out.append(m)
                continue
            m = dict(m)
            # 消息级附件图（用户上传 / 工具回传）：id 换成可访问的文件 token
            imgs = [t for t in (self._register_att(i) for i in m.get("images") or []) if t]
            if imgs:
                m["images"] = imgs
            else:
                m.pop("images", None)
            ui = m.get("ui")
            if isinstance(ui, dict) and ui.get("arts"):
                arts = []
                for a in ui["arts"]:
                    if not isinstance(a, dict):
                        continue
                    tok = self._register_file(a.get("path"))
                    if not tok:
                        continue
                    arts.append({"name": a.get("name"), "kind": a.get("kind"),
                                 "size": a.get("size"), "file": tok})
                m["ui"] = {**ui, "arts": arts}
            out.append(m)
        return out

    def _wrap_auto(self, task):
        """自治任务视图里的产物路径换成文件 token（与 task_done 事件同口径）。"""
        if not isinstance(task, dict):
            return task
        out = dict(task)
        arts = []
        for a in task.get("artifacts") or []:
            if not isinstance(a, dict):
                continue
            tok = self._register_file(a.get("path"))
            if not tok:
                continue
            arts.append({"name": a.get("name") or Path(str(a.get("path"))).name,
                         "kind": a.get("kind") or "file",
                         "size": a.get("size"), "file": tok})
        out["artifacts"] = arts
        return out

    # ── 生命周期 ──────────────────────────────────────────────

    def start(self) -> None:
        from core.tools import configure, load_all
        configure(self.cfg)
        load_all()
        self._httpd = _PhoneHTTPServer((self.host, self.port), _Handler)
        self._httpd.phone = self  # type: ignore[attr-defined]
        self._thread = threading.Thread(
            target=self._httpd.serve_forever, daemon=True, name="phone-http")
        self._thread.start()
        # 手机端一进来就要能搜正文：先摸一遍索引（首次是全量灌，之后只补变过的），
        # 放后台线程——起手机服务的动作不许卡在灌索引上（待修 #60）。
        threading.Thread(target=self._warm_index, daemon=True,
                         name="msg-index-warm").start()

    @staticmethod
    def _warm_index() -> None:
        try:
            from core.index import msg as msgidx
            st = msgidx.sync()
            if not st.get("ok"):
                log(f"正文索引预灌没成功（{st.get('why')}），搜索时再说")
        except Exception as e:        # noqa: BLE001 旁挂件，不许把起服务带崩
            log(f"正文索引预灌出错（当没开）：{type(e).__name__} {e}")

    def stop(self) -> None:
        """停服务，并把引用清干净（S8-5 / 待修 #20）。

        以前只 `shutdown()` + `server_close()`：对象上还挂着 `_httpd` / `_thread`，
        看着像「还开着」；重复调 stop 还会对已关的 server 再来一次 `server_close`；
        以后想在界面上显示「手机服务：运行中 / 已停」，就只能靠猜。

        收口三句：**先摘引用再关**（关的同时有人来读也不会读到半个状态）、
        线程 join 一秒（daemon 线程本来不会挡退出，这里只是别让调用方看见
        「关完还在跑」），join 自己不 join 自己。
        """
        httpd, self._httpd = self._httpd, None
        thread, self._thread = self._thread, None
        if httpd is not None:
            httpd.shutdown()
            httpd.server_close()
        if (thread is not None and thread.is_alive()
                and thread is not threading.current_thread()):
            thread.join(timeout=1.0)

    def running(self) -> bool:
        """服务是不是真在跑（界面显示状态用，别再靠 `_httpd` 猜）。"""
        return bool(self._httpd is not None and self._thread and self._thread.is_alive())

    # ── 地址 ──────────────────────────────────────────────────

    def base_url(self) -> str:
        return f"http://{netutil.lan_ip()}:{self.port}"

    def page_url(self) -> str:
        # 这是**入场券**：手机扫一次就换成 cookie 并跳到干净的 `/`（见 _redirect_exchange）。
        return f"{self.base_url()}/?token={self.token}"

    # ── 本机启动器（手机上叫醒电脑那边的模型）──────────────────
    #
    # 探活必须在**电脑进程**里做：手机上访问 127.0.0.1 指的是手机自己，
    # 前端不能自己探，只能问这里。

    def launchers_view(self) -> list[dict]:
        """清单 + 各自端点活没活（没配 probe 的给空状态，前端画成没配）。

        `canClose` 表示「这条是我们从这儿起的、还记着进程」，前端据此决定
        「关闭」按钮亮不亮——从桌面手动开的那份，这儿关不了也不该假装能关。
        """
        out = []
        for it in launchers.entries(self.cfg):
            kind, text = launchers.probe(it["probe"], it.get("expect", ""))
            # 刚点过「启动」的那段窗口里，端口还空着不代表没起——别让人以为白点了
            kind, text = launchers.settle(it, kind, text)
            out.append({**it, "state": kind, "detail": text,
                        "cold": int(launchers.cold_seconds(it)),
                        # 「关闭」亮不亮，口径跟 core/launchers.close() 一致：
                        # 记账里有 pid 当然能关；账上没有、但端口确实有人听着，也能按
                        # 端口关（close() 的兜底就是这么写的）。llama-server 常常是
                        # 桌面上手动开的，账上没有它，可它明明就在跑——不认这一条，
                        # 手机上的「关闭」会永远是灰的。
                        "canClose": bool(launchers.recorded_pids(self.cfg, it["path"]))
                        or (kind == "ok" and bool(launchers.probe_port(it["probe"])))})
        return out

    def _launcher_hit(self, path: str) -> dict:
        """白名单：只认配置里登记过的那几条。

        `launchers.fire` 本质是「在这台电脑上执行一个程序」，而手机端 token 只防
        局域网随手连（见本模块开头）。所以路径必须是清单里的，**不接受前端传
        任意路径来执行**——否则拿到这个链接的人在手机上就能起任意 exe。
        """
        low = str(path or "").strip().strip('"').lower()
        if not low:
            raise ValueError("没给要动哪一条")
        hit = next((it for it in launchers.entries(self.cfg)
                    if it["path"].lower() == low), None)
        if not hit:
            raise ValueError("这条启动器不在电脑的清单里，先在电脑「设置·插件」里加")
        return hit

    def launcher_fire(self, path: str) -> dict:
        """点「启动」：交给系统起，并记住这次新冒出来的进程（给「关闭」用）。"""
        hit = self._launcher_hit(path)
        ok, msg, pids = launchers.fire_tracked(self.cfg, hit["path"])
        if not ok:
            raise RuntimeError(msg)
        if pids:
            config.save(self.cfg)          # 记下的 pid 落盘，重启壳也还知道
        kind, text = launchers.probe(hit["probe"], hit.get("expect", ""))
        kind, text = launchers.settle(hit, kind, text)
        return {"path": hit["path"], "label": hit["label"], "message": msg,
                "state": kind, "detail": text, "pids": pids,
                "cold": int(launchers.cold_seconds(hit)),
                "canClose": bool(pids) or bool(
                    launchers.recorded_pids(self.cfg, hit["path"]))}

    def launcher_close(self, path: str) -> dict:
        """点「关闭」：只关「从这儿起、且记着了进程」的那几个（含子进程）。"""
        hit = self._launcher_hit(path)
        ok, msg = launchers.close(self.cfg, hit["path"], probe=hit.get("probe", ""))
        config.save(self.cfg)              # 记录可能已清空，一并落盘
        kind, text = launchers.probe(hit["probe"], hit.get("expect", ""))
        kind, text = launchers.settle(hit, kind, text)
        if not ok:
            raise RuntimeError(msg)
        return {"path": hit["path"], "label": hit["label"], "message": msg,
                "state": kind, "detail": text, "pids": [],
                "cold": int(launchers.cold_seconds(hit)),
                "canClose": bool(launchers.recorded_pids(self.cfg, hit["path"]))}

    # ── 内置引擎换档（手机上真换模型）──────────────────────────
    #
    # 回来的 `switching` 表示「已经在换档的路上」，不是「换好了」：起引擎要
    # 40～90 秒，压在手机那次请求上必然超时。前端拿到 true 就隔几秒回读一次
    # `/api/engine`，看 `switching` 变回 false、`model` 变成新档才算成。

    def _engine_launcher(self, engine: str) -> dict | None:
        """找这条引擎的启动器：清单里 provider 对得上的那一条。"""
        for it in launchers.entries(self.cfg):
            if str(it.get("provider") or "") == engine:
                return it
        return None

    def engine_switch_tier(self, model: str, path: str = "") -> dict:
        """内置引擎换模型 = 换档重启。表里没登记的一律拒，不猜。"""
        act = config.active(self.cfg)
        engine = str(act.get("engine") or "")
        table = _ENGINE_TIERS.get(engine) or {}
        if not table:
            raise ValueError("这家不是内置引擎，换模型走普通切换")
        model = str(model or "").strip()
        if model not in table:
            raise ValueError("这个模型不在这台机器的换档表里")
        if model == str(act.get("model") or ""):
            return {"switching": False, "model": model, "message": "本来就用的这一档"}
        if self.remote.busy:
            raise RuntimeError("这一轮还没跑完，等它说完再换档")
        if self._switching:
            raise RuntimeError("正在换档，等它起来")
        hit = self._launcher_hit(path) if path else self._engine_launcher(engine)
        if not hit:
            raise ValueError("这台电脑上没登记这条引擎的启动器")
        fam, tier = table[model]
        self._switching = True
        threading.Thread(target=self._switch_tier_worker,
                         args=(hit, str(act.get("name") or ""), model, fam, tier),
                         daemon=True).start()
        return {"switching": True, "model": model,
                "message": f"换档中：{tier}，约 40 秒"}

    def _switch_tier_worker(self, hit: dict, prov: str, model: str,
                            fam: str, tier: str) -> None:
        """关 → 写档位 → 起 → 等它回话 → 再把配置里的模型名改成新档。

        顺序不能反：**先起成功、再改配置**。反过来的话引擎没起来，界面和顶栏
        却已经写着新档，等于撒谎——这正是以前「点了 Balanced 实际跑 Compact」
        的老毛病换了个方向。
        """
        try:
            root = Path(hit["path"]).resolve().parent.parent
            ok, msg = launchers.close(self.cfg, hit["path"], probe=hit.get("probe", ""))
            config.save(self.cfg)
            if not ok:
                log(f"[engine-tier] 关不掉旧档：{msg}")
                return
            try:
                _apply_engine_tier(root, fam, tier)
            except Exception as exc:     # silent-ok: 写不进档位就起不了新档，日志里得说清是哪一步
                log(f"[engine-tier] 写档位失败：{exc}")
                return
            ok, msg, pids = launchers.fire_tracked(self.cfg, hit["path"])
            if ok:
                config.save(self.cfg)
            else:
                log(f"[engine-tier] 起不来：{msg}")
                return
            # 冷启动：Compact 约 30 秒、Balanced/SQ 更长，给足 4 分钟
            for _ in range(80):
                kind, text = launchers.probe(hit.get("probe", ""), hit.get("expect", ""))
                if kind == "ok":
                    p = (self.cfg.setdefault("providers", {})
                         .setdefault(prov, {}))
                    p["model"] = model
                    models = [m for m in (p.get("models") or []) if m]
                    if model not in models:
                        models.insert(0, model)
                    p["models"] = models[:40]
                    config.apply_model_ctx(self.cfg, prov, model)
                    config.save(self.cfg)
                    log(f"[engine-tier] 已切到 {model}（{tier}）")
                    return
                threading.Event().wait(3.0)
            log(f"[engine-tier] 等不到 {tier} 回话，配置没改")
        finally:
            self._switching = False

    # ── 引擎与模型（#67）──────────────────────────────────────
    #
    # 手机端的「引擎」原来只有一张启动器清单：能起能关，但看不出显存还剩多少、
    # 现在到底在算哪个模型、这台机器上还有哪些能换成。这一页把三件事摊开，
    # 全部**现读**、不缓存、不编数：
    #   · 显卡：nvidia-smi 一行读数；没卡/没驱动就回 None，前端写「查不到」，
    #     不写 0 —— 0 和「问不到」在界面上必须分得开。
    #   · 引擎：仍是 launchers_view()，同一份口径，这里不另算一遍。
    #   · 模型：配置里这家服务商的清单 + 当前那个；切换走既有的
    #     POST /api/switch-model，不在手机端造第二条改配置的路。

    def gpu_view(self) -> dict | None:
        """显卡与显存。查不到就回 None。"""
        import os as _os
        import subprocess
        cmd = ["nvidia-smi",
               "--query-gpu=name,memory.used,memory.total,utilization.gpu,temperature.gpu",
               "--format=csv,noheader,nounits"]
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if _os.name == "nt" else 0
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=4,
                               creationflags=flags)
        except (OSError, subprocess.SubprocessError):  # silent-ok: 没装 nvidia-smi / 没驱动时按「问不到」回 null，界面照实写查不到
            return None
        lines = (r.stdout or "").strip().splitlines()
        if not lines:
            return None
        parts = [p.strip() for p in lines[0].split(",")]
        # 认不出这行（驱动换了字段顺序、输出被截断）就整块当「问不到」，
        # **不按 0 补齐**：0 MB 已用 和 「没读到」在界面上必须是两件事。
        try:
            used, total = int(float(parts[1])), int(float(parts[2]))
            load, temp = int(float(parts[3])), int(float(parts[4]))
        except (IndexError, ValueError):
            return None       # silent-ok: 解析不动就回 null，让界面写「问不到显存」，不编数
        if total <= 0:
            return None
        return {"name": parts[0] if parts else "",
                "used_mb": used, "total_mb": total,
                "free_mb": max(total - used, 0),
                "percent": int(round(used * 100 / total)) if total else 0,
                "load": load, "temp": temp}

    @staticmethod
    def _os_text() -> str:
        """报个能对上号的系统名。

        `platform.platform()` 在 Windows 11 上一律说 "Windows-10"（NT 主版本还是
        10），用户看到「Windows-10」会以为读错了机器——按内部版本号 ≥22000 判 11。
        """
        if os.name == "nt":
            v = sys.getwindowsversion()
            return f"Windows {11 if v.build >= 22000 else v.major} · 内部版本 {v.build}"
        import platform
        return platform.platform(terse=True)

    def host_view(self) -> dict:
        """这台电脑长什么样（#68）：手机「这台电脑」页以前只有一行 provider·model，
        点进去几乎空白，而一级页那行还写着「在线状态 · 内存 / 显卡 · 当前 provider」。

        全部现读，采不到的字段给 None（前端照实写「读不到」，不补 0）：
          name/os/cpu/mem/disk/uptime/version/work_dir/python。
        """
        import platform
        import socket
        import time
        out = {"name": "", "os": "", "cpu_model": "", "cpu_cores": 0,
               "mem_total": 0, "mem_used": 0, "mem_percent": 0,
               "disk_total": 0, "disk_free": 0, "uptime": 0, "boot_at": 0,
               "version": config.APP_VERSION if hasattr(config, "APP_VERSION") else "",
               "work_dir": str((self.cfg or {}).get("work_dir") or ""),
               "python": platform.python_version()}
        try:
            out["name"] = socket.gethostname()
        except OSError:                   # silent-ok: 主机名读不到就空着，界面写「这台电脑」
            pass
        try:
            out["os"] = self._os_text()
        except (OSError, ValueError):     # silent-ok: 系统串读不到不影响其余字段
            out["os"] = ""
        try:
            import psutil
            vm = psutil.virtual_memory()
            out["cpu_cores"] = psutil.cpu_count(logical=True) or 0
            out["cpu_model"] = platform.processor() or ""
            out["mem_total"] = int(vm.total)
            out["mem_used"] = int(vm.total - vm.available)
            out["mem_percent"] = int(vm.percent)
            out["boot_at"] = int(psutil.boot_time())
            out["uptime"] = max(int(time.time() - psutil.boot_time()), 0)
            # 磁盘只看工作目录所在那个盘：别把 C/D/E 全列出来，手机上一屏放不下
            root = str((self.cfg or {}).get("work_dir") or "D:\\")
            drive = root[:3] if len(root) >= 3 and root[1] == ":" else "D:\\"
            du = psutil.disk_usage(drive)
            out["disk_total"] = int(du.total)
            out["disk_free"] = int(du.free)
            out["disk_drive"] = drive
        except (ImportError, OSError, ValueError):  # silent-ok: 没有 psutil / 盘读不到就少几行，页面其余照常
            pass
        return out

    def engine_view(self) -> dict:
        """这一页要的全部：显卡 + 引擎 + 现在用的模型那一家。"""
        cur = self.remote.current()
        return {"gpu": self.gpu_view(),
                "host": self.host_view(),
                "engines": self.launchers_view(),
                "provider": cur.get("provider") or "",
                "label": cur.get("label") or cur.get("provider") or "",
                "model": cur.get("model") or "",
                # 这一家是不是内置引擎（一个进程一档）：前端据此决定「换模型」
                # 走普通切换，还是走「关→换档→起」。空串=云端或外部服务。
                "engine": str(config.active(self.cfg).get("engine") or ""),
                "switching": bool(self._switching),
                "base_url": cur.get("base_url") or "",
                "models": list(cur.get("models") or []),
                "providers": [{"name": p.get("name") or "",
                               "label": p.get("label") or p.get("name") or "",
                               "model": p.get("model") or "",
                               "active": bool(p.get("active"))}
                              for p in (cur.get("providers") or [])]}


class _Handler(BaseHTTPRequestHandler):
    server: ThreadingHTTPServer

    # ── 基础应答 ──────────────────────────────────────────────

    def _phone(self) -> PhoneServer:
        return self.server.phone  # type: ignore[attr-defined]

    def _query_token(self) -> str:
        q = urllib.parse.urlparse(self.path).query
        return urllib.parse.parse_qs(q).get("token", [""])[0]

    def _cookie_sid(self) -> str:
        """从 Cookie 头里挑出会话票。只认自家那一个名字，别的一概不看。"""
        raw = self.headers.get("Cookie", "") or ""
        for part in raw.split(";"):
            name, _, value = part.strip().partition("=")
            if name == COOKIE_NAME:
                return value.strip()
        return ""

    def _auth_via(self) -> str:
        """返回这次请求是哪种凭据进来的：token / cookie / header / 空。

        分开答的原因：只有「第一次拿着入场券进来」那一下才需要换票+跳转；
        后面所有请求走 cookie，绝不能再跳一次（否则每请求一跳，页面转圈）。
        """
        tok = self._query_token()
        if tok and secrets.compare_digest(digest(tok), self._phone()._token_hash):
            return "token"
        if self._sessions.check(self._cookie_sid()):
            return "cookie"
        head = self.headers.get("X-Token", "")
        if head and secrets.compare_digest(digest(head), self._phone()._token_hash):
            return "header"
        return ""

    def _authorized(self) -> bool:
        return bool(self._auth_via())

    @property
    def _sessions(self) -> SessionAuth:
        return self._phone()._sessions

    def _redirect_exchange(self, to: str = "/") -> None:
        """入场券换会话票：发 cookie，跳回不带参数的同一个页面。

        为什么要跳：`?token=` 留在地址栏就等于把钥匙留在浏览历史、分享链接、
        截屏里。跳一次之后地址栏是干净的 `/`（或 `/v2`），票在 HttpOnly cookie 里，
        页面脚本读不到（读到了也没用，它只是票不是密码）。
        """
        sid = self._sessions.issue()
        self.send_response(302)
        self.send_header("Location", to or "/")
        # HttpOnly：防 JS 取走；SameSite=Strict：外站链接跳进来不带票；
        # 不设 Secure：局域网是明文 HTTP，设了这条 cookie 直接不被接受。
        # 多久过期由 `phone.cookie_hours` 定（#58）：以前写死 12 小时，把链接存成
        # 书签的人第二天必撞「已失效」，还得回电脑重扫——时长该由人定。
        hours = int(getattr(self._phone(), "cookie_hours", COOKIE_HOURS_DEFAULT) or 0)
        self.send_header(
            "Set-Cookie",
            f"{COOKIE_NAME}={sid}; Path=/; HttpOnly; SameSite=Strict; "
            f"Max-Age={cookie_max_age(hours)}")
        self.send_header("Cache-Control", "no-store")
        self._safe_headers()
        self.end_headers()

    def _safe_headers(self) -> None:
        """任何应答都带的一条安全头：Referrer-Policy: no-referrer。

        换票之后地址栏是干净的 `/`（S7b-4），但**这条头不能撤**：二维码/旧链接
        仍会以 ``?token=`` 直接打开页面，换票前的那一次请求地址上就挂着钥匙；用户
        在手机对话里点开任意外链（正文链接渲染成 ``<a target=_blank rel="noopener">``，
        noopener 不拦 Referer），浏览器就会把带 token 的地址当 Referer 送出去。
        页面里的 meta referrer 是第二道闸，这一条管页面之外所有请求（图、产物、事件流）。
        """
        self.send_header("Referrer-Policy", "no-referrer")

    def _send(self, status: int, body: bytes, ctype: str) -> None:
        """回一段。**写不出去就闭嘴**（S8-5 / 待修 #21）。

        客户端先走（关页面、切网、锁屏、手机上滑掉）会让 `send_header` /
        `wfile.write` 抛 ConnectionAbortedError(10053) / ConnectionResetError /
        BrokenPipeError。这不是故障，是「对方已经不在那儿了」——可 socketserver
        会把整段栈打到控制台，真出事时反而淹掉有用的东西。所以整段兜住，
        只记一句（`push()` 那边早就这么做了，这里补上同一口径）。
        """
        try:
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self._safe_headers()
            self.end_headers()
            self.wfile.write(body)
        except (ConnectionAbortedError, ConnectionResetError, BrokenPipeError) as e:
            log(f"手机端响应没送出去（对方已经走了）：{type(e).__name__} {e}")

    def _html(self, body: str) -> None:
        self._send(200, body.encode("utf-8"), "text/html; charset=utf-8")

    def _json(self, obj: dict, status: int = 200) -> None:
        self._send(status, json.dumps(obj, ensure_ascii=False).encode("utf-8"),
                   "application/json; charset=utf-8")

    def _unauthorized(self) -> None:
        # 返回可读 HTML，别让手机浏览器把 JSON 错误体当成 document.json 下载。
        #
        # 除了「回去重扫」，这里还留一个**粘贴入场券**的口子（#58）：老链接到期时
        # 人手上往往还留着那条带 token 的地址（聊天记录、备忘录），让人当场粘进来
        # 比「先回电脑、再扫码」少一趟。填的东西只拼成 `/?token=` 再走一遍换票，
        # 不落任何地方；错了就还是这一页。
        body = (
            "<!DOCTYPE html><html lang=\"zh-CN\"><head><meta charset=\"utf-8\">"
            "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
            "<meta name=\"referrer\" content=\"no-referrer\">"
            "<title>未连接</title><style>"
            "body{margin:0;background:#f5f6f8;color:#1c2330;font-family:-apple-system,"
            "\"Microsoft YaHei\",\"PingFang SC\",sans-serif;display:flex;min-height:100vh;"
            "align-items:center;justify-content:center;padding:24px;}"
            ".box{max-width:340px;background:#fff;border:1px solid #e6e9ef;border-radius:16px;"
            "padding:24px;text-align:center;}"
            "h2{font-size:17px;margin:0 0 10px;}p{font-size:14px;color:#6b7484;line-height:1.6;"
            "margin:0;}"
            ".paste{margin-top:16px;padding-top:14px;border-top:1px solid #e6e9ef;text-align:left;}"
            ".paste div{font-size:13px;color:#6b7484;margin-bottom:8px;}"
            "input{width:100%;box-sizing:border-box;padding:10px;font-size:15px;"
            "border:1px solid #d8dde6;border-radius:10px;}"
            "button{margin-top:10px;width:100%;padding:11px;font-size:15px;border:0;"
            "border-radius:10px;background:#1c2330;color:#fff;}"
            "</style></head><body><div class=\"box\"><h2>链接未授权或已失效</h2>"
            "<p>请回到电脑上点「手机」按钮，用弹窗里的最新二维码重新扫码；"
            "不要用旧书签或历史地址打开。</p>"
            "<form class=\"paste\" onsubmit=\"var v=this.t.value.trim();"
            "var m=v.match(/[?&]token=([^&amp;]+)/);"
            "if(m){try{v=decodeURIComponent(m[1]);}catch(e){v=m[1];}}"
            "if(!v){return false;}location.replace('/?token='+encodeURIComponent(v));"
            "return false;\">"
            "<div>手上还有入场券？粘进来直接进</div>"
            "<input name=\"t\" inputmode=\"text\" autocomplete=\"off\" "
            "autocapitalize=\"off\" spellcheck=\"false\" placeholder=\"粘贴整条链接或那串令牌\">"
            "<button type=\"submit\">用这张券进</button>"
            "</form></div></body></html>"
        )
        self._send(401, body.encode("utf-8"), "text/html; charset=utf-8")

    def _read_json(self, max_body: int = MAX_BODY) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0 or length > max_body:
            return {}
        raw = self.rfile.read(length)
        try:
            return json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return {}

    def log_message(self, fmt, *args):  # 压掉默认控制台噪音
        pass

    # ── GET ─────────────────────────────────────────────────

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        if not self._authorized():
            self._unauthorized()
            return
        path = parsed.path
        if path in ("/", "/index.html"):
            # 老内联页（page.py）已下线：`/` 直接落到 v2。老书签照样能用。
            # 拿入场券进来的第一下：换成 cookie 再跳，地址栏从此干净。
            if self._auth_via() == "token":
                self._redirect_exchange("/v2")
                return
            self._html(v2_page())
        elif path in ("/v2", "/v2/"):
            # 新页走同一套换票：跳回干净的 /v2，票照样进 cookie。
            if self._auth_via() == "token":
                self._redirect_exchange("/v2")
                return
            self._html(v2_page())
        elif path.startswith("/v2/"):
            self._v2_file(path[len("/v2/"):])
        elif path == "/events":
            self._sse()
        elif path == "/api/state":
            r = self._phone().remote
            self._json({
                "busy": r.busy,
                "history": self._phone()._wrap_history(r.history()),
                "settings": r.current(),
                # 只给手机要的那三样（key / 名字 / 一句话）。rules 是给内核拼 prompt 用的
                # 长文本，手机每次刷新都跟着下发纯属白花流量与解析时间。
                "personas": [{"key": p["key"], "name": p["name"], "hint": p["hint"]}
                             for p in personas.items()],
                "session": r.current_session(),
                "sessions": r.list_sessions(),
                # 能力（工具组）：这一场开着哪几套 + 九条清单（含还没接的预留位）。
                # 跟桌面共用 core/abilities.py 那一份定义，手机不另抄一张表。
                "abilities": r.abilities_view(),
                # 态势带要的三个数：几件等着人点、几条任务等你确认判据、几件正在干
                # （口径见 RemoteAgent）。「等」与「等你确认」分开给，不并成一个数（#63）。
                "pending_count": r.pending_count,
                "awaiting_count": r.awaiting_count,
                "running_count": r.running_count,
                # 「在跑」那一栏的明细（#64）：几件在跑、各叫什么、此刻在干什么。
                # 顶栏的数字就是从这份列表数出来的长度，两边不会再打架。
                "running": r.running_view(),
                # 事件流的「从这儿往后」游标：手机页首次连 /events 时带上它，
                # 免得把过去几轮的回填事件再画一遍（与 /api/state.history 重复）。
                "seq": r.last_seq,
                # 朗读能力（#26）：「我的」页那张卡要显示本机能不能合成、几个音色。
                # 只是查一次模型属性，不合成；缺模型时这里也照实说不能念。
                "tts": tts_engine.voices(),
            })
        elif path == "/api/sessions":
            self._json({"sessions": self._phone().remote.list_sessions()})
        elif path == "/api/sessions/search":
            # 正文检索（#60）：以前手机上只搜标题，翻正文得一个个点进去看。
            # 索引是旁挂的（data/index/msg.db，可抛可重建）；它不可用时照实回
            # index=false，前端就说「只能搜标题」，不拿相近标题凑数。
            q = (urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                 .get("q") or [""])[0].strip()
            from core.index import msg as msgidx
            hits, on = [], False
            if q:
                try:
                    hits = store.search_body(q, limit=12)
                    on = msgidx.available()
                except Exception as e:      # noqa: BLE001 旁挂件不许把搜索框打挂
                    log(f"正文检索失败（回空）：{type(e).__name__} {e}")
            self._json({"q": q, "hits": hits, "index": on})
        elif path == "/api/launchers":
            self._json({"launchers": self._phone().launchers_view()})
        elif path == "/api/engine":
            # 引擎与模型整页（#67）：显卡读数 + 引擎清单 + 现在这家服务商的模型表。
            # 清单仍与 /api/launchers 同源，只是这一趟一次给全，省一次往返。
            self._json(self._phone().engine_view())
        elif path == "/api/auto":
            snap = self._phone().remote.auto_snapshot()
            snap["current"] = self._phone()._wrap_auto(snap.get("current"))
            self._json(snap)
        elif path == "/api/auto/task":
            # 任务详情：列表只给 meta（标题/状态/轮次），要点进去才看得到落下的产物与
            # 验收判据。字段走白名单——evidence 里可能是命令原文和本机路径。
            tid = (urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                   .get("id") or [""])[0]
            from core.autonomous import task as auto_task
            t = None
            if tid and auto_task.valid(tid):
                try:
                    t = auto_task.load(tid)
                except (OSError, ValueError, json.JSONDecodeError):  # silent-ok: 账没了/读坏了都按“查不到”回 404，不用惊动诊断
                    t = None
            if not t:
                self._json({"error": "no such task"}, 404)
            else:
                view = {k: t.get(k) for k in TASK_VIEW if k in t}
                # 判据同时给一份「手填格式的行」：手机编辑框要预填，转换规则只放在
                # core（draft.to_lines），前端不再写一套还原逻辑（#61）。
                from core.autonomous import draft as auto_draft
                view["acceptance_lines"] = auto_draft.to_lines(
                    view.get("acceptance") or [])
                self._json(self._phone()._wrap_auto(view))
        elif path == "/qr":
            self._qr()
        elif path.startswith("/file/"):
            self._serve_file(urllib.parse.unquote(path[len("/file/"):]))
        else:
            self._json({"error": "not found"}, 404)

    def _sse(self) -> None:
        remote = self._phone().remote
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "keep-alive")
        self._safe_headers()
        self.end_headers()

        gone = threading.Event()

        def push(ev: dict) -> None:
            try:
                self.wfile.write(
                    f"data: {json.dumps(ev, ensure_ascii=False)}\n\n".encode("utf-8"))
                self.wfile.flush()
            except OSError:
                gone.set()

        def watched(ev: dict) -> None:
            w = self._phone()._rewrite(ev)
            if w:
                push(w)

        # `?since=N`：只补发 seq > N 的事件。
        # 手机页刷一次页面时会先拿 /api/state 里的 seq 再连，这样历史不会被画两遍。
        try:
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            since = int((q.get("since") or ["0"])[0] or 0)
        except (ValueError, TypeError):
            since = 0

        # 先回填历史，再订阅后续事件。
        # since 只对**带 seq 的事件**生效：没 seq 的事件（测试桩、旧总线、第三方推送）
        # 一律照推。否则 since=0 会把整段历史吞掉，等于把回填功能关死。
        for ev in remote.events_history():
            seq = ev.get("seq")
            if since > 0 and isinstance(seq, int) and seq <= since:
                continue
            watched(ev)
        remote.subscribe(watched)
        try:
            # 15s 一次心跳探活：空闲断连最迟一个周期内被感知，线程不长期泄漏。
            while not gone.is_set():
                if gone.wait(15):
                    break
                try:
                    self.wfile.write(b": ping\n\n")
                    self.wfile.flush()
                except OSError:
                    gone.set()
        finally:
            remote.unsubscribe(watched)

    def _qr(self) -> None:
        png = netutil.qr_png_bytes(self._phone().page_url())
        if png is None:
            self._json({"error": "qrcode 库未安装"}, 404)
            return
        self._send(200, png, "image/png")

    # ── v2 静态资源：带 ETag，改一行只重下那一块 ──────────────

    # 这里原来是 no-cache（「可缓存、每次回源校验」），设计上没错，但**手机上不靠谱**：
    # 2026-12-31 真机踩过一次——app.js 明明已经换了（服务端 200 下发的是新版，
    # 直接请求能对上新代码），手机那侧还是跑旧的，于是「上传中」那三态一个都没显出来，
    # 人还以为改了没生效。自家内网页面，重下 77 KB 是毫秒级的事，不差这一次校验，
    # 换了以后要求一次都不许猜。**no-store 是「存都不许存」，别退回 no-cache。**
    V2_CACHE = "no-store"

    def _v2_file(self, rel: str) -> None:
        got = v2_asset(urllib.parse.unquote(rel))
        if not got:
            self._json({"error": "not found"}, 404)
            return
        body, ctype = got
        etag = '"' + hashlib.sha256(body).hexdigest()[:16] + '"'
        if self.headers.get("If-None-Match", "") == etag:
            self.send_response(304)
            self.send_header("ETag", etag)
            self.send_header("Cache-Control", self.V2_CACHE)
            self._safe_headers()
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("ETag", etag)
        self.send_header("Cache-Control", self.V2_CACHE)
        self._safe_headers()
        self.end_headers()
        self.wfile.write(body)

    _AUDIO_MIME = {
        ".wav": "audio/wav", ".mp3": "audio/mpeg", ".m4a": "audio/mp4",
        ".flac": "audio/flac", ".ogg": "audio/ogg", ".aac": "audio/aac",
    }

    # ── 产物文件下发：分块 + Range ────────────────────────

    def _mime_of(self, p: Path) -> str:
        ext = p.suffix.lower()
        if ext in attach.MIME:
            return attach.MIME[ext]
        if ext in self._AUDIO_MIME:
            return self._AUDIO_MIME[ext]
        if ext in artifacts.VIDEO:
            return "video/mp4"
        return "application/octet-stream"

    @staticmethod
    def _parse_range(header: str, size: int) -> tuple | None:
        """解析 `Range: bytes=a-b`，返回 (start, end) 或 None(不可满足)。

        只支持单段（手机浏览器播视频只发单段）。三种形态都要认：
        `a-b` / `a-`（到结尾）/ `-n`（最后 n 字节）。
        """
        text = (header or "").strip()
        if not text.lower().startswith("bytes=") or "," in text:
            return None
        spec = text[6:].strip()
        head, _, tail = spec.partition("-")
        try:
            if head == "":                     # 最后 n 字节
                n = int(tail)
                if n <= 0:
                    return None
                return (max(0, size - n), size - 1)
            start = int(head)
            end = int(tail) if tail != "" else size - 1
        except ValueError:
            return None
        if start < 0 or start >= size or end < start:
            return None
        return (start, min(end, size - 1))

    def _serve_file(self, tok: str) -> None:
        p = self._phone()._files.get(tok)     # 取用即刷新 LRU 排名
        if not p or not p.is_file():
            self._json({"error": "not found"}, 404)
            return
        if not self._phone()._file_allowed(p):
            self._json({"error": "forbidden"}, 403)
            return
        try:
            size = p.stat().st_size
        except OSError:
            self._json({"error": "not found"}, 404)
            return

        mime = self._mime_of(p)
        inline = p.suffix.lower() in attach.MIME or p.suffix.lower() in artifacts.AUDIO \
            or p.suffix.lower() in artifacts.VIDEO
        disp = "inline" if inline else (
            "attachment; filename*=UTF-8''" + urllib.parse.quote(p.name))

        start, end, status = 0, size - 1, 200
        rng = self.headers.get("Range", "")
        if rng:
            span = self._parse_range(rng, size)
            if span is None:
                # 不可满足要按规范回 416 并带 Content-Range，客户端才知道真长度，
                # 否则播放器会一直重试（真机上表现为「视频一直转圈」）。
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.send_header("Content-Length", "0")
                self.send_header("Cache-Control", "no-store")
                self._safe_headers()
                self.end_headers()
                return
            start, end = span
            status = 206

        length = end - start + 1
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(length))
        self.send_header("Content-Disposition", disp)
        self.send_header("Accept-Ranges", "bytes")
        if status == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.send_header("Cache-Control", "no-store")
        self._safe_headers()
        self.end_headers()

        # 分块往出写：整份 read_bytes 在几百兆的视频上会把内存打穿，
        # 而且是「一个人点开就卡全机」——SSE 线程、对话线程都跟着抖。
        try:
            with p.open("rb") as fh:
                fh.seek(start)
                left = length
                while left > 0:
                    buf = fh.read(min(CHUNK, left))
                    if not buf:
                        break
                    self.wfile.write(buf)
                    left -= len(buf)
        except (OSError, ValueError):     # silent-ok: 手机断开/划走属正常，写不动就停
            return

    # ── POST ─────────────────────────────────────────────────

    def do_POST(self) -> None:
        if not self._authorized():
            self._unauthorized()
            return
        path = urllib.parse.urlparse(self.path).path
        remote = self._phone().remote
        body = self._read_json(MAX_ATTACH_BODY if path == "/api/attach" else MAX_BODY)

        if path == "/api/attach":
            ids: list[str] = []
            failed: list[dict] = []
            files = list(body.get("files") or [])
            # 三处都不许再静默 continue（2026-12-31 真机就是这么丢的：一个字节都没到，
            # 手机端只显「没传上去」，日志里一个字都没有，只能靠翻 attachments 目录猜）。
            # 现在逐张给出原因：手机端照原话显示，日志里留一笔。
            for f in files[:MAX_IMAGES]:
                name = str(f.get("name") or "")
                ext = Path(name).suffix.lower()
                if ext not in attach.MIME:
                    failed.append({"name": name, "reason": "不支持这种格式"})
                    continue
                try:
                    raw = base64.b64decode(str(f.get("data") or ""), validate=False)
                except ValueError:
                    failed.append({"name": name, "reason": "图片数据坏了"})
                    continue
                if not raw:
                    failed.append({"name": name, "reason": "图片是空的"})
                    continue
                if len(raw) > MAX_ATTACH:
                    mb = len(raw) / 1048576.0
                    failed.append({"name": name,
                                   "reason": "%.1f MB 超过 %d MB 上限"
                                             % (mb, MAX_ATTACH // 1048576)})
                    continue
                ids.append(attach.save_bytes(raw, ext))
            for extra in files[MAX_IMAGES:]:
                failed.append({"name": str(extra.get("name") or ""),
                               "reason": "一条消息最多 %d 张" % MAX_IMAGES})
            if failed:
                log("手机上传 %d 张没落盘：%s" % (
                    len(failed), "；".join("%s（%s）" % (x["name"], x["reason"]) for x in failed)))
            self._json({"ok": True, "images": ids, "failed": failed})
            return

        if path == "/api/chat":
            images = [str(i) for i in (body.get("images") or [])
                      if attach.path_of(str(i))]
            try:
                remote.send(str(body.get("text", "")), images)
                self._json({"ok": True})
            except ValueError as e:
                self._json({"ok": False, "error": str(e)}, 400)
            except RuntimeError as e:
                self._json({"ok": False, "error": str(e)}, 409)
            return

        if path == "/api/approval":
            remote.resolve_approval(str(body.get("call_id", "")), bool(body.get("allow")))
            self._json({"ok": True})
            return
        if path == "/api/answer":
            remote.resolve_answer(str(body.get("call_id", "")), body.get("picks") or [])
            self._json({"ok": True})
            return
        if path == "/api/grant":
            remote.resolve_grant(str(body.get("call_id", "")), bool(body.get("allow")))
            self._json({"ok": True})
            return

        if path == "/api/stop":
            remote.stop()
            self._json({"ok": True})
            return

        if path == "/api/tts":
            try:
                res = self._phone().tts_synthesize(str(body.get("text", "")),
                                                   str(body.get("rate", "normal")),
                                                   body.get("voice", 0) or 0)
                self._json({"ok": True, **res})
            except RuntimeError as e:
                self._json({"ok": False, "error": str(e)}, 409)
            return

        if path == "/api/switch-provider":
            try:
                remote.switch_provider(str(body.get("name", "")))
                self._json({"ok": True, "settings": remote.current()})
            except ValueError as e:
                self._json({"ok": False, "error": str(e)}, 400)
            except RuntimeError as e:
                self._json({"ok": False, "error": str(e)}, 409)
            return

        if path == "/api/switch-model":
            try:
                remote.switch_model(str(body.get("model", "")))
                self._json({"ok": True, "settings": remote.current()})
            except ValueError as e:
                self._json({"ok": False, "error": str(e)}, 400)
            except RuntimeError as e:
                self._json({"ok": False, "error": str(e)}, 409)
            return

        if path == "/api/engine/tier":
            # 内置引擎换模型：关 → 换档 → 起（后台跑，立刻回话）。真正的
            # 「换好了」由前端回读 /api/engine 里 switching=false + model 新档确认。
            try:
                self._json({"ok": True, **self._phone().engine_switch_tier(
                    str(body.get("model", "")), str(body.get("path", "")))})
            except ValueError as e:
                self._json({"ok": False, "error": str(e)}, 400)
            except RuntimeError as e:
                self._json({"ok": False, "error": str(e)}, 409)
            return

        if path == "/api/models/probe":
            try:
                self._json({"ok": True, **remote.probe_models(
                    str(body.get("provider", "")),
                    str(body.get("base_url", "")),
                    str(body.get("api_key", "")))})
            except ValueError as e:
                self._json({"ok": False, "error": str(e)}, 400)
            except RuntimeError as e:
                self._json({"ok": False, "error": str(e)}, 409)
            return
        if path == "/api/thinking":
            # 一颗胶囊传一档：off / auto / on / low / medium / high（见 core/think.py）。
            # 认不出来的值一律落「自动」——不猜用户想要哪档。
            remote.set_thinking(think.norm(body.get("value"), "auto"))
            self._json({"ok": True, "settings": remote.current()})
            return

        if path == "/api/persona":
            try:
                self._json({"ok": True, **remote.set_persona(str(body.get("key", "")))})
            except ValueError as e:
                self._json({"ok": False, "error": str(e)}, 400)
            except RuntimeError as e:
                self._json({"ok": False, "error": str(e)}, 409)
            return

        if path == "/api/abilities":
            # 一次按一套：{key, on}。手机抽屉是多选，但每一下都独立落盘，
            # 半截退出也不会留下「界面上开着、实际没开」的假象。
            try:
                self._json({"ok": True, **remote.set_ability(
                    str(body.get("key", "")), bool(body.get("on")))})
            except ValueError as e:
                self._json({"ok": False, "error": str(e)}, 400)
            return

        if path == "/api/launcher/fire":
            try:
                self._json({"ok": True, **self._phone().launcher_fire(
                    str(body.get("path", "")))})
            except ValueError as e:
                self._json({"ok": False, "error": str(e)}, 400)
            except RuntimeError as e:
                self._json({"ok": False, "error": str(e)}, 409)
            return

        if path == "/api/launcher/close":
            try:
                self._json({"ok": True, **self._phone().launcher_close(
                    str(body.get("path", "")))})
            except ValueError as e:
                self._json({"ok": False, "error": str(e)}, 400)
            except RuntimeError as e:
                self._json({"ok": False, "error": str(e)}, 409)
            return

        if path == "/api/new-session":
            try:
                remote.new_session()
                self._json({"ok": True, "session": remote.current_session(),
                            "history": self._phone()._wrap_history(remote.history()),
                            "sessions": remote.list_sessions(),
                            "persona": remote.persona()})
            except RuntimeError as e:
                self._json({"ok": False, "error": str(e)}, 409)
            return

        if path == "/api/session/load":
            try:
                remote.load_session(str(body.get("sid", "")))
                self._json({"ok": True, "session": remote.current_session(),
                            "history": self._phone()._wrap_history(remote.history()),
                            "sessions": remote.list_sessions(),
                            "persona": remote.persona()})
            except ValueError as e:
                self._json({"ok": False, "error": str(e)}, 400)
            except RuntimeError as e:
                self._json({"ok": False, "error": str(e)}, 409)
            return

        if path == "/api/session/delete":
            try:
                remote.delete_session(str(body.get("sid", "")))
                self._json({"ok": True, "session": remote.current_session(),
                            "sessions": remote.list_sessions(),
                            "persona": remote.persona()})
            except ValueError as e:
                self._json({"ok": False, "error": str(e)}, 400)
            return

        if path == "/api/settings/save":
            try:
                remote.save_settings(body)
                self._json({"ok": True, "settings": remote.current()})
            except ValueError as e:
                self._json({"ok": False, "error": str(e)}, 400)
            except RuntimeError as e:
                self._json({"ok": False, "error": str(e)}, 409)
            return

        # ── 自治长程任务 ──────────────────────────────────────
        if path == "/api/auto/start":
            try:
                task = remote.auto_start(str(body.get("goal", "")))
                self._json({"ok": True, "task": self._phone()._wrap_auto(task)})
            except ValueError as e:
                self._json({"ok": False, "error": str(e)}, 400)
            except RuntimeError as e:
                self._json({"ok": False, "error": str(e)}, 409)
            return

        if path == "/api/auto/resume":
            try:
                task = remote.auto_resume(str(body.get("tid", "")))
                self._json({"ok": True, "task": self._phone()._wrap_auto(task)})
            except ValueError as e:
                self._json({"ok": False, "error": str(e)}, 400)
            except RuntimeError as e:
                self._json({"ok": False, "error": str(e)}, 409)
            return

        if path == "/api/auto/parse":
            # 手填判据的预览：手机把编辑框原文送来，这边用 core 的同一套规则解析，
            # 回「解析成几条 + 哪几行有问题」，用户看得到自己写的变成了什么（#61）。
            from core.autonomous import draft as auto_draft
            got = auto_draft.parse_lines(str(body.get("text") or ""))
            self._json({"ok": True, "count": len(got["acceptance"]),
                        "acceptance": got["acceptance"],
                        "issues": got["issues"]})
            return

        if path == "/api/auto/confirm":
            try:
                acc = body.get("acceptance")
                task = remote.auto_confirm(acc if isinstance(acc, list) else None)
                self._json({"ok": True, "task": self._phone()._wrap_auto(task)})
            except ValueError as e:
                self._json({"ok": False, "error": str(e)}, 400)
            except RuntimeError as e:
                self._json({"ok": False, "error": str(e)}, 409)
            return

        if path == "/api/auto/stop":
            remote.auto_stop()
            self._json({"ok": True})
            return

        self._json({"error": "not found"}, 404)
