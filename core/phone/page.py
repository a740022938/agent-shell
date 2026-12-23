"""手机端单页：HTML / CSS / JS 全内联，服务层直接吐出。

只依赖浏览器原生能力：EventSource 收流式事件，fetch 发消息与闸门回送。
第一版做文字对话；图片附件暂不在手机端开放。
"""
from __future__ import annotations

PAGE = """<!DOCTYPE html>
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
  .thumbs { display: flex; gap: 8px; flex-wrap: wrap; padding: 6px 2px; }
  .thumbs .thumb { position: relative; width: 64px; height: 64px; }
  .thumbs .thumb img { width: 64px; height: 64px; object-fit: cover; border-radius: 10px; display: block; }
  .thumbs .thumb .rm { position: absolute; top: -6px; right: -6px; width: 18px; height: 18px; border-radius: 50%; background: var(--warn); color: #fff; border: none; font-size: 12px; line-height: 18px; padding: 0; }
  .msg-thumbs { display: flex; flex-wrap: wrap; gap: 6px; justify-content: flex-end; max-width: 78%; margin-bottom: 4px; }
  .msg-thumbs img { width: 64px; height: 64px; object-fit: cover; border-radius: 10px; }
  #attach { background: var(--chip); border: 1px solid var(--line); border-radius: 12px; width: 42px; height: 42px; font-size: 18px; }
</style>
</head>
<body>
<div class="wrap">
  <header>
    <h1>Agent 手机端</h1>
    <div class="status"><span class="dot" id="dot"></span><span id="stat">连接中…</span></div>
  </header>
  <div id="feed"></div>
  <footer>
    <div class="thumbs" id="thumbs"></div>
    <div class="foot-in">
      <button id="attach" title="添加图片">📎</button>
      <textarea id="input" rows="1" placeholder="说点什么…"></textarea>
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
const fileInput = document.getElementById("file");
const attachBtn = document.getElementById("attach");
const thumbs = document.getElementById("thumbs");
let busy = false;
let currentBubble = null;
let currentReason = null;
let pendingImgs = [];

function setBusy(on) {
  busy = on;
  dot.classList.toggle("busy", on);
  sendBtn.disabled = on;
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
    case "tool_call":
      addDiv("tool", `<b>${esc(ev.name)}</b> ${esc(JSON.stringify(ev.args || {}))}`);
      break;
    case "tool_result":
      addDiv("tool", `${esc(ev.name)} · ${ev.ok ? "成功" : "失败"}`);
      break;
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
      break;
    case "done":
      currentBubble = null;
      currentReason = null;
      setBusy(false);
      break;
    default:
      break;
  }
}

async function loadState() {
  const q = TOKEN ? "?token=" + encodeURIComponent(TOKEN) : "";
  const r = await fetch("/api/state" + q);
  if (r.status === 401) { addDiv("err", "令牌不对或已失效"); return; }
  const s = await r.json();
  (s.history || []).forEach(m => {
    if (m.role === "user") appendUser(m.content || "");
    else if (m.role === "assistant") {
      const b = addDiv("msg bot"); b.innerHTML = `<div class="bubble">${esc(m.content || "")}</div>`;
    } else if (m.role === "note") addDiv("note", esc(m.content || ""));
  });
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
  appendUser(text, urls);
  pendingImgs = [];
  renderThumbs();
  input.value = "";
  setBusy(true);
  currentBubble = null;
  currentReason = null;
  await postJSON("/api/chat", { text, images: ids });
};

input.addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); sendBtn.click(); }
});

loadState().then(connect);
</script>
</body>
</html>
"""
