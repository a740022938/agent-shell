"""手机端单页：HTML / CSS / JS 全内联，服务层直接吐出。

只依赖浏览器原生能力：EventSource 收流式事件，fetch 发消息与闸门回送。
第一版做文字对话；图片附件暂不在手机端开放。
"""
from __future__ import annotations

PAGE = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<title>Agent 手机端</title>
<style>
  :root {
    --bg: #f5f6f8; --card: #fff; --ink: #1c2330; --sub: #6b7484;
    --line: #e6e9ef; --me: #2f6fed; --me-ink: #fff; --bot: #fff;
    --ok: #1e9e6a; --warn: #d9534f; --chip: #eef2f8;
  }
  * { box-sizing: border-box; }
  body { margin: 0; background: var(--bg); color: var(--ink);
    font-family: -apple-system, "Microsoft YaHei", "PingFang SC", sans-serif; }
  .wrap { max-width: 680px; margin: 0 auto; min-height: 100vh; display: flex; flex-direction: column; }
  header { padding: 12px 16px; background: var(--card); border-bottom: 1px solid var(--line);
    display: flex; align-items: center; justify-content: space-between; position: sticky; top: 0; z-index: 5; }
  header h1 { font-size: 16px; margin: 0; }
  .status { font-size: 12px; color: var(--sub); display: flex; align-items: center; gap: 6px; }
  .dot { width: 8px; height: 8px; border-radius: 50%; background: var(--sub); }
  .dot.busy { background: var(--me); }
  #feed { flex: 1; padding: 14px 14px 90px; display: flex; flex-direction: column; gap: 12px; }
  .msg { display: flex; }
  .msg.me { justify-content: flex-end; }
  .bubble { max-width: 78%; padding: 10px 12px; border-radius: 14px; line-height: 1.5; white-space: pre-wrap; word-break: break-word; }
  .me .bubble { background: var(--me); color: var(--me-ink); border-bottom-right-radius: 4px; }
  .bot .bubble { background: var(--bot); border: 1px solid var(--line); border-bottom-left-radius: 4px; }
  .note { align-self: center; font-size: 12px; color: var(--sub); background: var(--chip); padding: 6px 12px; border-radius: 12px; }
  .err { color: var(--warn); font-size: 13px; }
  .tool { font-size: 12px; color: var(--sub); background: var(--chip); border-radius: 10px; padding: 6px 10px; }
  .tool b { color: var(--ink); }
  .card { background: var(--card); border: 1px solid var(--line); border-radius: 14px; padding: 12px; }
  .card .q { font-size: 14px; margin-bottom: 10px; line-height: 1.5; }
  .card .hint { font-size: 12px; color: var(--sub); margin-top: 6px; }
  .opts { display: flex; flex-wrap: wrap; gap: 8px; }
  button.opt, button.act { border: 1px solid var(--line); background: var(--chip); color: var(--ink);
    border-radius: 10px; padding: 8px 12px; font-size: 13px; }
  button.opt.on { background: var(--me); color: #fff; border-color: var(--me); }
  button.opt small { display: block; color: var(--sub); font-size: 11px; margin-top: 2px; }
  button.opt.on small { color: rgba(255,255,255,.85); }
  .acts { display: flex; gap: 8px; margin-top: 10px; }
  button.act.primary { background: var(--me); color: #fff; border-color: var(--me); }
  button.act.danger { background: #fff; color: var(--warn); border-color: var(--warn); }
  .artifact { font-size: 13px; }
  .artifact a { color: var(--me); }
  footer { position: fixed; left: 0; right: 0; bottom: 0; background: var(--card); border-top: 1px solid var(--line); padding: 10px 14px; }
  .foot-in { max-width: 680px; margin: 0 auto; display: flex; gap: 10px; align-items: flex-end; }
  textarea { flex: 1; resize: none; border: 1px solid var(--line); border-radius: 12px; padding: 10px; font-size: 15px; max-height: 120px; font-family: inherit; }
  #send { background: var(--me); color: #fff; border: none; border-radius: 12px; padding: 10px 16px; font-size: 15px; }
  #send:disabled { opacity: .5; }
  .reason { font-size: 12px; color: var(--sub); border-left: 2px solid var(--line); padding-left: 8px; margin: 4px 0; }
  .reason-head { background: none; border: none; padding: 0; font-size: 12px; color: var(--me); opacity: .75; cursor: pointer; display: flex; gap: 6px; align-items: center; font-family: inherit; }
  .reason-caret { transition: transform .15s; }
  .reason.open .reason-caret { transform: rotate(90deg); }
  .reason-body { font-size: 12px; color: var(--sub); white-space: pre-wrap; word-break: break-word; margin-top: 4px; display: none; }
  .reason.open .reason-body { display: block; }
  .artifact img.art-img { max-width: 100%; border-radius: 10px; margin-top: 6px; display: block; }
  .artifact audio, .artifact video { width: 100%; margin-top: 6px; border-radius: 10px; }
  .artifact .art-meta { font-size: 12px; color: var(--sub); }
  .artifact a.art-dl { display: inline-block; margin-top: 6px; color: var(--me); font-size: 13px; }
  .images { display: flex; flex-wrap: wrap; gap: 8px; }
  .images .img-cell img { width: 96px; height: 96px; object-fit: cover; border-radius: 10px; display: block; }
  .bot-actions { display: flex; gap: 6px; margin-top: 4px; }
  .speak-btn { background: var(--chip); border: 1px solid var(--line); color: var(--sub);
    border-radius: 8px; width: 30px; height: 26px; font-size: 13px; cursor: pointer; line-height: 1; }
  .speak-btn.on { background: var(--me); color: #fff; border-color: var(--me); }
  .speak-btn.busy { opacity: .55; }
  .thumbs { display: flex; gap: 8px; flex-wrap: wrap; padding: 6px 2px; }
  .thumbs .thumb { position: relative; width: 64px; height: 64px; }
  .thumbs .thumb img { width: 64px; height: 64px; object-fit: cover; border-radius: 10px; display: block; }
  .thumbs .thumb .rm { position: absolute; top: -6px; right: -6px; width: 18px; height: 18px; border-radius: 50%; background: var(--warn); color: #fff; border: none; font-size: 12px; line-height: 18px; padding: 0; }
  .msg-thumbs { display: flex; flex-wrap: wrap; gap: 6px; justify-content: flex-end; max-width: 78%; margin-bottom: 4px; }
  .msg-thumbs img { width: 64px; height: 64px; object-fit: cover; border-radius: 10px; }
  #attach { background: var(--chip); border: 1px solid var(--line); border-radius: 12px; width: 42px; height: 42px; font-size: 18px; }
  #stop { background: #fff; color: var(--warn); border: 1px solid var(--warn); border-radius: 12px; padding: 10px 14px; font-size: 15px; white-space: nowrap; }
  /* 工具结果折叠块 */
  .tr-result { display: flex; flex-direction: column; }
  .tr-head { background: none; border: none; padding: 0; font: inherit; width: 100%; text-align: left; color: var(--sub); cursor: pointer; }
  .tr-head b { color: var(--ink); }
  .tr-body { display: none; white-space: pre-wrap; word-break: break-word; margin-top: 4px; font-size: 12px; line-height: 1.5; }
  .tr-result.open .tr-body { display: block; }
  .tr-result .caret { transition: transform .15s; }
  .tr-result.open .caret { transform: rotate(90deg); }
  /* 一轮工具流水折叠容器 */
  .tool-flow { margin: 4px 0; }
  .tf-head { background: none; border: none; padding: 0; font: inherit; width: 100%; text-align: left;
    color: var(--sub); cursor: pointer; display: flex; gap: 6px; align-items: center; }
  .tf-head b { color: var(--ink); }
  .tf-head .tf-fail { color: var(--warn); }
  .tf-body { display: none; flex-direction: column; gap: 8px; margin-top: 6px; }
  .tool-flow.open .tf-body { display: flex; }
  .tool-flow .caret { transition: transform .15s; }
  .tool-flow.open .caret { transform: rotate(90deg); }
  /* 抽屉浮层：遮罩 + 底部面板（会话列表 / 设置共用） */
  #mask { position: fixed; inset: 0; background: rgba(20,24,32,.35); z-index: 10; display: none; }
  #mask.open { display: block; }
  .icon-btn { background: none; border: none; font-size: 18px; color: var(--sub); padding: 4px 6px; }
  .drawer { position: fixed; left: 50%; bottom: 0; width: min(680px, 100%); z-index: 11;
    background: var(--card); border: 1px solid var(--line); border-bottom: none;
    border-radius: 16px 16px 0 0; padding: 16px; display: flex; flex-direction: column; gap: 10px;
    max-height: 76vh; overflow-y: auto; transform: translateX(-50%) translateY(105%);
    transition: transform .22s ease; }
  .drawer.open { transform: translateX(-50%) translateY(0); }
  .drawer .head { display: flex; align-items: center; justify-content: space-between; }
  .drawer .head h3 { font-size: 15px; margin: 0; }
  .drawer .close { background: none; border: none; font-size: 18px; color: var(--sub); padding: 4px 8px; }
  .drawer label { font-size: 12px; color: var(--sub); display: flex; flex-direction: column; gap: 4px; }
  .drawer select, .drawer input { border: 1px solid var(--line); border-radius: 10px; padding: 8px; font-size: 14px; background: #fff; color: var(--ink); }
  .drawer .row { display: flex; gap: 8px; }
  .drawer .row button { flex: 1; }
  .drawer .meta { font-size: 12px; color: var(--sub); }
  .drawer .note-err { color: var(--warn); font-size: 12px; min-height: 14px; }
  /* 会话列表 */
  .sess-list { display: flex; flex-direction: column; gap: 8px; }
  .sess-item { border: 1px solid var(--line); border-radius: 12px; padding: 10px 12px; display: flex; gap: 10px; align-items: center; }
  .sess-item.cur { border-color: var(--me); background: var(--chip); }
  .sess-main { flex: 1; min-width: 0; }
  .sess-title { font-size: 14px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .sess-gist { font-size: 12px; color: var(--sub); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; margin-top: 2px; }
  .sess-time { font-size: 11px; color: var(--sub); margin-top: 2px; }
  .sess-del { background: none; border: none; color: var(--warn); font-size: 16px; padding: 4px 8px; }
  /* 计划步骤卡片 */
  .plan { font-size: 13px; }
  .plan .plan-head { font-size: 12px; color: var(--sub); margin-bottom: 6px; }
  .plan .plan-steps { display: flex; flex-direction: column; gap: 6px; }
  .plan .plan-step { display: flex; gap: 8px; line-height: 1.5; }
  .plan .plan-step .mark { flex: 0 0 auto; }
  .plan .plan-step.done, .plan .plan-step.skip { color: var(--sub); }
  .plan .plan-note { font-size: 12px; color: var(--sub); margin-top: 6px; }
</style>
</head>
<body>
<div class="wrap">
  <header>
    <h1>Agent 手机端</h1>
    <div class="status"><span class="dot" id="dot"></span><span id="stat">连接中…</span>
      <button id="sessionsBtn" class="icon-btn" title="会话">☰</button>
      <button id="gear" class="icon-btn" title="设置">⚙</button></div>
  </header>
  <div id="feed"></div>
  <div id="mask"></div>

  <div class="drawer" id="sessions">
    <div class="head"><h3>会话</h3><button class="close" id="closeSessions" title="关闭">×</button></div>
    <div class="sess-list" id="sessList"></div>
    <div class="row"><button class="act primary" id="newSession">＋ 新对话</button></div>
  </div>

  <div class="drawer" id="settings">
    <div class="head"><h3>设置</h3><button class="close" id="closeSettings" title="关闭">×</button></div>
    <label>服务商
      <select id="selProvider"></select>
    </label>
    <label>模型
      <input id="inModel" list="modelList" autocomplete="off">
      <datalist id="modelList"></datalist>
    </label>
    <label>接口地址
      <input id="inBase" type="text" autocomplete="off" placeholder="https://… 或 http://127.0.0.1:8080/v1">
    </label>
    <label>API Key
      <input id="inKey" type="password" autocomplete="off" placeholder="留空保持不变">
    </label>
    <div class="row">
      <label>温度<input id="inTemp" type="number" step="0.1" min="0" max="2"></label>
      <label>超时（秒）<input id="inTimeout" type="number" min="10" max="1800"></label>
    </div>
    <label>思考
      <select id="selThink">
        <option value="on">开</option>
        <option value="off">关</option>
        <option value="auto">自动</option>
      </select>
    </label>
    <label>朗读
      <select id="selSpeak">
        <option value="off">关</option>
        <option value="auto">自动朗读新回复</option>
      </select>
    </label>
    <label>朗读方式
      <select id="selMode">
        <option value="auto">自动（有语音用浏览器，否则后端合成）</option>
        <option value="browser">浏览器语音</option>
        <option value="backend">后端合成（离线普通话）</option>
      </select>
    </label>
    <label>语音
      <select id="selVoice">
        <option value="auto">自动（普通话优先）</option>
      </select>
    </label>
    <label>语速
      <select id="selRate">
        <option value="slow">慢</option>
        <option value="normal">正常</option>
        <option value="fast">快</option>
      </select>
    </label>
    <div id="voiceDiag" class="meta"></div>
    <div class="meta" id="setMeta"></div>
    <div class="note-err" id="setErr"></div>
    <div class="row">
      <button class="act primary" id="btnSave">保存</button>
      <button class="act danger" id="btnCancel">取消</button>
    </div>
  </div>
  <footer>
    <div class="thumbs" id="thumbs"></div>
    <div class="foot-in">
      <button id="attach" title="添加图片">📎</button>
      <textarea id="input" rows="1" placeholder="说点什么…"></textarea>
      <button id="stop" style="display:none">停止</button>
      <button id="send">发送</button>
    </div>
  </footer>
  <input type="file" id="file" accept="image/*" multiple hidden>
</div>
<script>
const TOKEN = new URLSearchParams(location.search).get("token") || "";
const feed = document.getElementById("feed");
const statEl = document.getElementById("stat");
const dot = document.getElementById("dot");
const input = document.getElementById("input");
const sendBtn = document.getElementById("send");
const stopBtn = document.getElementById("stop");
const fileInput = document.getElementById("file");
const attachBtn = document.getElementById("attach");
const thumbs = document.getElementById("thumbs");
const gearBtn = document.getElementById("gear");
const settingsBox = document.getElementById("settings");
const mask = document.getElementById("mask");
const closeBtn = document.getElementById("closeSettings");
const sessionsBtn = document.getElementById("sessionsBtn");
const sessionsBox = document.getElementById("sessions");
const closeSessionsBtn = document.getElementById("closeSessions");
const sessList = document.getElementById("sessList");
const selProvider = document.getElementById("selProvider");
const inModel = document.getElementById("inModel");
const modelList = document.getElementById("modelList");
const inBase = document.getElementById("inBase");
const inKey = document.getElementById("inKey");
const inTemp = document.getElementById("inTemp");
const inTimeout = document.getElementById("inTimeout");
const selThink = document.getElementById("selThink");
const selSpeak = document.getElementById("selSpeak");
const selVoice = document.getElementById("selVoice");
const selRate = document.getElementById("selRate");
const selMode = document.getElementById("selMode");
const voiceDiag = document.getElementById("voiceDiag");
const setMeta = document.getElementById("setMeta");
const setErr = document.getElementById("setErr");
const btnSave = document.getElementById("btnSave");
const btnCancel = document.getElementById("btnCancel");
const newSessionBtn = document.getElementById("newSession");
let busy = false;
let currentBubble = null;
let currentReason = null;
let currentFlow = null;
let pendingImgs = [];
let providers = [];
let settings = null;
let currentSid = "";
// 自动朗读是手机本地偏好，不进后端配置：只存浏览器 localStorage。
let autoRead = localStorage.getItem("autoRead") === "auto";

function setBusy(on) {
  busy = on;
  dot.classList.toggle("busy", on);
  sendBtn.disabled = on;
  sendBtn.style.display = on ? "none" : "";
  stopBtn.style.display = on ? "" : "none";
  statEl.textContent = on ? "处理中…" : "空闲";
}

function esc(s) {
  return String(s == null ? "" : s).replace(/[&<>"']/g, c => (
    {"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
}

function addDiv(cls, html) {
  const d = document.createElement("div");
  d.className = cls;
  if (html != null) d.innerHTML = html;
  feed.appendChild(d);
  feed.scrollTop = feed.scrollHeight;
  return d;
}

function appendUser(text, urls) {
  const m = document.createElement("div");
  m.className = "msg me";
  let html = "";
  if (urls && urls.length) {
    html += `<div class="msg-thumbs">` + urls.map(u => `<img src="${u}">`).join("") + `</div>`;
  }
  if (text) html += `<div class="bubble">${esc(text)}</div>`;
  m.innerHTML = html;
  feed.appendChild(m);
  feed.scrollTop = feed.scrollHeight;
}

function ensureBubble() {
  if (!currentBubble) {
    const m = document.createElement("div");
    m.className = "msg bot";
    m.innerHTML = '<div class="bubble"></div>';
    feed.appendChild(m);
    currentBubble = m.querySelector(".bubble");
  }
  return currentBubble;
}

function makeReason() {
  const box = addDiv("reason");
  const head = document.createElement("button");
  head.className = "reason-head";
  head.innerHTML = `<span>思考 · <span class="reason-count">0</span> 字</span><span class="reason-caret">▸</span>`;
  const body = document.createElement("div");
  body.className = "reason-body";
  head.onclick = () => box.classList.toggle("open");
  box.appendChild(head);
  box.appendChild(body);
  return { box, body, count: head.querySelector(".reason-count") };
}

function fileUrl(tok) {
  if (!tok) return "";
  return `/file/${encodeURIComponent(tok)}?token=` + encodeURIComponent(TOKEN);
}

function renderImages(toks) {
  if (!toks || !toks.length) return;
  const box = addDiv("images");
  box.innerHTML = toks.map(t => {
    const src = fileUrl(t);
    return `<a class="img-cell" href="${src}" target="_blank"><img src="${src}" alt="" onerror="this.closest('.img-cell').remove()"></a>`;
  }).join("");
}

// ── 朗读：浏览器自带语音合成（手机系统音，离线/不占电脑算力） ──────────
const Speaker = {
  ok: !!window.speechSynthesis,
  voice: null,
  voiceName: localStorage.getItem("voiceName") || "",
  rate: localStorage.getItem("voiceRate") || "normal",
  mode: localStorage.getItem("speakMode") || "auto",   // auto | browser | backend
  _audio: null,
  _pending: false,                                       // 后端合成等待期占位
  _webRate: {slow: 0.75, normal: 1.0, fast: 1.3},
  _norm(v) { return (v.locale || v.lang || v.name || "").replace(/_/g, "-").toLowerCase(); },
  _cantonese(v) {
    const l = this._norm(v);
    const n = (v.name || "").toLowerCase();
    return /yue/.test(l) || /(^|[-:])(hk|mo|hant|tw)([-:]|$)/.test(l)
      || /粤语|广东话|cantonese/.test(n);
  },
  _mandarin(v) {
    const l = this._norm(v);
    const n = (v.name || "");
    return /cn|sg|hans|cmn|beijing|mandarin/.test(l) || /普通话|中文|国语/.test(n);
  },
  _pick() {
    if (!this.ok) return;
    const vs = speechSynthesis.getVoices() || [];
    // 手动指定的语音优先；已不在列表里就放弃，回到自动挑选
    if (this.voiceName) {
      const hit = vs.find(v => v.name === this.voiceName);
      if (hit) { this.voice = hit; return; }
      this.voiceName = "";
    }
    this.voice =
      vs.find(v => /zh[-_]cn/i.test(v.locale)) ||                  // 精确：中国大陆普通话
      vs.find(v => this._mandarin(v) && !this._cantonese(v)) ||    // 简体/普通话变体
      vs.find(v => /^zh/i.test(this._norm(v)) && !this._cantonese(v)) || // 其它非粤非繁中文
      vs[0] || null;                                               // 兜底：任意可用语音，先保证能出声
  },
  useBackend() {
    if (this.mode === "backend") return true;
    if (this.mode === "browser") return false;
    // auto：浏览器有可用语音就走浏览器（哪怕是粤语，也比无声强）；完全没语音才回落后端
    return !this.voice || !this.ok;
  },
  speak(text, onEnd) {
    if (!text) return;
    this.stop();
    if (this.useBackend() || !this.ok) { this._playBackend(text, onEnd); return; }
    const u = new SpeechSynthesisUtterance(text);
    if (this.voice) { u.voice = this.voice; u.lang = this.voice.lang; }
    else u.lang = "zh-CN";
    u.rate = this._webRate[this.rate] || 1.0;
    u.onend = () => onEnd && onEnd();
    u.onerror = () => onEnd && onEnd();
    speechSynthesis.speak(u);
  },
  async _playBackend(text, onEnd) {
    const done = () => { this._pending = false; onEnd && onEnd(); };
    this._pending = true;
    try {
      const r = await postJSON("/api/tts", { text, rate: this.rate });
      const j = await r.json();
      if (!j.ok || !j.file) { done(); return; }
      const a = this._ensureAudio();
      a.src = fileUrl(j.file);
      a.onended = done;
      a.onerror = done;
      a.play().catch(done);
    } catch { done(); }
  },
  _ensureAudio() {
    if (!this._audio) {
      const a = new Audio();
      a.preload = "auto";
      a.style.display = "none";
      document.body.appendChild(a);
      this._audio = a;
    }
    return this._audio;
  },
  stop() {
    this._pending = false;
    if (this.ok) speechSynthesis.cancel();
    if (this._audio) {
      this._audio.pause();
      this._audio.removeAttribute("src");
      this._audio.load();
    }
  },
  speaking() {
    const web = this.ok && speechSynthesis.speaking;
    const be = this._audio && !this._audio.paused;
    return web || be || this._pending;
  }
};
function fillVoiceOptions() {
  if (!Speaker.ok) return;
  const vs = speechSynthesis.getVoices() || [];
  selVoice.innerHTML = "";
  const auto = document.createElement("option");
  auto.value = "auto"; auto.textContent = "自动（普通话优先）";
  selVoice.appendChild(auto);
  vs.forEach(v => {
    const o = document.createElement("option");
    o.value = v.name;
    o.textContent = `${v.name}（${v.locale || v.lang || ""}）`;
    selVoice.appendChild(o);
  });
  selVoice.value = Speaker.voiceName || "auto";
}
function voiceTag(v) {
  if (Speaker._cantonese(v)) return "粤";
  if (Speaker._mandarin(v)) return "普";
  if (/^zh/i.test(Speaker._norm(v))) return "中";
  return "?";
}
function renderVoiceDiag() {
  if (!voiceDiag) return;
  if (!Speaker.ok) { voiceDiag.textContent = "本浏览器不支持语音合成"; return; }
  const vs = speechSynthesis.getVoices() || [];
  const cur = Speaker.voice;
  const lines = [
    `朗读方式：${Speaker.mode}${Speaker.useBackend() ? "（将走后端合成）" : "（走浏览器语音）"}`,
    `当前选中：${cur ? `${cur.name}（${cur.locale || cur.lang || "?"}）` : "未选到，将用系统默认音"}`,
    `本地偏好：${Speaker.voiceName ? Speaker.voiceName : "（自动）"}`,
    `共 ${vs.length} 个语音：`
  ];
  vs.forEach(v => lines.push(`· [${voiceTag(v)}] ${v.name}（${v.locale || v.lang || "?"}）`));
  voiceDiag.textContent = lines.join("\n");
}
if (Speaker.ok) {
  Speaker._pick();
  fillVoiceOptions();
  renderVoiceDiag();
  speechSynthesis.onvoiceschanged = () => { Speaker._pick(); fillVoiceOptions(); renderVoiceDiag(); };
}
selVoice.onchange = () => {
  Speaker.voiceName = selVoice.value === "auto" ? "" : selVoice.value;
  localStorage.setItem("voiceName", Speaker.voiceName);
  Speaker._pick();
  Speaker.stop();
  renderVoiceDiag();
};
selRate.value = Speaker.rate;
selRate.onchange = () => {
  Speaker.rate = selRate.value in Speaker._webRate ? selRate.value : "normal";
  localStorage.setItem("voiceRate", Speaker.rate);
  Speaker.stop();
};
selMode.value = Speaker.mode;
selMode.onchange = () => {
  Speaker.mode = ["auto", "browser", "backend"].includes(selMode.value) ? selMode.value : "auto";
  localStorage.setItem("speakMode", Speaker.mode);
  Speaker.stop();
  renderVoiceDiag();
};

function mdToPlain(md) {
  let t = String(md == null ? "" : md);
  t = t.replace(/```[\s\S]*?```/g, "（代码略）");
  t = t.replace(/!\[([^\]]*)\]\([^)]*\)/g, "$1");
  t = t.replace(/\[([^\]]*)\]\([^)]*\)/g, "$1");
  t = t.replace(/^#{1,6}\s*/gm, "");
  t = t.replace(/\*\*([^*]+)\*\*/g, "$1").replace(/\*([^*]+)\*/g, "$1");
  t = t.replace(/`([^`]+)`/g, "$1");
  t = t.replace(/^[-*+]\s+/gm, "");
  t = t.replace(/[#>*_~]/g, "");
  return t.replace(/[ \t]+/g, " ").replace(/\s+\n/g, "\n").replace(/\n{2,}/g, "\n").trim();
}

function attachSpeak(msgEl, textEl) {
  const bar = document.createElement("div");
  bar.className = "bot-actions";
  const b = document.createElement("button");
  b.className = "speak-btn";
  const reset = () => { b.classList.remove("on", "busy"); b.textContent = "🔊"; b.title = "朗读这条"; };
  b.textContent = "🔊";
  b.title = "朗读这条";
  b.onclick = () => {
    if (Speaker.speaking()) { Speaker.stop(); reset(); return; }
    const txt = mdToPlain(textEl.textContent);
    if (!txt) return;
    b.classList.add("on");
    if (Speaker.useBackend()) { b.classList.add("busy"); b.textContent = "⏳"; b.title = "离线合成中…"; }
    Speaker.speak(txt, reset);
  };
  bar.appendChild(b);
  msgEl.appendChild(bar);
}

function fmtElapsed(e) {
  if (e == null) return "";
  const n = Number(e);
  if (!isFinite(n)) return "";
  return ` · ${n.toFixed(1)}s`;
}

function makeFlow() {
  const box = document.createElement("div");
  box.className = "tool-flow";
  const head = document.createElement("button");
  head.className = "tf-head";
  const body = document.createElement("div");
  body.className = "tf-body";
  box.appendChild(head); box.appendChild(body);
  feed.appendChild(box);
  const flow = { box, head, body, total: 0, ok: 0, fail: 0 };
  head.onclick = () => box.classList.toggle("open");
  refreshFlow(flow);
  return flow;
}

function refreshFlow(flow) {
  let st = "";
  if (flow.fail > 0) st = ` · <span class="tf-fail">失败 ${flow.fail}</span>`;
  else if (flow.ok > 0) st = ` · 成功 ${flow.ok}`;
  flow.head.innerHTML = `🔧 <b>${flow.total} 个工具</b>${st} <span class="caret">▸</span>`;
}

function renderToolResult(ev, mount) {
  const box = document.createElement("div");
  box.className = "tr-result";
  const ok = ev.ok ? "成功" : "失败";
  const head = document.createElement("button");
  head.className = "tr-head";
  head.innerHTML = `<b>${esc(ev.name || "?")}</b> · ${ok}${fmtElapsed(ev.elapsed)} <span class="caret">▸</span>`;
  const body = document.createElement("div");
  body.className = "tr-body";
  body.textContent = ev.output || "";
  head.onclick = () => box.classList.toggle("open");
  box.appendChild(head);
  box.appendChild(body);
  (mount || feed).appendChild(box);
}

function renderArtifact(ev) {
  const box = addDiv("artifact");
  const name = ev.name || ev.file || "产物";
  const kind = ev.kind || "file";
  const src = fileUrl(ev.file);
  let html = `<div class="art-meta">📎 ${esc(name)}</div>`;
  if (kind === "image" && src) html += `<img class="art-img" src="${src}" alt="" onerror="this.remove()">`;
  else if (kind === "audio" && src) html += `<audio controls src="${src}"></audio>`;
  else if (kind === "video" && src) html += `<video controls src="${src}"></video>`;
  else if (src) html += `<a class="art-dl" href="${src}" download="${esc(name)}">下载文件</a>`;
  box.innerHTML = html;
}

// 计划步骤：状态符号与桌面端对齐（○ 待 · ◐ 在做 · ● 完 · – 跳过）
const PLAN_MARK = { todo: "○", doing: "◐", done: "●", skip: "–" };
function renderPlan(ev) {
  const steps = ev.steps || [];
  if (!steps.length) return;
  const total = steps.length;
  const done = steps.filter(s => s.state === "done" || s.state === "skip").length;
  const doing = steps.find(s => s.state === "doing");
  let head;
  if (doing) {
    const idx = steps.indexOf(doing) + 1;
    head = `第 ${idx} 步 / 共 ${total} 步 · ${esc(doing.text || "")}`;
  } else if (done >= total) {
    head = `${total} 步全做完了`;
  } else {
    head = `已做 ${done} 步 / 共 ${total} 步`;
  }
  const box = addDiv("card plan");
  let html = `<div class="plan-head">${esc(head)}</div><div class="plan-steps">`;
  steps.forEach(s => {
    const st = s.state || "todo";
    const mark = PLAN_MARK[st] || "○";
    html += `<div class="plan-step ${esc(st)}"><span class="mark">${mark}</span><span>${esc(s.text || "")}</span></div>`;
  });
  html += "</div>";
  if (ev.note) html += `<div class="plan-note">↳ ${esc(ev.note)}</div>`;
  box.innerHTML = html;
}

async function postJSON(path, body) {
  const q = TOKEN ? "?token=" + encodeURIComponent(TOKEN) : "";
  const r = await fetch(path + q, {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify(body || {})
  });
  if (r.status === 401) { addDiv("err", "令牌不对或已失效，重新扫码进入"); }
  return r;
}

function card(ev) {
  const box = addDiv("card");
  return box;
}

function renderQuestion(ev) {
  const box = card(ev);
  const opts = ev.options || [];
  const multi = !!ev.multi;
  const picks = new Set();
  let html = `<div class="q">${esc(ev.question || "")}</div><div class="opts">`;
  opts.forEach((o, i) => {
    const label = typeof o === "string" ? o : (o.label || o.value || String(i));
    const desc = typeof o === "string" ? "" : (o.description || "");
    html += `<button class="opt" data-i="${i}"><span>${esc(label)}</span>${desc ? `<small>${esc(desc)}</small>` : ""}</button>`;
  });
  html += "</div>";
  if (ev.hint) html += `<div class="hint">${esc(ev.hint)}</div>`;
  box.innerHTML = html;
  box.querySelectorAll(".opt").forEach(btn => {
    btn.onclick = () => {
      const i = Number(btn.dataset.i);
      if (multi) {
        btn.classList.toggle("on");
        if (picks.has(i)) picks.delete(i); else picks.add(i);
      } else {
        box.querySelectorAll(".opt").forEach(b => b.classList.remove("on"));
        btn.classList.add("on");
        picks.clear(); picks.add(i);
      }
    };
  });
  const acts = document.createElement("div");
  acts.className = "acts";
  const ok = document.createElement("button");
  ok.className = "act primary"; ok.textContent = "提交";
  ok.onclick = async () => {
    const labels = [...picks].map(i => typeof opts[i] === "string" ? opts[i] : (opts[i].label || opts[i].value));
    await postJSON("/api/answer", { call_id: ev.call_id, picks: labels });
    box.style.opacity = .6;
  };
  acts.appendChild(ok);
  box.appendChild(acts);
}

function renderApproval(ev) {
  const box = card(ev);
  box.innerHTML = `<div class="q">是否允许执行 <b>${esc(ev.name || "?")}</b>？</div>
    <div class="hint">${esc(JSON.stringify(ev.args || {}))}</div>`;
  const acts = document.createElement("div"); acts.className = "acts";
  const ok = document.createElement("button"); ok.className = "act primary"; ok.textContent = "允许";
  const no = document.createElement("button"); no.className = "act danger"; no.textContent = "拒绝";
  ok.onclick = async () => { await postJSON("/api/approval", { call_id: ev.call_id, allow: true }); box.style.opacity = .6; };
  no.onclick = async () => { await postJSON("/api/approval", { call_id: ev.call_id, allow: false }); box.style.opacity = .6; };
  acts.appendChild(ok); acts.appendChild(no); box.appendChild(acts);
}

function renderGrant(ev) {
  const box = card(ev);
  const verb = ev.action === "grant" ? "放行" : "移除";
  box.innerHTML = `<div class="q">目录授权 · ${verb} <b>${esc(ev.path || "")}</b></div>`;
  const acts = document.createElement("div"); acts.className = "acts";
  const ok = document.createElement("button"); ok.className = "act primary"; ok.textContent = "允许";
  const no = document.createElement("button"); no.className = "act danger"; no.textContent = "拒绝";
  ok.onclick = async () => { await postJSON("/api/grant", { call_id: ev.call_id, allow: true }); box.style.opacity = .6; };
  no.onclick = async () => { await postJSON("/api/grant", { call_id: ev.call_id, allow: false }); box.style.opacity = .6; };
  acts.appendChild(ok); acts.appendChild(no); box.appendChild(acts);
}

function handle(ev) {
  switch (ev.type) {
    case "status":
      if (ev.text) statEl.textContent = ev.text;
      break;
    case "delta": {
      const b = ensureBubble();
      b.textContent += ev.text || "";
      feed.scrollTop = feed.scrollHeight;
      break;
    }
    case "reasoning": {
      if (!currentReason) currentReason = makeReason();
      currentReason.body.textContent += ev.text || "";
      currentReason.count.textContent = currentReason.body.textContent.length;
      break;
    }
    case "tool_call": {
      if (!currentFlow) currentFlow = makeFlow();
      currentFlow.total++;
      const tCall = document.createElement("div");
      tCall.className = "tool";
      tCall.innerHTML = `<b>${esc(ev.name)}</b> ${esc(JSON.stringify(ev.args || {}))}`;
      currentFlow.body.appendChild(tCall);
      refreshFlow(currentFlow);
      break;
    }
    case "tool_result": {
      if (!currentFlow) currentFlow = makeFlow();
      if (ev.ok) currentFlow.ok++; else currentFlow.fail++;
      renderToolResult(ev, currentFlow.body);
      refreshFlow(currentFlow);
      break;
    }
    case "plan":
    case "task_plan": renderPlan(ev); break;
    case "question": renderQuestion(ev); break;
    case "approval": renderApproval(ev); break;
    case "grant": renderGrant(ev); break;
    case "artifact": renderArtifact(ev); break;
    case "image": renderImages(ev.images); break;
    case "note":
      addDiv("note", esc(ev.text || ""));
      break;
    case "error":
      addDiv("err", esc(ev.message || "出错了"));
      // 兜底解锁：后端正常会紧跟一条 done 收尾；万一漏发，这里也不能把按钮一直卡成忙。
      currentBubble = null;
      currentReason = null;
      currentFlow = null;
      setBusy(false);
      break;
    case "done": {
      const msgEl = currentBubble ? currentBubble.parentElement : null;
      if (msgEl && currentBubble) attachSpeak(msgEl, currentBubble);
      if (autoRead && currentBubble) {
        const txt = mdToPlain(currentBubble.textContent);
        if (txt) Speaker.speak(txt);
      }
      currentBubble = null;
      currentReason = null;
      currentFlow = null;
      setBusy(false);
      break;
    }
    default:
      break;
  }
}

async function loadState() {
  const q = TOKEN ? "?token=" + encodeURIComponent(TOKEN) : "";
  const r = await fetch("/api/state" + q);
  if (r.status === 401) { addDiv("err", "令牌不对或已失效"); return; }
  const s = await r.json();
  renderHistory(s.history);
  currentSid = s.session ? s.session.id : "";
  renderSessions(s.sessions, currentSid);
  if (s.settings) applySettings(s.settings);
  setBusy(!!s.busy);
}

function connect() {
  const es = new EventSource("/events?token=" + encodeURIComponent(TOKEN));
  es.onopen = () => { statEl.textContent = "已连接"; };
  es.onmessage = (e) => {
    try { handle(JSON.parse(e.data)); } catch (_) {}
  };
  es.onerror = () => { statEl.textContent = "连接断开，重连中…"; };
}

function shortModel(name) {
  if (!name) return "";
  let n = String(name).replace(/\\/g, "/").split("/").pop();
  n = n.replace(/-\d{5}-of-\d{5}\.gguf$/i, "").replace(/\.gguf$/i, "");
  return n.length > 28 ? n.slice(0, 26) + "…" : (n || name);
}

function providerDraft(name) {
  return providers.find(p => p.name === name) || null;
}

function fillProviderForm(name) {
  const p = providerDraft(name);
  modelList.innerHTML = ((p && p.models) || []).map(m => `<option value="${esc(m)}">`).join("");
  if (!p) return;
  inModel.value = p.model || "";
  inBase.value = p.base_url || "";
  inKey.value = settings ? (settings.api_key || "") : "";
}

function applySettings(s) {
  settings = s;
  providers = s.providers || [];
  selProvider.innerHTML = providers.map(p =>
    `<option value="${esc(p.name)}" ${p.name === s.provider ? "selected" : ""}>${esc(p.label)}</option>`).join("");
  fillProviderForm(s.provider);
  inModel.value = s.model || "";
  inBase.value = s.base_url || "";
  inKey.value = s.api_key || "";
  inTemp.value = s.temperature != null ? s.temperature : "";
  inTimeout.value = s.request_timeout != null ? s.request_timeout : "";
  selThink.value = s.thinking === true ? "on" : (s.thinking === false ? "off" : "auto");
  setMeta.textContent = `${s.label || ""} · ${shortModel(s.model)}`;
  setErr.textContent = "";
}

function fmtTime(epoch) {
  if (!epoch) return "";
  const d = new Date(Number(epoch) * 1000);
  const p = x => String(x).padStart(2, "0");
  return `${p(d.getMonth()+1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
}

function renderSessions(metas, curSid) {
  sessList.innerHTML = "";
  if (!metas || !metas.length) {
    sessList.innerHTML = `<div class="meta">还没有历史会话</div>`;
    return;
  }
  metas.forEach(m => {
    const item = document.createElement("div");
    item.className = "sess-item" + (m.id === curSid ? " cur" : "");
    const main = document.createElement("div");
    main.className = "sess-main";
    main.innerHTML = `<div class="sess-title">${esc(m.title || "未命名")}</div>` +
      (m.gist ? `<div class="sess-gist">${esc(m.gist)}</div>` : "") +
      `<div class="sess-time">${fmtTime(m.updated)}</div>`;
    main.onclick = () => loadSession(m.id);
    const del = document.createElement("button");
    del.className = "sess-del"; del.title = "删除"; del.textContent = "×";
    del.onclick = (e) => { e.stopPropagation(); deleteSession(m.id); };
    item.appendChild(main);
    item.appendChild(del);
    sessList.appendChild(item);
  });
}

function clearFeed() {
  feed.innerHTML = "";
  currentBubble = null;
  currentReason = null;
  currentFlow = null;
}

function renderArtCard(art) {
  const box = addDiv("artifact");
  const name = art.name || "产物";
  const kind = art.kind || "file";
  const src = art.file ? fileUrl(art.file) : "";
  let html = `<div class="art-meta">📎 ${esc(name)}</div>`;
  if (kind === "image" && src) html += `<img class="art-img" src="${src}" alt="" onerror="this.remove()">`;
  else if (kind === "audio" && src) html += `<audio controls src="${src}"></audio>`;
  else if (kind === "video" && src) html += `<video controls src="${src}"></video>`;
  else if (src) html += `<a class="art-dl" href="${src}" download="${esc(name)}">下载文件</a>`;
  box.innerHTML = html;
}

function renderHistory(msgs) {
  clearFeed();
  (msgs || []).forEach(m => {
    if (m.role === "user") {
      const urls = (m.images || []).map(fileUrl);
      appendUser(m.content || "", urls);
    } else if (m.role === "assistant") {
      const b = addDiv("msg bot");
      const bub = document.createElement("div");
      bub.className = "bubble";
      bub.innerHTML = esc(m.content || "");
      b.appendChild(bub);
      attachSpeak(b, bub);
      renderImages(m.images);
      ((m.ui && m.ui.arts) || []).forEach(renderArtCard);
    } else if (m.role === "note") addDiv("note", esc(m.content || ""));
  });
}

async function loadSession(sid) {
  Speaker.stop();
  const r = await postJSON("/api/session/load", { sid });
  const j = await r.json().catch(() => ({}));
  if (j.ok) {
    currentSid = j.session.id;
    renderHistory(j.history);
    renderSessions(j.sessions, currentSid);
  } else {
    setErr.textContent = j.error || "切换失败";
  }
}

async function deleteSession(sid) {
  Speaker.stop();
  const r = await postJSON("/api/session/delete", { sid });
  const j = await r.json().catch(() => ({}));
  if (j.ok) {
    currentSid = j.session.id;
    renderSessions(j.sessions, currentSid);
    if (sid !== currentSid) return;
    renderHistory(j.history || []);
  } else {
    setErr.textContent = j.error || "删除失败";
  }
}

function readAsDataURL(f) {
  return new Promise(res => {
    const fr = new FileReader();
    fr.onload = () => res(fr.result);
    fr.onerror = () => res("");
    fr.readAsDataURL(f);
  });
}

attachBtn.onclick = () => fileInput.click();
fileInput.onchange = async () => {
  const files = Array.from(fileInput.files || []).slice(0, 6);
  fileInput.value = "";
  if (!files.length) return;
  for (const f of files) {
    const url = URL.createObjectURL(f);
    const data = (await readAsDataURL(f)).split(",")[1] || "";
    let id = "";
    try {
      const r = await postJSON("/api/attach", { files: [{ name: f.name, data }] });
      const j = await r.json().catch(() => ({}));
      id = (j.images || [])[0] || "";
    } catch (_) {}
    if (id) pendingImgs.push({ id, url, name: f.name });
    else URL.revokeObjectURL(url);
  }
  renderThumbs();
};

function renderThumbs() {
  thumbs.innerHTML = "";
  pendingImgs.forEach((im, i) => {
    const t = document.createElement("div");
    t.className = "thumb";
    t.innerHTML = `<img src="${im.url}"><button class="rm" title="移除">×</button>`;
    t.querySelector(".rm").onclick = () => {
      URL.revokeObjectURL(im.url);
      pendingImgs.splice(i, 1);
      renderThumbs();
    };
    thumbs.appendChild(t);
  });
}

sendBtn.onclick = async () => {
  const text = input.value.trim();
  const ids = pendingImgs.map(i => i.id);
  const urls = pendingImgs.map(i => i.url);
  if ((!text && !ids.length) || busy) return;
  Speaker.stop();
  appendUser(text, urls);
  pendingImgs = [];
  renderThumbs();
  input.value = "";
  setBusy(true);
  currentBubble = null;
  currentReason = null;
  currentFlow = null;
  await postJSON("/api/chat", { text, images: ids });
};

input.addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); sendBtn.click(); }
});

stopBtn.onclick = async () => {
  await postJSON("/api/stop", {});
  setBusy(false);
};

function toggleDrawer(box, open) {
  const on = open == null ? !box.classList.contains("open") : open;
  [settingsBox, sessionsBox].forEach(b => b.classList.remove("open"));
  if (on) box.classList.add("open");
  mask.classList.toggle("open", on);
}

gearBtn.onclick = () => toggleDrawer(settingsBox);
sessionsBtn.onclick = () => toggleDrawer(sessionsBox);
mask.onclick = () => { toggleDrawer(settingsBox, false); toggleDrawer(sessionsBox, false); };
closeBtn.onclick = () => toggleDrawer(settingsBox, false);
closeSessionsBtn.onclick = () => toggleDrawer(sessionsBox, false);

// 选服务商只填草稿，不发请求；保存时才一次性落盘
selProvider.onchange = () => fillProviderForm(selProvider.value);

// 朗读开关：本地偏好，切到「关」立刻停掉正在念的
selSpeak.value = autoRead ? "auto" : "off";
selSpeak.onchange = () => {
  autoRead = selSpeak.value === "auto";
  localStorage.setItem("autoRead", autoRead ? "auto" : "off");
  if (!autoRead) Speaker.stop();
};

function collectDraft() {
  return {
    provider: selProvider.value,
    model: inModel.value.trim(),
    base_url: inBase.value.trim(),
    api_key: inKey.value,
    temperature: inTemp.value === "" ? null : Number(inTemp.value),
    request_timeout: inTimeout.value === "" ? null : Number(inTimeout.value),
    thinking: selThink.value
  };
}

btnSave.onclick = async () => {
  const r = await postJSON("/api/settings/save", collectDraft());
  const j = await r.json().catch(() => ({}));
  if (j.ok && j.settings) {
    applySettings(j.settings);
    toggleDrawer(settingsBox, false);
  } else {
    setErr.textContent = j.error || "保存失败";
  }
};

btnCancel.onclick = () => {
  if (settings) applySettings(settings);
  setErr.textContent = "";
  toggleDrawer(settingsBox, false);
};

newSessionBtn.onclick = async () => {
  Speaker.stop();
  const r = await postJSON("/api/new-session", {});
  const j = await r.json().catch(() => ({}));
  if (j.ok) {
    currentSid = j.session.id;
    renderHistory(j.history || []);
    renderSessions(j.sessions, currentSid);
    setBusy(false);
  } else {
    setErr.textContent = j.error || "开新对话失败";
  }
};

loadState().then(connect);
</script>
</body>
</html>
"""
