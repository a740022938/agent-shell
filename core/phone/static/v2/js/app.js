/* 手机端 v2：外观三档、键盘高度、Tab、态势带、对话流。
   S9-1 立骨架，S9-2 把「对话」这一页接上真链路：
   发消息 → /api/chat → /events 流 → 气泡、工具流、审批/问答卡。
   任务页与产物页仍是占位（S9-3）。 */
(function () {
  "use strict";

  const $ = function (id) { return document.getElementById(id); };
  const feed = $("feed");
  const stage = document.querySelector(".stage");
  const input = $("input");
  const sendBtn = $("send");
  const stopBtn = $("stop");
  const jumpBtn = $("jump");
  const thumbs = $("thumbs");

  function el(tag, cls, text) {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text != null) n.textContent = text;
    return n;
  }

  // ── 外观：三档（跟随系统 / 暗色 / 浅色）────────────────────
  const THEME_KEY = "phone_theme";
  const MQ = window.matchMedia("(prefers-color-scheme: dark)");

  function themePref() {
    const v = localStorage.getItem(THEME_KEY);
    return (v === "dark" || v === "light") ? v : "auto";
  }

  function applyTheme(pref, save) {
    const v = (pref === "dark" || pref === "light") ? pref : "auto";
    document.documentElement.dataset.theme = v;
    if (save) {
      try { localStorage.setItem(THEME_KEY, v); } catch (e) { /* 隐私模式下就只活这一次 */ }
    }
    document.querySelectorAll("[data-pref]").forEach(function (b) {
      b.classList.toggle("on", b.dataset.pref === v);
    });
    const note = $("themeNote");
    if (note) {
      note.textContent = v === "auto"
        ? (MQ.matches ? "正跟随系统（现在系统是暗色）" : "正跟随系统（现在系统是浅色）")
        : (v === "dark" ? "已锁定暗色" : "已锁定浅色");
    }
    // 安卓状态栏跟着走，别在深色页顶一条白
    const meta = $("themeMeta");
    if (meta) {
      const bg = getComputedStyle(document.documentElement)
        .getPropertyValue("--c-bg").trim();
      if (bg) meta.setAttribute("content", bg);
    }
  }

  // ── 键盘：只缩高度、不挪位置（#22 真机复发后的改法）────────────
  // iOS 键盘弹起时会同时把「布局视口」往上滚（visualViewport.offsetTop ≠ 0）。
  // 早先把 offsetTop 也补进 .app 的 top：这两个值都在键盘动画里逐帧变，等于
  // 对同一个位移补两次 —— 真机上越补越跳，输入框整块飞到屏幕顶。
  // 现在反过来做：.app 永远贴屏幕顶（CSS 里 top:0），只让高度跟着可视高度缩；
  // 布局视口真被推走了就把它顶回 0，让「看得见的这一块」重新和 .app 对齐。
  function fixViewport() {
    const vv = window.visualViewport;
    if (!vv) return;
    document.documentElement.style.setProperty("--vvh", vv.height + "px");
    // 只在真被推走时顶回去；已经是 0 就别碰，免得和用户的滚动打架。
    if (vv.offsetTop > 1 || window.scrollY > 0) window.scrollTo(0, 0);
    // 本来就贴在底部的人，键盘起落之后继续贴底；翻到上面的保持原位，别抢滚动。
    if (stick) scrollEnd(false);
  }

  function bindViewport() {
    const vv = window.visualViewport;
    if (!vv) return;
    vv.addEventListener("resize", fixViewport);
    vv.addEventListener("scroll", fixViewport);
    fixViewport();
    // 键盘起落有动画，resize 只报中间帧；落定之后再修一次并贴底。
    const input = $("input");
    const late = function () {
      setTimeout(function () {
        fixViewport();
        // 兜底：万一输入行还是被推出视野，按「最近的边」把它拉回来（整页不动）。
        if (input && document.activeElement === input && input.scrollIntoView) {
          input.scrollIntoView({ block: "nearest", inline: "nearest" });
        }
      }, 320);
    };
    if (input) {
      input.addEventListener("focus", late);
      input.addEventListener("blur", late);
    }
  }

  // ── toast ─────────────────────────────────────────────────
  let toastTimer = 0;
  function toast(text) {
    const box = $("toast");
    if (!box) return;
    box.textContent = text;
    box.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(function () { box.hidden = true; }, 1800);
  }

  // ── 顶栏状态：连接态与干活态分两条线，干活那句优先显示 ─────
  let connKind = "idle";
  let connText = "连接中…";
  let workText = "";

  function paintStat() {
    const dot = $("dot");
    const stat = $("stat");
    if (dot) {
      dot.classList.toggle("on", connKind === "on");
      dot.classList.toggle("err", connKind === "err");
    }
    if (stat) stat.textContent = workText || connText;
  }
  function setConn(kind, text) {
    connKind = kind;
    if (text) connText = text;
    paintStat();
  }
  function setWork(text) {
    workText = text || "";
    paintStat();
    // 有活在干就把顶栏底下那条细进度条滚起来（#64）：手机上原来只有一个步号，
    // 看不出程序是在动还是卡死了。这条不是进度百分比，是「它还在动」的动静。
    const bar = $("actBar");
    if (bar) bar.hidden = !workText;
  }

  // ── 路由：hash 是唯一真源（#66）────────────────────────────
  // 原来整页是「单页 + tab 切换」，没有地址。一旦加二级页，没有 hash 就意味
  // Android 的返回键 / 侧滑会把整个页面退出，从二级页根本退不回来——所以先
  // 补路由，再谈页面。一级页 4 个 tab 不动，二级页一条路一个 view。
  const ROUTE_VIEW = {
    "chat": "chat", "chat/sessions": "sessions",
    "tasks": "tasks", "products": "products",
    "me": "me",
    "me/host": "me-host", "me/engine": "me-engine",
    "me/appearance": "me-appearance", "me/read": "me-read",
    "me/about": "me-about",
  };
  // 二级页归哪个 tab 高亮（进二级页时底栏收起了，这个映射留着给返回时用）
  const VIEW_TAB = {
    chat: "chat", sessions: "chat", tasks: "tasks", products: "products",
    me: "me", "me-host": "me", "me-engine": "me",
    "me-appearance": "me", "me-read": "me", "me-about": "me",
  };

  function routePath() {
    return String(location.hash || "").replace(/^#\/?/, "").replace(/\/+$/, "");
  }

  // 进二级页用 push（返回键能退回来）；切一级 tab 用 replace（bottom tab 不留历史堆）。
  function go(path) {
    const p = String(path || "chat").replace(/^\/+/, "");
    if (routePath() === p) { paintRoute(p); return; }
    const isSub = p.indexOf("/") >= 0;
    if (!isSub && history.replaceState) {
      history.replaceState(null, "", "#/" + p);
      paintRoute(p);
    } else {
      location.hash = "#/" + p;
    }
  }

  function showTab(name, sub) { go(sub ? name + "/" + sub : name); }

  function paintRoute(path) {
    const view = ROUTE_VIEW[path] || "chat";
    const tab = VIEW_TAB[view] || "chat";
    const isSub = path.indexOf("/") >= 0;
    document.querySelectorAll(".view").forEach(function (v) {
      v.hidden = v.dataset.view !== view;
    });
    document.querySelectorAll(".tab").forEach(function (t) {
      t.classList.toggle("on", t.dataset.tab === tab);
    });
    // 二级页收起底栏（手机惯例），返回靠左上角「‹」和手机返回键。
    document.body.dataset.sub = isSub ? "1" : "0";
    if (jumpBtn) jumpBtn.hidden = (view !== "chat") || stick;
    if (view === "chat") scrollEnd(false);
    // 任务页只在看着的时候刷：切过去拉一次，看着的时候每 5 秒再拉一次，
    // 切走就停（别让一个看不见的页一直打请求）。
    if (view === "tasks") { loadTasks(); startTaskTick(); }
    else stopTaskTick();
    // 产物页不自动刷：文件是落盘就有、不会自己长出来，每次下来都重拉一遍反而费流量。
    if (view === "products") loadArts();
    // 引擎页在二级页：进页才探一次（清单探活每条 1.5s 同步超时，跟着 /api/state
    // 刷会把换胶囊这个动作也拖慢）。#67 起顺手把显卡与模型一起读齐。
    if (view === "me-engine") loadEnginePage(true);
    // 「这台电脑」也进页才读（psutil + nvidia-smi 都在电脑侧跑，别跟着每次 state 刷）
    if (view === "me-host") loadHostPage(true);
    // 会话页进来先对一次快照（列表就在 /api/state 里，不另打一趟）
    if (view === "sessions") scheduleRefresh();
  }

  // ── 任务页：把 /api/auto 的快照摊成三段 ────────────────────
  // 状态名来自 core/autonomous/task.py（idle/planning/running/rework/awaiting/
  // checking/done/stopped/failed/blocked），这里只做中文对照，不猜新值。
  const T_STATE = {
    idle: "待开", planning: "出计划", running: "跑着", rework: "回炉",
    awaiting: "等你确认", checking: "验收中", done: "已通过",
    stopped: "已停", failed: "失败", blocked: "卡住",
  };
  const T_RUNNING = ["idle", "planning", "running", "rework", "checking"];
  let taskTick = 0;

  function agoText(ts) {
    const t = Number(ts) || 0;
    if (!t) return "";
    const d = Math.max(0, Math.floor(Date.now() / 1000 - t));
    if (d < 60) return "刚刚";
    if (d < 3600) return Math.floor(d / 60) + " 分钟前";
    if (d < 86400) return Math.floor(d / 3600) + " 小时前";
    return Math.floor(d / 86400) + " 天前";
  }

  function tCard(t, seg) {
    const card = el("div", "tcard" + (seg === "await" ? " wait" : ""));
    const top = el("div", "tcard-top");
    const name = el("div", "tcard-title");
    name.textContent = t.title || t.goal || "未命名任务";
    const st = el("span", "tstate " + seg);
    st.textContent = T_STATE[t.state] || t.state || "";
    top.appendChild(name);
    top.appendChild(st);
    card.appendChild(top);
    const meta = [];
    if (t.round) meta.push("第 " + t.round + " 轮");
    if (t.rework) meta.push("回炉 " + t.rework);
    if (t.updated) meta.push(agoText(t.updated));
    if (meta.length) {
      const s = el("div", "tmeta");
      s.textContent = meta.join(" · ");
      card.appendChild(s);
    }
    const bar = tActions(t, seg);
    if (bar) card.appendChild(bar);
    if (t.id) {
      card.dataset.id = t.id;
      card.classList.add("tap");
      card.addEventListener("click", function () { toggleTaskDetail(card, t.id); });
    }
    return card;
  }

  // ── 任务动作：跑着能停、等你确认能接受、停下的能续 ─────────
  // 手机上最常干的三件事就在这一排；点动作不能顺带把详情展开（stopPropagation）。
  const T_RESUMABLE = ["stopped", "failed", "blocked"];

  function tActions(t, seg) {
    const id = t.id || "";
    const acts = [];
    if (seg === "await") {
      // 判据空着就点不动（#61）：点了才报错等于把人往墙上撞，
      // 灰着并在按钮上写一句「先填判据」，比一个红 toast 有用。
      const has = (t.acceptance || []).length > 0;
      acts.push(["接受验收", "ok", "/api/auto/confirm", {}, "已接受", !has]);
      acts.push(["停下", "err", "/api/auto/stop", {}, "已让它停"]);
    } else if (seg === "run") {
      acts.push(["停下", "err", "/api/auto/stop", {}, "已让它停"]);
    } else if (id && T_RESUMABLE.indexOf(t.state) >= 0) {
      acts.push(["接着跑", "", "/api/auto/resume", { tid: id }, "又续上了"]);
    }
    if (!acts.length) return null;
    const bar = el("div", "tactions");
    acts.forEach(function (a) {
      const b = el("button", "tact" + (a[1] ? " " + a[1] : ""), a[0]);
      b.type = "button";
      if (a[5]) {
        b.disabled = true;
        b.title = "先填一条判据：点开这张卡，在「验收判据」里写一行";
        b.textContent = a[0] + "（先填判据）";
      }
      b.addEventListener("click", function (ev) {
        ev.stopPropagation();
        autoAct(b, a[2], a[3], a[4]);
      });
      bar.appendChild(b);
    });
    return bar;
  }

  async function autoAct(btn, url, body, okText) {
    btn.disabled = true;
    try {
      const r = await API.post(url, body);
      if (r && r.ok === false) throw new Error(r.error || "没成");
      toast(okText);
    } catch (e) {
      toast((e && e.message) || "没成");
    } finally {
      btn.disabled = false;
      loadTasks();
      scheduleRefresh();
    }
  }

  // ── 派活：一个框 + 一个按钮，走 /api/auto/start ────────────
  async function dispatchGoal() {
    const box = $("goalInput");
    const btn = $("goalBtn");
    const note = $("goalNote");
    if (!box || !btn) return;
    const goal = String(box.value || "").trim();
    if (!goal) { toast("先写一句想让它干成什么"); box.focus(); return; }
    btn.disabled = true;
    if (note) { note.hidden = false; note.textContent = "派出去了，等它出计划…"; }
    try {
      const r = await API.post("/api/auto/start", { goal: goal });
      if (!r || r.ok === false) throw new Error((r && r.error) || "没派出去");
      box.value = "";
      if (note) note.textContent = "已派出。它跑着的时候对话发不出去，等它收工，或者在这儿点「停下」";
      toast("派活了");
      loadTasks();
      scheduleRefresh();
    } catch (e) {
      if (note) note.textContent = (e && e.message) || "没派出去";
      toast((e && e.message) || "没派出去");
    } finally {
      btn.disabled = false;
    }
  }


  // 点开一条任务：列表里只有 meta，要落下的产物和验收判据得点进去看。
  // 详情接口走白名单，evidence（命令原文 + 本机路径）不下发。
  async function toggleTaskDetail(card, tid) {
    const old = card.querySelector(".tdetail");
    if (old) { old.remove(); return; }
    const box = el("div", "tdetail");
    box.textContent = "读取中…";
    card.appendChild(box);
    let d = null;
    try { d = await API.get("/api/auto/task?id=" + encodeURIComponent(tid)); }
    catch (e) { d = null; }
    box.innerHTML = "";
    if (!d || d.error) {
      box.textContent = "这条任务读不出来（可能已经被删了）";
      return;
    }
    if (d.goal) {
      const g = el("div", "tgoal");
      g.textContent = d.goal;
      box.appendChild(g);
    }
    if (d.acceptance_lines) {
      const a = el("div", "taccept");
      a.textContent = "验收：\n" + d.acceptance_lines;
      box.appendChild(a);
    } else if ((d.acceptance || []).length) {
      const a = el("div", "taccept");
      a.textContent = "验收：" + JSON.stringify(d.acceptance);
      box.appendChild(a);
    }
    // 等确认的这条：就地给填判据的口子（#61）。手机上原先只显示、不给填，
    // 空判据时点「接受验收」必然报错——那就是那条死路。
    if (d.state === "awaiting") box.appendChild(acceptEditor(d));
    const arts = d.artifacts || [];
    if (arts.length) artsInto(box, arts);
    else {
      const none = el("div", "tsec-none");
      none.textContent = "这条任务还没落产物";
      box.appendChild(none);
    }
  }

  // ── 等确认的那条：填判据的编辑框 ─────────────────────────────
  // 规则只有 core/autonomous/draft.py 那一份，这边只负责「把原文送去解析、
  // 把结果念给人听」，不在前端重写一遍正则（#61）。
  function acceptEditor(d) {
    const wrap = el("div", "taccept-edit");
    const h = el("div", "tsec-t");
    h.textContent = "验收判据 · 一行一条";
    wrap.appendChild(h);
    const hint = el("div", "taccept-hint");
    hint.textContent = "file: 相对路径 ／ cmd: 命令 ／ tests: 命令 | 期望字样 ／ "
      + "json: 文件 键 最小 最大";
    wrap.appendChild(hint);

    const box = el("textarea", "taccept-box");
    box.rows = 4;
    box.value = d.acceptance_lines || "";
    box.placeholder = "比如：\nfile: auto_pipeline/verify.py\ncmd: python verify.py";
    wrap.appendChild(box);

    const echo = el("div", "taccept-echo");
    wrap.appendChild(echo);

    const bar = el("div", "tactions");
    const check = el("button", "tact", "检查这几条");
    const go = el("button", "tact ok", "就这样跑");
    check.type = "button";
    go.type = "button";
    bar.appendChild(check);
    bar.appendChild(go);
    wrap.appendChild(bar);

    let last = null;      // 上一次解析结果：点「就这样跑」直接用，免得解析两遍
    let timer = 0;

    function say(got) {
      const n = got ? got.count : 0;
      const bad = (got && got.issues) || [];
      echo.textContent = n ? ("解析成 " + n + " 条") : "还没有解析出判据";
      if (bad.length) echo.textContent += "；" + bad.length + " 处要改：" + bad.join("；");
      echo.classList.toggle("bad", bad.length > 0);
    }

    async function parseNow() {
      const text = String(box.value || "");
      if (!text.trim()) { last = { count: 0, acceptance: [], issues: [] }; say(last); return last; }
      try {
        const r = await API.post("/api/auto/parse", { text: text });
        last = r && r.ok !== false ? r : { count: 0, acceptance: [], issues: [(r && r.error) || "解析失败"] };
      } catch (e) {
        last = { count: 0, acceptance: [], issues: [(e && e.message) || "解析失败"] };
      }
      say(last);
      return last;
    }

    box.addEventListener("input", function () {
      window.clearTimeout(timer);
      timer = window.setTimeout(parseNow, 350);
    });
    check.addEventListener("click", function (ev) {
      ev.stopPropagation();
      parseNow();
    });
    go.addEventListener("click", async function (ev) {
      ev.stopPropagation();
      go.disabled = true;
      try {
        const got = await parseNow();
        if (!got || !got.count) { toast("先填一条判据，再点这个"); return; }
        if ((got.issues || []).length) { toast("有几行要改，照提示改完再来"); return; }
        const r = await API.post("/api/auto/confirm", { acceptance: got.acceptance });
        if (r && r.ok === false) throw new Error(r.error || "没接受成");
        toast("接受验收，接着跑");
        loadTasks();
        scheduleRefresh();
      } catch (e) {
        toast((e && e.message) || "没接受成");
      } finally {
        go.disabled = false;
      }
    });

    if (!(d.acceptance || []).length) {
      echo.textContent = "这条任务还没判据，填一条再点「就这样跑」";
    } else {
      echo.textContent = "解析成 " + d.acceptance.length + " 条";
    }
    return wrap;
  }

  function tSection(title, items, seg) {
    const wrap = el("div", "tsec");
    const h = el("div", "tsec-t");
    h.textContent = title + (items.length ? " · " + items.length : "");
    wrap.appendChild(h);
    if (!items.length) {
      const none = el("div", "tsec-none");
      none.textContent = "空";
      wrap.appendChild(none);
    }
    items.forEach(function (t) { wrap.appendChild(tCard(t, seg)); });
    return wrap;
  }

  async function loadTasks() {
    const box = $("taskList");
    const empty = $("taskEmpty");
    if (!box) return;
    let snap = null;
    try { snap = await API.get("/api/auto"); } catch (e) { snap = null; }
    if (!snap) { if (empty) empty.hidden = false; return; }
    const cur = snap.current;
    const active = (snap.active || []).filter(function (t) {
      return !cur || t.id !== cur.id;
    });
    const recent = snap.recent || [];
    const running = active.filter(function (t) { return T_RUNNING.indexOf(t.state) >= 0; });
    const waiting = active.filter(function (t) { return t.state === "awaiting"; });
    box.innerHTML = "";
    if (cur) box.appendChild(tCard(cur, snap.waiting ? "await" : "run"));
    if (running.length) box.appendChild(tSection("跑着", running, "run"));
    if (waiting.length) box.appendChild(tSection("等你确认", waiting, "await"));
    if (recent.length) box.appendChild(tSection("结束", recent, "end"));
    if (empty) empty.hidden = !!(cur || active.length || recent.length);
    landTask();                      // 顶栏点过来的那条：画出来就展开它（#63 ③）
  }

  // ── 顶栏 → 任务卡：点「N 条任务等你确认」直接落到那条（#63 ③）──
  //
  // 只给个数字让人自己翻列表等于没修（顶栏改口径就是为了「一眼看见有人等你」）。
  // 落到哪条问服务端：awaiting 的那条就是它，列表页不另存一份。
  let jumpTask = "";

  function openTask(tid) {
    jumpTask = tid || "";
    showTab("tasks");                // showTab 里会 loadTasks()，画完由 landTask 收口
    landTask();
  }

  function landTask() {
    if (!jumpTask) return;
    const card = document.querySelector('.tcard[data-id="' + jumpTask + '"]');
    if (!card) return;               // 还没画出来：等下一次 tick 再落
    jumpTask = "";
    if (!card.querySelector(".tdetail")) card.click();
    card.scrollIntoView({ block: "nearest" });
  }

  // 顶栏那条点了：先去问「哪条在等」，再落到它。要哪条只问服务端
  // （current 在 awaiting 就是它，否则 active 里第一条 awaiting），前端不猜。
  async function jumpToAwaiting() {
    let snap = null;
    try { snap = await API.get("/api/auto"); } catch (e) { snap = null; }
    const cur = (snap && snap.current) || null;
    let tid = "";
    if (cur && cur.state === "awaiting") tid = cur.id || "";
    if (!tid) {
      const hit = ((snap && snap.active) || []).filter(function (t) {
        return t.state === "awaiting";
      })[0];
      tid = (hit && hit.id) || "";
    }
    openTask(tid);                   // 没 id 也去任务页，至少人能看到整片
  }

  function startTaskTick() {
    stopTaskTick();
    taskTick = window.setInterval(loadTasks, 5000);
  }

  function stopTaskTick() {
    if (taskTick) { window.clearInterval(taskTick); taskTick = 0; }
  }

  // ── 产物页：历史 ui.arts + 在跑任务的 artifacts 合并去重 ──────
  // 两处产物在后端都已经换成 {name, kind, size, file:<token>}，前端只认 file 走
  // /file/<tok>；绝对路径本来就下不来，这里也不用管。
  const A_IMG_RE = /\.(png|jpe?g|webp|gif|bmp)$/i;

  function isImgArt(a) {
    const k = String(a.kind || "").toLowerCase();
    if (k === "image" || k === "img") return true;
    return A_IMG_RE.test(String(a.name || ""));
  }

  function sizeText(n) {
    const b = Number(n) || 0;
    if (!b) return "";
    if (b < 1024) return b + " B";
    if (b < 1024 * 1024) return (b / 1024).toFixed(0) + " KB";
    return (b / 1024 / 1024).toFixed(1) + " MB";
  }

  async function loadArts() {
    const box = $("artList");
    const empty = $("artEmpty");
    if (!box) return;
    let st = null, snap = null;
    try {
      const r = await Promise.all([API.get("/api/state"), API.get("/api/auto")]);
      st = r[0]; snap = r[1];
    } catch (e) { return; }
    const list = [];
    const seen = {};
    function push(a) {
      if (!a || !a.file || seen[a.file]) return;
      seen[a.file] = 1;
      list.push(a);
    }
    // 在跑那条任务的产物排最前（还在动的先看见），历史按时间倒序。
    const cur = snap && snap.current;
    (cur && cur.artifacts || []).forEach(push);
    const hist = (st && st.history) || [];
    for (let i = hist.length - 1; i >= 0; i--) {
      const ui = hist[i] && hist[i].ui;
      if (ui && ui.arts) ui.arts.forEach(push);
    }
    box.innerHTML = "";
    if (empty) empty.hidden = !!list.length;
    if (!list.length) return;
    artsInto(box, list);
  }

  // 产物渲染：图走两列网格、其余走列表。产物页与任务详情共用这一份，别写两遍。
  function artsInto(box, list) {
    const imgs = list.filter(isImgArt);
    const files = list.filter(function (a) { return !isImgArt(a); });
    if (imgs.length) {
      const g = el("div", "agrid");
      imgs.forEach(function (a) {
        const cell = el("a", "acell");
        cell.href = "/file/" + encodeURIComponent(a.file);
        cell.target = "_blank";
        cell.rel = "noopener";
        const im = el("img");
        im.loading = "lazy";
        im.alt = a.name || "产物";
        im.src = "/file/" + encodeURIComponent(a.file);
        cell.appendChild(im);
        g.appendChild(cell);
      });
      box.appendChild(g);
    }
    if (files.length) {
      const w = el("div", "alist");
      files.forEach(function (a) {
        const row = el("a", "aitem");
        row.href = "/file/" + encodeURIComponent(a.file);
        row.target = "_blank";
        row.rel = "noopener";
        const nm = el("div", "aname");
        nm.textContent = a.name || "文件";
        row.appendChild(nm);
        const meta = [a.kind, sizeText(a.size)].filter(Boolean).join(" · ");
        if (meta) {
          const ms = el("div", "asize");
          ms.textContent = meta;
          row.appendChild(ms);
        }
        w.appendChild(row);
      });
      box.appendChild(w);
    }
  }

  // ── 态势带 ─────────────────────────────────────────────────
  // ── 会话：我的页一张卡，切会话 / 新开 / 找一条 ─────────────
  // 列表直接吃 /api/state 里的 sessions（老页是单独打 /api/sessions，这里省一趟）。
  // 没变化就不重画：状态每 300 ms 可能刷一次，点一半被重画会把手指弹开。
  let sessKey = "";
  let sessAll = [];            // 全量缓存：搜索/展开都在本地过滤，不占服务端往返
  let sessMore = false;        // 「看更多」点过没有
  let sessBody = { q: "", hits: [], index: true };   // 正文命中（#60）：一问一答，别每次重画都打一趟
  const SESS_FIRST = 12;       // 先给一屏；找不着再展开
  const SESS_MAX = 30;         // 展开后的上限；再多回桌面翻

  // 分组按本地日算：今天 0 点之后 = 今天，昨天 0 点之后 = 昨天，其余更早。
  function dayHead(ts) {
    if (!Number(ts)) return "更早";
    const t = new Date(Number(ts) * 1000);
    const now = new Date();
    const t0 = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
    if (t.getTime() >= t0) return "今天";
    if (t.getTime() >= t0 - 86400000) return "昨天";
    return "更早";
  }

  // 正文检索（#60）：以前只搜标题，翻正文得一个个点进去看。
  // 现在问服务端那条旁挂索引（FTS5，标准库自带），命中标「正文匹配」；
  // 索引不可用/搜不到就照实说没搜到，不拿相近标题凑数。
  let sessBodySeq = 0;
  async function searchBody(q) {
    const mySeq = ++sessBodySeq;
    let r = null;
    try {
      r = await API.get("/api/sessions/search?q=" + encodeURIComponent(q));
    } catch (e) { r = null; }
    if (mySeq !== sessBodySeq) return;          // 期间又敲了字：这次作废
    sessBody = {
      q: q,
      hits: (r && r.hits) || [],
      index: !!(r && r.index),
      why: (r && r.why) || "",
    };
    sessKey = "";
    paintSessions(null);
  }

  function paintBodyHits(box, q) {
    if (!q || sessBody.q !== q) return 0;
    const hits = sessBody.hits || [];
    if (!hits.length) {
      if (!sessBody.index) {
        const off = el("div", "card-s");
        off.textContent = "正文索引在这台机器上没开起来，只能搜标题";
        box.appendChild(off);
      }
      return 0;
    }
    const head = el("div", "sgroup");
    head.textContent = "正文里提到「" + q + "」（" + hits.length + " 条）";
    box.appendChild(head);
    hits.forEach(function (h) {
      const row = el("div", "srow bodyhit");
      const main = el("button", "srow-main");
      main.type = "button";
      const t = el("span", "srow-t");
      t.textContent = h.title || h.id;
      const tag = el("span", "srow-tag");
      tag.textContent = "正文匹配";
      t.appendChild(tag);
      const s = el("span", "srow-s");
      s.textContent = (h.snippet || "").slice(0, 80);
      main.appendChild(t);
      main.appendChild(s);
      main.addEventListener("click", function () { switchSession(h.id); });
      row.appendChild(main);
      box.appendChild(row);
    });
    return hits.length;
  }

  function paintSessions(list) {
    const box = $("sessList");
    if (!box) return;
    if (list) sessAll = list.filter(function (r) { return r && r.id; });
    const qEl = $("sessSearch");
    const q = (qEl && qEl.value ? qEl.value : "").trim().toLowerCase();
    const hit = q
      ? sessAll.filter(function (r) {
          return ((r.title || "") + " " + r.id).toLowerCase().indexOf(q) >= 0;
        })
      : sessAll;
    const cap = (q || sessMore) ? SESS_MAX : SESS_FIRST;
    const rows = hit.slice(0, cap);
    const bodySig = q && sessBody.q === q ? String((sessBody.hits || []).length) : "-";
    const key = sessAll.map(function (r) { return r.id; }).join(",") + "|"
              + histSession + "|" + q + "|" + (sessMore ? 1 : 0) + "|" + bodySig;
    if (key === sessKey && box.childElementCount) return;
    sessKey = key;
    box.innerHTML = "";
    if (!sessAll.length) {
      const none = el("div", "card-s");
      none.textContent = "还没有别的会话";
      box.appendChild(none);
      return;
    }
    const bodyN = paintBodyHits(box, q);
    if (!rows.length) {
      const miss = el("div", "card-s");
      miss.textContent = bodyN
        ? "标题里没有，但正文里有上面那几条"
        : (q ? "没搜到：标题和正文都没有「" + q + "」" : "没有会话");
      box.appendChild(miss);
      return;
    }
    let last = "";
    rows.forEach(function (r) {
      const g = dayHead(r.updated);
      if (g !== last) {
        const head = el("div", "sgroup");
        head.textContent = g;
        box.appendChild(head);
        last = g;
      }
      const on = r.id === histSession;
      const row = el("div", "srow" + (on ? " on" : ""));
      const main = el("button", "srow-main");
      main.type = "button";
      const t = el("span", "srow-t");
      t.textContent = r.title || r.id;
      const s = el("span", "srow-s");
      const bits = [];
      if (r.count) bits.push(r.count + " 句");
      if (r.updated) bits.push(agoText(r.updated));
      bits.push(on ? "正在聊" : "点一下切过去");
      s.textContent = bits.join(" · ");
      main.appendChild(t);
      main.appendChild(s);
      main.addEventListener("click", function () {
        if (on) { toast("就是这一条"); return; }
        switchSession(r.id);
      });
      row.appendChild(main);
      row.appendChild(delBtn(r));
      box.appendChild(row);
    });
    if (hit.length > rows.length) {
      const more = el("button", "sess-more");
      more.type = "button";
      more.textContent = "看更多（还有 " + (hit.length - rows.length) + " 条）";
      more.addEventListener("click", function () {
        sessMore = true;
        sessKey = "";
        paintSessions(null);
      });
      box.appendChild(more);
    } else if (!q && !sessMore && sessAll.length > rows.length) {
      const flea = el("div", "card-s");
      flea.textContent = "还有 " + (sessAll.length - rows.length) + " 条更早的";
      box.appendChild(flea);
    }
    if (sessMore && sessAll.length > SESS_MAX) {
      const over = el("div", "card-s");
      over.textContent = "一共 " + sessAll.length + " 条，手机上最多列 " + SESS_MAX
                       + " 条；更早的桌面上翻，或者搜标题";
      box.appendChild(over);
    }
  }

  async function switchSession(sid) {
    try {
      const r = await API.post("/api/session/load", { sid: sid });
      if (!r || r.ok === false) throw new Error((r && r.error) || "切不过去");
      histSession = (r.session && r.session.id) || sid;
      renderHistory(r.history);
      sessKey = "";
      paintSessions(r.sessions);
      setBusy(false);
      toast("切到「" + ((r.session && r.session.title) || "这条") + "」");
      showTab("chat");
    } catch (e) {
      toast((e && e.message) || "切不过去");
      // 这条可能在桌面上已经被删了，列表还是旧的：报完人话顺手重拉一遍，
      // 免得用户对着一具尸体反复点（老页 refreshSessions 的同一件事）
      refreshState();
    }
  }

  async function newSession() {
    try {
      const r = await API.post("/api/new-session", {});
      if (!r || r.ok === false) throw new Error((r && r.error) || "开不了");
      histSession = (r.session && r.session.id) || "";
      renderHistory(r.history);
      sessKey = "";
      paintSessions(r.sessions);
      setBusy(false);
      toast("新开了一条");
      showTab("chat");
    } catch (e) {
      toast((e && e.message) || "开不了");
    }
  }

  // ── 删一条会话（待修 #24）────────────────────────────────
  //
  // 手机上一直只能切不能删。删是不可逆的，所以照桌面右栏任务那套「同一颗钮点两次」
  // 来做：第一次变成红「删?」，三秒内再点一次才真删，走开就自己复位——
  // 比弹一个系统 confirm 强的地方是不挡屏，也不会误认成「这是浏览器在问」。
  function delBtn(r) {
    const b = el("button", "srow-del");
    b.type = "button";
    b.textContent = "×";
    b.title = "删掉这一条";
    let timer = 0;
    const reset = function () {
      b.dataset.armed = "";
      b.textContent = "×";
      b.classList.remove("armed");
      if (timer) { clearTimeout(timer); timer = 0; }
    };
    b.addEventListener("click", function (ev) {
      ev.stopPropagation();
      if (b.dataset.armed !== "1") {
        b.dataset.armed = "1";
        b.textContent = "删?";
        b.classList.add("armed");
        timer = setTimeout(reset, 3000);
        return;
      }
      reset();
      dropSession(r);
    });
    return b;
  }

  async function dropSession(r) {
    try {
      const res = await API.post("/api/session/delete", { sid: r.id });
      if (!res || res.ok === false) throw new Error((res && res.error) || "删不掉");
      sessKey = "";
      // 删的可能就是当前这条：服务端会当场换一条新的出来，所以整份状态重读最稳
      histSession = (res.session && res.session.id) || histSession;
      paintSessions(res.sessions);
      await refreshState();
      toast("删了「" + (r.title || "这条") + "」");
    } catch (e) {
      toast((e && e.message) || "删不掉");
    }
  }

  // ══ 引擎：起 / 停这台电脑上的启动器（S9-8a）═════════════
  //
  // 桌面「引擎与启动器」那页的口径在这里落一份：清单只来自配置里登记过的那几条
  // （服务端有白名单，前端传不了任意路径去执行），状态点跟顶栏那盏灯同一套判定。
  // 探活是每条 1.5s 的同步超时，所以只在进「我的」页时拉一次、另有「看状态」手动刷。
  const ENG_TEXT = {
    ok: "在线", loading: "正在加载", down: "没起",
    error: "应答不对", other: "跑的是别的档",
  };

  function engRow(it) {
    const st = it.state || "";
    const row = el("div", "eng");
    const h = el("div", "eng-h");
    h.appendChild(el("i", "edot " + (st || "idle")));
    const t = el("span", "eng-t");
    t.textContent = it.label || it.path || "未命名";
    const s = el("span", "eng-s");
    s.textContent = ENG_TEXT[st] || "看不出来";
    h.appendChild(t);
    h.appendChild(s);
    row.appendChild(h);
    // 明细行只在「它比状态点多说了一件事」时才有意义：在线那条后端 detail 也是
    // 「在线」，照着贴一遍就是同一句话说两遍（2027-01-02 在真机截图上看到的）。
    if (it.detail && it.detail !== (ENG_TEXT[st] || "")) {
      const dd = el("div", "eng-d");
      dd.textContent = it.detail;
      row.appendChild(dd);
    }
    const a = el("div", "eng-a");
    const cold = Number(it.cold) || 0;
    const fire = el("button", "send eng-btn");
    fire.type = "button";
    // 冷启要等几十秒，先把「大概多久」写给人，点完不至于以为卡死
    fire.textContent = cold > 0 ? "启动 · 约 " + Math.round(cold) + " 秒" : "启动";
    fire.disabled = st === "ok";
    fire.addEventListener("click", function () { launcherDo("fire", it, fire); });
    const shut = el("button", "send ghost eng-btn");
    shut.type = "button";
    shut.textContent = "关闭";
    // 不是「从这边起的」就不亮：桌面上手动开的那份，这边关不了，也不该看起来能关
    shut.disabled = !it.canClose;
    shut.addEventListener("click", function () { launcherDo("close", it, shut); });
    a.appendChild(fire);
    a.appendChild(shut);
    row.appendChild(a);
    return row;
  }

  function paintEngines(list) {
    const box = $("engList");
    if (!box) return;
    const rows = (list || []).filter(function (r) { return r && (r.path || r.label); });
    box.innerHTML = "";
    if (!rows.length) {
      const none = el("div", "card-s");
      none.textContent = "这台还没登记引擎。桌面上「引擎与启动器」加一条，这边跟着长。";
      box.appendChild(none);
      return;
    }
    rows.forEach(function (r) { box.appendChild(engRow(r)); });
  }

  // 起引擎是「真在本机执行一个程序」：点过就置灰，回执回来再按新状态重画，
  // 免得手抖连点两下起两份。
  async function launcherDo(what, it, btn) {
    if (btn) { btn.disabled = true; btn.dataset.keep = btn.textContent; }
    if (btn) btn.textContent = what === "fire" ? "起…" : "关…";
    try {
      const r = await API.post("/api/launcher/" + what, { path: it.path });
      if (r && r.ok === false) throw new Error(r.error || "没成");
      if (r && r.message) toast(r.message + (r.detail ? " · " + r.detail : ""));
      else if (r && r.detail) toast(r.detail);
    } catch (e) {
      toast((e && e.message) || "没成");
    }
    // 不管成没成，都按服务端真实状态重画一遍：这一条可能已经起了 / 已经关了
    // （起了/关了引擎，显存读数也跟着变，所以整页一起刷，不只刷清单）
    await loadEnginePage(true);
  }

  function bindEngines() {
    const btn = $("engFetch");
    if (btn) btn.addEventListener("click", function () { loadEnginePage(false); });
    const pr = $("engProbe");
    if (pr) pr.addEventListener("click", function () { engProbeModels(pr); });
  }

  // ── 这台电脑（#68）────────────────────────────────────────
  // 一级页那行写着「在线状态 · 内存 / 显卡 · 当前 provider」，点进来却只有一行
  // provider·model，等于空页。这里把 /api/engine 里的 host + gpu + 当前模型摊开。
  // 所有数都是电脑那侧现读；某个字段采不到（没 psutil、盘读不到）就少那一行，
  // 不补 0 —— 「0 线程」和「读不到」在界面上必须是两件事。
  function upText(sec) {
    const s = Number(sec) || 0;
    if (!s) return "";
    if (s >= 86400) return Math.floor(s / 86400) + " 天 " + Math.floor((s % 86400) / 3600) + " 小时";
    if (s >= 3600) return Math.floor(s / 3600) + " 小时 " + Math.floor((s % 3600) / 60) + " 分";
    return Math.max(Math.floor(s / 60), 1) + " 分";
  }

  function paintHost(h, cur) {
    const hn = $("hostNote");
    const hc = $("hostCalc");
    const hu = $("hostUsing");
    const hs = $("hostShell");
    if (!hn) return;
    const H = h || {};
    const up = upText(H.uptime);
    hn.textContent = [H.name || "这台电脑", H.os || "", up ? "已开机 " + up : ""]
      .filter(Boolean).join(" · ") || "读不到主机信息";

    const calc = [];
    if (H.cpu_cores) calc.push("CPU " + H.cpu_cores + " 线程");
    if (H.mem_total) calc.push("内存 " + gbb(H.mem_used) + " / " + gbb(H.mem_total) + "（" + H.mem_percent + "%）");
    if (H.disk_total) calc.push("磁盘 " + (H.disk_drive || "") + " 空 " + gbb(H.disk_free) + " / " + gbb(H.disk_total));
    hc.textContent = calc.length ? calc.join(" · ") : "这台没读到 CPU / 内存 / 磁盘";

    const c = cur || {};
    hu.textContent = (c.label || c.provider || "没配服务商")
      + " · " + (shortName(c.model) || "没配模型")
      + (c.base_url ? " · " + c.base_url : "");

    const sh = [];
    if (H.version) sh.push("版本 " + H.version);
    if (H.python) sh.push("Python " + H.python);
    if (H.work_dir) sh.push("工作目录 " + H.work_dir);
    hs.textContent = sh.length ? sh.join(" · ") : "读不到壳的信息";
  }

  async function loadHostPage(silent) {
    const btn = $("hostFetch");
    if (btn && !silent) { btn.disabled = true; btn.textContent = "读着呢…"; }
    try {
      const r = await API.get("/api/engine");
      paintHost(r && r.host, r || {});
      paintGpu((r && r.gpu) || null, "gpuBox2");
    } catch (e) {
      paintHost(null, null);
      paintGpu(null, "gpuBox2");
      toast((e && e.message) || "读不到这台电脑");
    }
    if (btn && !silent) { btn.disabled = false; btn.textContent = "看状态"; }
  }

  function bindHost() {
    const btn = $("hostFetch");
    if (btn) btn.addEventListener("click", function () { loadHostPage(false); });
  }

  // ── 显卡 / 模型（#67）──────────────────────────────────────
  //
  // 这一页原来只有启动器清单。补两块，都是「现读」：
  //   · 显卡：GET /api/engine 里的 gpu（电脑那侧跑 nvidia-smi）；
  //     问不到就回 null，这里写「问不到」，**不写 0** —— 0 和「不知道」必须分开。
  //   · 模型：配置里这家服务商的清单 + 当前那个；点一条走 /api/switch-model，
  //     与胶囊条那颗「模型」同一后端口径，不另造一条改配置的路。
  let engProbed = null;        // 探过服务端之后那份线上清单（不进配置、不落盘）

  function gb(mb) { return (Number(mb || 0) / 1024).toFixed(1) + " GB"; }
  function gbb(bytes) { return (Number(bytes || 0) / 1073741824).toFixed(1) + " GB"; }

  // 手机上不摆整条路径（#68）：llama.cpp 报的模型名就是 gguf 全路径，
  // `D:\Halm\models\incoming\…\xxx-00001-of-00002.gguf` 一行能把卡片顶掉两屏，
  // 而且真正有用的只有文件主名。**只改显示，不碰真名** —— 切模型还得用原名回传。
  function shortName(m) {
    const s = String(m || "");
    if (!s) return "";
    const cut = Math.max(s.lastIndexOf("\\"), s.lastIndexOf("/"));
    let base = cut >= 0 ? s.slice(cut + 1) : s;
    base = base.replace(/-?0*\d{3,5}-of-0*\d{3,5}(?=\.gguf$)/i, "").replace(/\.gguf$/i, "");
    if (base.length > 40) base = base.slice(0, 39) + "…";
    return base;
  }

  function paintGpu(g, boxId) {
    const box = $(boxId || "gpuBox");
    if (!box) return;
    box.innerHTML = "";
    if (!g) {
      const n = el("div", "card-s");
      n.textContent = "这台问不到显存（没独显、没装显卡驱动，或 nvidia-smi 不在 PATH 里）";
      box.appendChild(n);
      return;
    }
    const head = el("div", "gpu-head");
    head.appendChild(el("b", "", g.name || "显卡"));
    head.appendChild(el("i", g.percent >= 92 ? "hot" : "", g.percent + "%"));
    box.appendChild(head);
    const bar = el("div", "gpu-bar");
    const fill = el("span", g.percent >= 92 ? "hot" : "");
    // 只把「已用占总量」的比例画出来，不加估算、不画余量柱——两根柱子最容易骗人
    fill.style.width = Math.max(0, Math.min(100, Number(g.percent) || 0)) + "%";
    bar.appendChild(fill);
    box.appendChild(bar);
    const line = el("div", "card-s");
    line.textContent = "已用 " + gb(g.used_mb) + " / " + gb(g.total_mb)
      + " · 空着 " + gb(g.free_mb)
      + (g.temp ? " · " + g.temp + "°C" : "")
      + " · 卡在忙 " + (Number(g.load) || 0) + "%";
    box.appendChild(line);
  }

  function engModelRow(name, sub, on, pick, extra) {
    const row = el("div", "li" + (on ? " on" : ""));
    const tx = el("div", "tx");
    tx.appendChild(el("b", "", shortName(name)));
    if (sub) tx.appendChild(el("em", "", sub));
    row.appendChild(tx);
    if (extra) row.appendChild(el("span", "tag", extra));
    row.appendChild(el("span", "arw", on ? "在用" : "换"));
    if (pick && !on) {
      row.classList.add("tap");
      row.addEventListener("click", pick);
    }
    return row;
  }

  // 最后一次读到的引擎页状态：`换模型` 那一刻要靠它判断「这家是不是内置引擎」。
  // 内置引擎一个进程一档，请求里的 model 名它根本不认——不到这层就分不出
  // 「改了名」和「真换了档」，只能靠回读的服务端状态。
  let engCurObj = null;

  function paintEngModels(cur) {
    const box = $("engModelBox");
    if (!box) return;
    box.innerHTML = "";
    const c = cur || {};
    engCurObj = c;
    const head = el("div", "list-h");
    head.textContent = (c.label || c.provider || "这家") + " · 现在用 "
      + (shortName(c.model) || "没配");
    box.appendChild(head);
    const list = el("div", "list");
    const names = [];
    (c.models || []).forEach(function (m) {
      if (m && names.indexOf(m) < 0) names.push(m);
    });
    // 探过一次之后，线上有、本地没配的那些也列出来——它们同样能切，只是
    // 切完这一句才知道连不连得上，所以标一个「线上有」而不是藏起来。
    if (engProbed) {
      engProbed.forEach(function (m) { if (m && names.indexOf(m) < 0) names.push(m); });
    }
    if (!names.length) {
      box.appendChild(el("div", "card-s", "这家还没登记任何模型名；先探一下服务端"));
      return;
    }
    names.forEach(function (m) {
      const local = (c.models || []).indexOf(m) >= 0;
      const row = engModelRow(m, local ? "" : "线上有、本地清单里没配",
                              m === c.model, function () { engSwitchModel(m); },
                              m === c.model ? "" : "");
      list.appendChild(row);
    });
    box.appendChild(list);
    if (engProbed) {
      const n = el("div", "card-s");
      n.textContent = "刚探过：线上 " + engProbed.length + " 个（只换这份列表，不回写配置）";
      box.appendChild(n);
    }
  }

  async function engSwitchModel(name) {
    const e = engCurObj || {};
    // 内置引擎（Strata 一类）：换模型 = 关掉 → 按新档重起。要 40 秒起步，
    // 所以服务端只回「开始换了」，真正的结果是回读 switching/model 确认的。
    if (e.engine) {
      const eng = (e.engines || []).find(function (x) { return x.provider === e.provider; });
      try {
        const r = await API.post("/api/engine/tier",
          { model: name, path: eng ? eng.path : "" });
        toast((r && r.message) || "换档中…");
      } catch (err) {
        toast((err && err.message) || "没换成");
        await loadEnginePage(true);
        return;
      }
      // 每 4 秒回读一次，最多 2 分钟：等 switching 落回去（起成功或放弃）
      for (let i = 0; i < 30; i++) {
        await new Promise(function (ok) { setTimeout(ok, 4000); });
        await loadEnginePage(true);
        if (engCurObj && engCurObj.switching !== true) break;
      }
      const done = engCurObj && engCurObj.model === name;
      toast(done ? "已经是 " + shortName(name) : "没换过来，看下面那条引擎的状态");
      return;
    }
    try {
      await API.post("/api/switch-model", { model: name });
      toast("模型 · " + shortName(name) + "（下一句起）");
    } catch (e2) {
      // 跑着的时候后端会挡（409），把它原话给出去，不说成「没切成」了事
      toast((e2 && e2.message) || "没切成");
    }
    await loadEnginePage(true);
  }

  async function engProbeModels(btn) {
    if (btn) { btn.disabled = true; btn.textContent = "问着呢…"; }
    try {
      const r = await API.post("/api/models/probe", {});
      const names = (r && r.names) || [];
      if (!names.length) throw new Error("问不到清单：服务没起、地址少了 /v1、Key 不对");
      engProbed = names;
      toast("探到 " + names.length + " 个模型");
    } catch (e) {
      toast((e && e.message) || "问不到清单");
    }
    if (btn) { btn.disabled = false; btn.textContent = "探一下服务端"; }
    await loadEnginePage(true);
  }

  // 一次把这一页的三块都读齐：引擎清单仍走 /api/launchers（老口径、老测试认它），
  // 显卡与模型走 /api/engine。两趟都在局域网内，几十毫秒，不必合成一个请求。
  async function loadEnginePage(silent) {
    const btn = $("engFetch");
    if (btn && !silent) { btn.disabled = true; btn.textContent = "读着呢…"; }
    let g = null;
    let n = 0;
    let total = 0;
    try {
      const r = await API.get("/api/engine");
      g = (r && r.gpu) || null;
      total = ((r && r.engines) || []).length;
      paintGpu(g);
      paintEngModels(r || {});
    } catch (e) {
      paintGpu(null);
      paintEngModels(null);
    }
    try {
      const la = await API.get("/api/launchers");
      const list = (la && la.launchers) || [];
      paintEngines(list);
      n = list.filter(function (x) { return x.state === "ok"; }).length;
      if (!list.length) total = 0;
    } catch (e) {
      toast((e && e.message) || "读不到引擎清单");
    }
    if (!silent) {
      toast((g ? "显存 " + g.percent + "%" : "问不到显存")
            + " · 引擎在线 " + n + " / " + total);
    }
    if (btn && !silent) { btn.disabled = false; btn.textContent = "看状态"; }
  }

  function bindStrip() {
    const strip = $("strip");
    const body = $("stripBody");
    if (!strip || !body) return;
    strip.addEventListener("click", function () {
      const open = strip.getAttribute("aria-expanded") === "true";
      strip.setAttribute("aria-expanded", String(!open));
      body.hidden = open;
    });
    // 「N 条任务等你确认」自己可点，点它就直接落到那条任务卡（#63 ③），
    // 别再顺手把态势带折叠掉——那一个动作只想去看人等他干什么。
    const autoEl = $("stripAuto");
    if (autoEl) {
      const go = function (ev) {
        if (ev) { ev.preventDefault(); ev.stopPropagation(); }
        jumpToAwaiting();
      };
      autoEl.addEventListener("click", go);
      autoEl.addEventListener("keydown", function (ev) {
        if (ev.key === "Enter" || ev.key === " ") go(ev);
      });
    }
  }

  // ══ 胶囊条：思考 / 角色 / 模型（S9-7d）═══════════════════
  //
  // 桌面底栏那三颗的口径在这里落一份，但**档位集合、中文名都由后端给**
  // （`/api/state` 的 think_items / effort），手机不重抄一份对照表：
  // 后端 think.py 哪天加一档，这里跟着长，不会画成老五档。
  //
  // 三个动作都不改「已经在跑的那一轮」，只改下一句；所以回执里都写「下一句起」。
  // 服务商/模型在跑着的时候后端会挡（409），照着它的 error 原话弹给人。

  let chipCache = { settings: {}, personas: [], abilities: {}, tts: {} };
  const TIER_LABEL = { off: "关闭", auto: "自动", on: "开", low: "低", medium: "中", high: "高" };

  function tierShown(tier, effort) {
    const t = tier || "off";
    // 认 effort 的模型才有低/中/高；在老档位上选了「高」再切到三档模型，
    // 真实发生的是「开」——界面上就照实显示「开」，不假装还有个高。
    if (!effort && (t === "low" || t === "medium" || t === "high")) return "开";
    return TIER_LABEL[t] || t;
  }

  function personaName(key) {
    const list = chipCache.personas || [];
    for (let i = 0; i < list.length; i++) {
      if (list[i] && list[i].key === key) return list[i].name || key;
    }
    return key || "通用助理";
  }

  function paintChips(s) {
    const st = (s && s.settings) || {};
    chipCache = {
      settings: st,
      personas: (s && s.personas) || [],
      abilities: (s && s.abilities) || {},
      tts: (s && s.tts) || {},
    };
    const tv = $("chipThinkV");
    if (tv) {
      tv.textContent = "· " + tierShown(st.think, !!st.effort);
      const b = $("chipThink");
      if (b) b.classList.toggle("off", !st.think || st.think === "off");
    }
    const rv = $("chipRoleV");
    if (rv) {
      rv.textContent = "· " + personaName(st.persona);
      const b = $("chipRole");
      // 「无角色」那颗的 key 是 none：灰着，一眼看出这轮没挂协议
      if (b) b.classList.toggle("off", !st.persona || st.persona === "none");
    }
    const mv = $("chipModelV");
    if (mv) mv.textContent = "· " + (shortName(st.model) || "—");
    paintAbility();
  }

  // 能力那颗只报个数：全套名字排不进一颗胶囊，点开抽屉看清单。
  function paintAbility() {
    const a = chipCache.abilities || {};
    const n = (a.on || []).length;
    const v = $("chipAbilityV");
    if (v) v.textContent = n ? "· " + n : "· 无";
    const b = $("chipAbility");
    if (b) b.classList.toggle("off", !n);
    // 每次状态回来都顺手把朗读卡的能力说明刷一遍：本机能不能念是服务端答的，
    // 桌面那边装了/卸了 TTS 模型，这里不用重进页面就能看到新口径。
    paintReadCard();
  }

  // ── 底部抽屉 ─────────────────────────────────────────────
  // groups: [{ title?, items: [{ key, label, desc?, on?, pick?, toggle?, disabled? }] }]
  // 两种用法：
  //   · 默认（单选）——点一项就关抽屉、按 pick 落定（思考 / 角色 / 模型三颗）
  //   · opts.sticky（多选）——点一项不关，按 toggle 就地切换，底下那颗钮变「完成」
  function closeSheet() {
    const wrap = $("sheet");
    if (wrap) wrap.hidden = true;
  }

  function openSheet(title, groups, note, opts) {
    const wrap = $("sheet");
    const list = $("sheetList");
    if (!wrap || !list) return;
    const o = opts || {};
    const t = $("sheetTitle");
    if (t) t.textContent = title || "";
    const n = $("sheetNote");
    if (n) {
      n.textContent = note || "";
      n.hidden = !note;
    }
    const done = $("sheetCancel");
    if (done) done.textContent = o.sticky ? "完成" : "取消";
    list.innerHTML = "";
    (groups || []).forEach(function (g) {
      if (g.title) list.appendChild(el("div", "sheet-sec", g.title));
      (g.items || []).forEach(function (it) {
        const b = el("button", "sheet-item" + (it.on ? " on" : ""));
        b.type = "button";
        b.appendChild(el("span", "si-t", it.label || it.key || ""));
        if (it.desc) b.appendChild(el("span", "si-s", it.desc));
        if (it.disabled) {
          // 预留位（比如邮件）：摆出来让人知道有这一格，但点不动
          b.disabled = true;
        }
        b.addEventListener("click", function () {
          if (o.sticky && it.toggle) {
            it.toggle(it, b);
            return;
          }
          closeSheet();
          if (it.pick) it.pick(it);
        });
        list.appendChild(b);
      });
    });
    wrap.hidden = false;
  }

  async function chipThink(key) {
    try {
      await API.post("/api/thinking", { value: key });
      toast("思考 · " + (TIER_LABEL[key] || key) + "（下一句起）");
      await refreshState();
    } catch (e) {
      toast((e && e.message) || "这一档没改成");
    }
  }

  async function chipPersona(key) {
    try {
      const r = await API.post("/api/persona", { key: key });
      toast("角色 · " + ((r && r.name) || key) + "（下一句起）");
      if (r && r.busy) toast("这一轮已经开跑，改的是下一句用的协议");
      await refreshState();
    } catch (e) {
      toast((e && e.message) || "这一档没改成");
    }
  }

  async function chipModel(model) {
    try {
      await API.post("/api/switch-model", { model: model });
      toast("模型 · " + model);
      await refreshState();
    } catch (e) {
      toast((e && e.message) || "没切成");
    }
  }

  // ── 模型探活（#25）─────────────────────────────────────────
  // 光看服务端下发的清单，分不清「这家没配这个模型」和「模型压根没起」：两种都
  // 只表现为「选完发一句才知道连不上」。这里问一句 GET /models，把线上真有哪些
  // 捞回来，只换手机这份清单（`probed`），不落盘 —— 跟老页那颗「同步列表」一个口径。
  let probed = null;           // { names, merged, added } 活到下次换服务商 / 再探一次
  let probing = false;

  async function chipProvider(name) {
    try {
      await API.post("/api/switch-provider", { name: name });
      probed = null;            // 换了家，之前那份线上清单就不再是这家的了
      toast("服务商 · " + name);
      await refreshState();
    } catch (e) {
      toast((e && e.message) || "没切成");
    }
  }

  function openModelSheet() {
    const st = chipCache.settings || {};
    const provs = (st.providers || []).map(function (p) {
      return {
        key: p.name, label: p.label || p.name,
        desc: (shortName(p.model) || "没配") + (p.active ? " · 正在用" : ""),
        on: !!p.active,
        pick: function (x) { chipProvider(x.key); },
      };
    });
    const list = probed ? probed.merged : (st.models || []);
    const models = list.map(function (mm) {
      return {
        key: mm, label: shortName(mm), on: mm === st.model,
        pick: function (x) { chipModel(x.key); },
      };
    });
    const groups = [];
    if (provs.length > 1) groups.push({ title: "服务商", items: provs });
    groups.push({ title: "模型（" + (st.label || st.provider || "") + "）", items: models });
    groups.push({
      title: "换之前先确认",
      items: [{
        key: "probe", label: probing ? "正在问…" : "探一下服务端",
        desc: "问一句现在真有哪些模型；只换这份清单，不回写配置",
        disabled: probing,
        pick: function () { probeModels(); },
      }],
    });
    const note = probed
      ? "刚探过：线上 " + probed.names.length + " 个，本地多配的 " + (probed.merged.length - probed.names.length) + " 个也一起列着"
      : "改这里就是换后面每一句要算的脑子；跑着的时候换不了，等它说完。清单是服务端下发的，不确定在不在就「探一下」";
    openSheet("换模型", groups, note);
  }

  async function probeModels() {
    if (probing) return;
    probing = true;
    // 先把弹层重画一次，让那颗钮变成「正在问…」并按不动
    openModelSheet();
    try {
      const r = await API.post("/api/models/probe", {});
      const names = (r && r.names) || [];
      const merged = (r && r.merged) || names;
      if (!names.length) throw new Error("问不到清单");
      probed = { names: names, merged: merged, added: (r && r.added) || [] };
      toast("探到 " + names.length + " 个模型"
            + (probed.added.length ? "，本地没配的 " + probed.added.length + " 个" : ""));
    } catch (e) {
      toast((e && e.message) || "问不到清单：服务没起、地址少了 /v1、Key 不对");
    } finally {
      probing = false;
      openModelSheet();
    }
  }

  // 能力：一下按开/关一套。抽屉不关，按钮就地换成勾着的样子——
  // 多选还立刻落盘，是刻意的：半截退出去也不会出现「界面开着、实际没开」。
  async function toggleAbility(it, btn) {
    const want = !it.on;
    try {
      const r = await API.post("/api/abilities", { key: it.key, on: want });
      it.on = want;
      if (btn) btn.classList.toggle("on", want);
      if (r && r.on_list) {
        // 回执只带「现在开着哪几个」，清单不动；下一次 state 刷会把完整那份带回来
        chipCache.abilities = Object.assign({}, chipCache.abilities, { on: r.on_list });
        paintAbility();
      }
      toast((it.label || it.key) + (want ? " · 开" : " · 关") + "（下一句起）");
      await refreshState();
    } catch (e) {
      toast((e && e.message) || "这套没改成");
    }
  }

  function bindChips() {
    const t = $("chipThink");
    const r = $("chipRole");
    const m = $("chipModel");
    const mask = $("sheetMask");
    const cancel = $("sheetCancel");
    if (mask) mask.addEventListener("click", closeSheet);
    if (cancel) cancel.addEventListener("click", closeSheet);

    if (t) {
      t.addEventListener("click", function () {
        const st = chipCache.settings || {};
        const items = (st.think_items || []).map(function (it) {
          return {
            key: it.key, label: it.label, on: it.key === st.think,
            pick: function (x) { chipThink(x.key); },
          };
        });
        openSheet("思考用多少力", [{ items: items }],
          st.effort
            ? "越高想得越细，也越费额度；「自动」是不发这个字段、交给模型自己判断"
            : "这家模型只认开关：关闭 / 自动 / 开。认 reasoning_effort 的模型才多出低中高");
      });
    }

    if (r) {
      r.addEventListener("click", function () {
        const st = chipCache.settings || {};
        const items = (chipCache.personas || []).map(function (p) {
          return {
            key: p.key, label: p.name, desc: p.hint || "",
            on: p.key === st.persona,
            pick: function (x) { chipPersona(x.key); },
          };
        });
        openSheet("这一场按哪档干活", [{ items: items }],
          "只改干活的路数（改哪些文件、先验证还是先动手），不改模型、不改工具组");
      });
    }

    if (m) {
      m.addEventListener("click", function () { openModelSheet(); });
    }

    const ab = $("chipAbility");
    if (ab) {
      ab.addEventListener("click", function () {
        const a = chipCache.abilities || {};
        const all = a.items || [];
        const onList = a.on || [];
        const mk = function (list) {
          return list.map(function (it) {
            const ready = it.ready !== false;
            return {
              key: it.key, label: it.name, desc: it.hint || "",
              on: onList.indexOf(it.key) >= 0,
              disabled: !ready,
              // 预留位没有 toggle：openSheet 里它 disabled，点了也不进来；
              // 真点到了也只是不开，不会把一条空组塞进工具表。
              toggle: ready ? function (x, btn) { toggleAbility(x, btn); } : null,
            };
          });
        };
        const common = mk(all.filter(function (x) { return !x.more; }));
        const rare = mk(all.filter(function (x) { return x.more; }));
        const groups = [{ title: "常用", items: common }];
        if (rare.length) groups.push({ title: "不常用", items: rare });
        openSheet("给这一场开哪几套", groups,
          "开着的那几套，这一场就调得到里头的工具；关掉的调不到。改的是下一句，"
          + "已经在跑的这一轮不受影响。新开一场会照现在这份带过去。灰着那套是预留位，还没接。",
          { sticky: true });
      });
    }
  }

  function paintState(s) {
    const wait = Number(s && s.pending_count) || 0;
    // 自治任务等你确认判据：跟「待你批」是两件事，分开显示（#63）。
    // 这个数只认服务端给的 awaiting_count——前端不自己扫任务列表另算一套。
    const awaiting = Number(s && s.awaiting_count) || 0;
    const run = Number(s && s.running_count) || 0;
    const waitEl = $("stripWait");
    const autoEl = $("stripAuto");
    const runEl = $("stripRun");
    const pdot = $("pdot");
    if (waitEl) waitEl.textContent = wait + " 件待你批";
    if (autoEl) {
      autoEl.hidden = !awaiting;
      autoEl.textContent = awaiting ? awaiting + " 条任务等你确认" : "";
    }
    if (runEl) runEl.textContent = run + " 个在跑";
    // 「在跑」卡（#64）：以前这里一直是 HTML 里写死的「手上是空的」，顶栏却在说
    // 「1 个在跑」——两句真话凑一起就成了谎话。现在一律按服务端下发的 running
    // 明细画：各是谁、此刻在干什么；没有就照实说空着。
    const runList = $("runList");
    if (runList) {
      const live = Array.isArray(s && s.running) ? s.running : [];
      if (!live.length) {
        runList.textContent = "手上是空的";
      } else {
        runList.innerHTML = live.map(function (it) {
          const head = MD.esc(it.name || "在跑");
          const who = it.title ? " · " + MD.esc(it.title) : "";
          const now = it.note ? " · " + MD.esc(it.note) : "";
          return "<div style=\"padding:2px 0\"><b>" + head + "</b>" + who + now + "</div>";
        }).join("");
      }
    }
    if (pdot) pdot.classList.toggle("zero", !wait && !awaiting);
    const host = $("hostNote");
    if (host) {
      const s2 = (s && s.settings) || {};
      const bits = [];
      if (s2.provider) bits.push(s2.provider);
      if (s2.model) bits.push(shortName(s2.model));
      host.textContent = bits.length ? bits.join(" · ") : "还没读到";
    }
    paintSessions(s && s.sessions);
    // 关心三类活法的那三颗胶囊：跟 /api/state 一次下发的数据同源，不多打一趟
    paintChips(s);
    // 收尾一律以服务端为准（#65）：手是空的，页头就不许再挂着上一轮的「推理中」。
    // 手机切后台时系统会把 SSE 掐掉，回来补的事件可能整段丢了，前端自己记的
    // 「还在跑」就成了孤儿状态——顶栏一直写着推理中，人只能以为它不肯停。
    if (!s || !s.busy) {
      const live = Array.isArray(s && s.running) ? s.running : [];
      if (!run && !live.length && workText) {
        setWork("");
        curStep = 0;
        roundStart = 0;
        resyncNext = true;   // 顺手把这一轮漏掉的收尾（气泡/产物）补画回来
      }
    }
  }

  // ══ 对话流 ═══════════════════════════════════════════════

  let busy = false;
  let curStep = 0;          // 这一轮跑到第几步（顶栏与「正在用 X」共用）
  let roundStart = 0;
  let curMsg = null;
  let curBubble = null;
  let curRaw = "";
  let curReason = null;
  let curFlow = null;
  let lastUsage = null;
  let stick = true;
  let paintPending = false;
  let histSession = "";
  let resyncNext = false;   // 收尾被漏掉时，下一次刷新整段历史重画（#65）
  const carded = Object.create(null);      // call_id → 已经画过卡，防重复
  const seen = Object.create(null);        // seq → 处理过，防断线重连重放
  const seenOrder = [];

  function markSeen(seq) {
    if (!seq) return false;
    const k = String(seq);
    if (seen[k]) return true;
    seen[k] = 1;
    seenOrder.push(k);
    if (seenOrder.length > 3000) delete seen[seenOrder.shift()];
    return false;
  }

  function nearBottom() {
    if (!stage) return true;
    return stage.scrollHeight - stage.scrollTop - stage.clientHeight < 90;
  }
  function scrollEnd(force) {
    if (!stage) return;
    if (force || stick) stage.scrollTop = stage.scrollHeight;
    if (jumpBtn) jumpBtn.hidden = stick;
  }
  function bindScroll() {
    if (!stage) return;
    stage.addEventListener("scroll", function () {
      stick = nearBottom();
      if (jumpBtn) jumpBtn.hidden = stick || !isChat();
    });
  }
  function isChat() {
    const v = document.querySelector('.view[data-view="chat"]');
    return !!v && !v.hidden;
  }

  function showEmpty() {
    feed.innerHTML = '<div class="empty"><p class="empty-t">还没聊过</p>' +
      '<p class="empty-s">说一句话，电脑那边就开始干</p></div>';
  }
  function hideEmpty() {
    const e = feed.querySelector(".empty");
    if (e) e.remove();
  }

  function appendUser(text, imgs) {
    hideEmpty();
    const m = el("div", "msg me");
    const col = el("div", "msg-col");
    if (imgs && imgs.length) col.appendChild(imagesBox(imgs, true));
    if (text) {
      const b = el("div", "bubble");
      b.textContent = text;
      col.appendChild(b);
    }
    m.appendChild(col);
    feed.appendChild(m);
    scrollEnd(true);
  }

  function appendBot(text, arts, imgs) {
    hideEmpty();
    const m = el("div", "msg bot");
    const col = el("div", "msg-col");
    const b = el("div", "bubble");
    b.innerHTML = text ? MD.md(text) : "";
    col.appendChild(b);
    if (text) ttsButton(col);
    m.appendChild(col);
    feed.appendChild(m);
    if (imgs && imgs.length) feed.appendChild(imagesBox(imgs));
    (arts || []).forEach(artLinkInto(feed));
    scrollEnd(true);
  }

  // ══ 朗读（S9-8b）═══════════════════════════════════════
  //
  // 一段回复配一颗「听」，走 `POST /api/tts`（离线合成，几十字一两秒）拿回文件票，
  // 再按 `/file/<票>` 放。长段落按 TTS_MAX 截断：整篇念下来人要等，手机不该替人
  // 决定听多久——截了就明说一句。
  const TTS_MAX = 600;
  let ttsAudio = null;
  let ttsBtn = null;
  let sysNow = null;         // 系统朗读正在念的这一句（stopTTS 要能掐掉它）

  function stopTTS() {
    if (ttsAudio) {
      try { ttsAudio.pause(); } catch (e) { /* 已经没了就算了 */ }
      ttsAudio = null;
    }
    // 系统朗读是另一条通道（手机自己念），停的时候两边都要掐，不然「停」只停一半。
    if (window.speechSynthesis) {
      try { window.speechSynthesis.cancel(); } catch (e) { /* silent-ok: 没在念就算了 */ }
    }
    sysNow = null;
    ttsBtn = null;
    document.querySelectorAll(".listen").forEach(function (x) {
      x.textContent = "听";
      x.classList.remove("on");
      x.disabled = false;
    });
  }

  function ttsButton(col) {
    const b = el("button", "listen");
    b.type = "button";
    b.textContent = "听";
    b.addEventListener("click", function () { speak(col, b); });
    col.appendChild(b);
    return b;
  }

  // ── 朗读设置（#26）：语速 / 念法来源 / 自动朗读 ──────────────
  // 三件都存 localStorage：这是「这台手机怎么念」的偏好，不是内核配置，不该
  // 跟着账号走、也不该让手机去写桌面的 config.json（那面是高危不搬的）。
  const READ_KEY = "halm.read";

  function readCfg() {
    let o = {};
    try { o = JSON.parse(localStorage.getItem(READ_KEY) || "{}") || {}; }
    catch (e) { o = {}; }        // silent-ok: 存坏了就当没设过，别让朗读把整页卡住
    return {
      rate: (o.rate === "slow" || o.rate === "fast") ? o.rate : "normal",
      src: o.src === "sys" ? "sys" : "local",
      voice: (o.voice === 0 || o.voice) ? String(o.voice) : "",
      auto: !!o.auto,
    };
  }

  function setReadCfg(patch) {
    const next = Object.assign(readCfg(), patch || {});
    try { localStorage.setItem(READ_KEY, JSON.stringify(next)); }
    catch (e) { /* silent-ok: 无痕模式下写不进去，这一场里照样生效 */ }
    paintReadCard();
    return next;
  }

  // 系统朗读的中文音色：手机里一般有 1–2 个，多于一个才给人挑。
  function sysVoices() {
    if (!window.speechSynthesis) return [];
    const all = window.speechSynthesis.getVoices() || [];
    return all.filter(function (v) {
      return /^(zh|cmn)|Chinese|中文/i.test((v.lang || "") + " " + (v.name || ""));
    });
  }

  function paintReadCard() {
    const cfg = readCfg();
    const tts = chipCache.tts || {};
    const note = $("readNote");
    if (note) {
      // 本机合成能不能用由服务端答；系统朗读能不能用由这台手机答。两句都摆出来。
      const a = tts.ok ? ("本机：这台上能念，音色 " + (tts.speakers || 1) + " 种")
                       : ("本机：念不了 —— " + (tts.why || "没读到"));
      const b = window.speechSynthesis ? "手机：能念" : "手机：这台浏览器不支持系统朗读";
      note.textContent = a + "；" + b;
    }
    const srcSeg = $("readSrc");
    if (srcSeg) {
      srcSeg.querySelectorAll("button").forEach(function (x) {
        x.classList.toggle("on", x.dataset.src === cfg.src);
      });
    }
    const rateSeg = $("readRate");
    if (rateSeg) {
      rateSeg.querySelectorAll("button").forEach(function (x) {
        x.classList.toggle("on", x.dataset.rate === cfg.rate);
      });
    }
    const vSeg = $("readVoice");
    if (vSeg) {
      const vs = cfg.src === "sys" ? sysVoices() : [];
      const many = vs.length > 1;
      // 只有「手机系统」且真能挑出多个中文音色时才摆这一排；本机那边只有一个
      // 编号（不少模型就一种），摆出来是假选项。
      vSeg.hidden = !many;
      if (many && vSeg.childElementCount !== vs.length) {
        vSeg.innerHTML = "";
        vs.forEach(function (v) {
          const b = el("button", "", v.name || v.lang || "音色");
          b.dataset.voice = v.voiceURI || v.name || "";
          b.addEventListener("click", function () {
            setReadCfg({ voice: v.voiceURI || v.name || "", src: "sys" });
          });
          vSeg.appendChild(b);
        });
      }
      if (many) {
        vSeg.querySelectorAll("button").forEach(function (x) {
          x.classList.toggle("on", x.dataset.voice === cfg.voice);
        });
      }
    }
    const auto = $("readAuto");
    if (auto) {
      auto.textContent = "自动朗读：" + (cfg.auto ? "开" : "关");
      auto.classList.toggle("on", cfg.auto);
    }
  }

  function bindReadCard() {
    const srcSeg = $("readSrc");
    if (srcSeg) {
      srcSeg.querySelectorAll("button").forEach(function (x) {
        x.addEventListener("click", function () {
          if (x.dataset.src === "local" && (chipCache.tts || {}).ok === false) {
            toast("这台上念不了，" + ((chipCache.tts || {}).why || "先装 TTS 模型"));
            return;
          }
          if (x.dataset.src === "sys" && !window.speechSynthesis) {
            toast("这台浏览器不支持系统朗读，用本机合成");
            return;
          }
          setReadCfg({ src: x.dataset.src });
          toast(x.dataset.src === "sys" ? "朗读交给手机念" : "朗读交给这台电脑合成");
        });
      });
    }
    const rateSeg = $("readRate");
    if (rateSeg) {
      rateSeg.querySelectorAll("button").forEach(function (x) {
        x.addEventListener("click", function () { setReadCfg({ rate: x.dataset.rate }); });
      });
    }
    const auto = $("readAuto");
    if (auto) {
      auto.addEventListener("click", function () {
        const on = !readCfg().auto;
        setReadCfg({ auto: on });
        toast(on ? "新回复自动念（翻历史不念）" : "不再自动念");
      });
    }
    // 安卓上的音色是异步到的，第一次是空表；到了再重画一次。
    if (window.speechSynthesis && window.speechSynthesis.addEventListener) {
      window.speechSynthesis.addEventListener("voiceschanged", paintReadCard);
    }
    paintReadCard();
  }

  // 手机自己念：SysTTS。开口快、能连着读，代价是音色与断句由系统说了算。
  function sysSpeak(text, btn) {
    const cfg = readCfg();
    const u = new SpeechSynthesisUtterance(text);
    u.lang = "zh-CN";
    u.rate = cfg.rate === "slow" ? 0.85 : (cfg.rate === "fast" ? 1.15 : 1.0);
    const vs = sysVoices();
    const pick = vs.filter(function (v) {
      return (v.voiceURI || v.name || "") === cfg.voice;
    })[0] || vs[0];
    if (pick) u.voice = pick;
    sysNow = u;
    ttsBtn = btn;
    if (btn) {
      btn.disabled = false;
      btn.textContent = "停";
      btn.classList.add("on");
    }
    u.addEventListener("end", stopTTS);
    u.addEventListener("error", function () { stopTTS(); toast("这段手机念不出来"); });
    window.speechSynthesis.speak(u);
  }

  async function speak(col, btn) {
    const bubble = col.querySelector(".bubble");
    const text = bubble ? (bubble.innerText || bubble.textContent || "").trim() : "";
    if (!text) { toast("这段没字可念"); return; }
    // 同一条再点一次就是「停」，别的条点了就先停这一条
    if ((ttsAudio && ttsBtn === btn && !ttsAudio.paused) ||
        (sysNow && ttsBtn === btn && window.speechSynthesis.speaking)) {
      stopTTS(); return;
    }
    stopTTS();
    const cfg = readCfg();
    const cut = text.length > TTS_MAX;
    const body = cut ? text.slice(0, TTS_MAX) : text;
    if (cfg.src === "sys" && window.speechSynthesis) {
      sysSpeak(body, btn);
      if (cut) toast("只念了前 " + TTS_MAX + " 字");
      return;
    }
    btn.disabled = true;
    btn.textContent = "合成…";
    try {
      const r = await API.post("/api/tts", { text: body, rate: cfg.rate, voice: cfg.voice });
      const f = r && r.file;
      if (!f) throw new Error("没拿到音频");
      const a = new Audio("/file/" + encodeURIComponent(f));
      ttsAudio = a;
      ttsBtn = btn;
      btn.disabled = false;
      btn.textContent = "停";
      btn.classList.add("on");
      a.addEventListener("ended", stopTTS);
      a.addEventListener("error", function () { stopTTS(); toast("这段放不出来"); });
      await a.play();
      if (cut) toast("只念了前 " + TTS_MAX + " 字");
    } catch (e) {
      btn.disabled = false;
      btn.textContent = "听";
      toast((e && e.message) || "念不出来");
    }
  }

  function ensureRound() {
    if (curMsg) return;
    hideEmpty();
    curMsg = el("div", "msg bot");
    const col = el("div", "msg-col");
    curBubble = el("div", "bubble");
    col.appendChild(curBubble);
    curMsg.appendChild(col);
    feed.appendChild(curMsg);
    scrollEnd(true);
  }

  function schedulePaint() {
    if (paintPending) return;
    paintPending = true;
    requestAnimationFrame(function () {
      paintPending = false;
      if (!curBubble) return;
      curBubble.innerHTML = MD.md(curRaw);
      scrollEnd(false);
    });
  }

  function makeReason() {
    hideEmpty();
    const box = el("div", "reason");
    const head = el("button", "reason-head");
    head.innerHTML = '<span>思考 · <span class="reason-count">0</span> 字</span>' +
      '<span class="reason-caret">▸</span>';
    const body = el("div", "reason-body");
    head.addEventListener("click", function () { box.classList.toggle("open"); });
    box.appendChild(head);
    box.appendChild(body);
    feed.appendChild(box);
    scrollEnd(false);
    return { box: box, body: body, count: head.querySelector(".reason-count") };
  }

  function makeFlow() {
    hideEmpty();
    const box = el("div", "tool-flow");
    const head = el("button", "tf-head");
    const body = el("div", "tf-body");
    box.appendChild(head);
    box.appendChild(body);
    feed.appendChild(box);
    scrollEnd(true);
    const flow = { box: box, head: head, body: body, total: 0, ok: 0, fail: 0, running: 0 };
    head.addEventListener("click", function () { box.classList.toggle("open"); });
    refreshFlow(flow);
    return flow;
  }

  function refreshFlow(flow) {
    let st = "";
    if (flow.running > 0) st = ' · <span class="tf-run">进行中 ' + flow.running + "</span>";
    if (flow.fail > 0) st += ' · <span class="tf-fail">失败 ' + flow.fail + "</span>";
    else if (flow.ok > 0) st += " · 成功 " + flow.ok;
    flow.head.innerHTML = "🔧 <b>" + flow.total + " 个工具</b>" + st +
      ' <span class="caret">▸</span>';
  }

  function renderToolResult(ev, mount) {
    const box = el("div", "tr-result");
    const head = el("button", "tr-head");
    head.innerHTML = "<b>" + MD.esc(ev.name || "?") + "</b> · " +
      (ev.ok ? "成功" : "失败") + ' <span class="caret">▸</span>';
    const body = el("div", "tr-body");
    body.textContent = ev.output || "";
    head.addEventListener("click", function () { box.classList.toggle("open"); });
    box.appendChild(head);
    box.appendChild(body);
    (mount || feed).appendChild(box);
    scrollEnd(false);
  }

  // local=true 时传进来的是 blob:/data: 这种本地预览地址（刚选好还没发送的图），原样用；
  // 否则是服务端 file token，走 /file/。
  function imagesBox(toks, local) {
    const box = el("div", "images");
    toks.forEach(function (t) {
      const url = local ? t : "/file/" + encodeURIComponent(t);
      const a = el("a", "img-cell");
      a.href = url;
      a.target = "_blank";
      a.rel = "noopener noreferrer";
      const img = el("img");
      img.src = url;
      img.alt = "";
      img.addEventListener("error", function () {
        const cell = img.closest(".img-cell");
        if (cell) cell.remove();
      });
      a.appendChild(img);
      box.appendChild(a);
    });
    return box;
  }

  function artLinkInto(mount) {
    return function (art) {
      const nm = art.name || "产物";
      const a = el("a", "art-link");
      if (art.file) {
        a.href = "/file/" + encodeURIComponent(art.file);
        a.setAttribute("download", nm);
      }
      const kb = art.size ? " · " + Math.max(1, Math.round(Number(art.size) / 1024)) + " KB" : "";
      a.textContent = "📎 " + nm + kb;
      mount.appendChild(a);
    };
  }

  function addLine(cls, text) {
    hideEmpty();
    const n = el("div", "line" + (cls ? " " + cls : ""));
    n.textContent = text;
    feed.appendChild(n);
    scrollEnd(false);
    return n;
  }

  function cardQ() {
    hideEmpty();
    const box = el("div", "card q");
    feed.appendChild(box);
    scrollEnd(true);
    return box;
  }

  /* 一套按钮：点完就地置灰，别让人连点两次把同一件事批两遍。 */
  function actsInto(box, list) {
    const row = el("div", "acts");
    const btns = list.map(function (a) {
      const b = el("button", a.cls, a.text);
      b.addEventListener("click", function () {
        btns.forEach(function (x) { x.disabled = true; });
        box.style.opacity = ".6";
        a.run().catch(function (e) {
          toast((e && e.message) || "没发出去");
          btns.forEach(function (x) { x.disabled = false; });
          box.style.opacity = "";
        });
      });
      row.appendChild(b);
      return b;
    });
    box.appendChild(row);
    return row;
  }

  function renderApproval(ev) {
    const cid = String(ev.call_id || "");
    if (cid && carded[cid]) return;
    if (cid) carded[cid] = 1;
    const box = cardQ();
    const q = el("div", "q");
    q.innerHTML = "是否允许执行 <b>" + MD.esc(ev.name || "?") + "</b>？";
    box.appendChild(q);
    const raw = JSON.stringify(ev.args || {});
    box.appendChild(el("div", "hint", raw.length > 300 ? raw.slice(0, 300) + "…" : raw));
    actsInto(box, [
      { cls: "act primary", text: "允许", run: function () {
        return API.post("/api/approval", { call_id: cid, allow: true });
      } },
      { cls: "act danger", text: "拒绝", run: function () {
        return API.post("/api/approval", { call_id: cid, allow: false });
      } },
    ]);
  }

  function renderGrant(ev) {
    const cid = String(ev.call_id || "");
    if (cid && carded[cid]) return;
    if (cid) carded[cid] = 1;
    const box = cardQ();
    const q = el("div", "q");
    q.innerHTML = "目录授权 · " + (ev.action === "grant" ? "放行" : "移除") +
      " <b>" + MD.esc(ev.path || "") + "</b>";
    box.appendChild(q);
    actsInto(box, [
      { cls: "act primary", text: "允许", run: function () {
        return API.post("/api/grant", { call_id: cid, allow: true });
      } },
      { cls: "act danger", text: "拒绝", run: function () {
        return API.post("/api/grant", { call_id: cid, allow: false });
      } },
    ]);
  }

  function renderQuestion(ev) {
    const cid = String(ev.call_id || "");
    if (cid && carded[cid]) return;
    if (cid) carded[cid] = 1;
    const box = cardQ();
    const opts = ev.options || [];
    const multi = !!ev.multi;
    const picks = [];
    box.appendChild(el("div", "q", ev.question || "要你选一下"));
    const wrap = el("div", "opts");
    opts.forEach(function (o, i) {
      const label = typeof o === "string" ? o : (o.label || o.value || String(i));
      const desc = typeof o === "string" ? "" : (o.description || "");
      const b = el("button", "opt");
      b.innerHTML = "<span>" + MD.esc(label) + "</span>" +
        (desc ? "<small>" + MD.esc(desc) + "</small>" : "");
      b.addEventListener("click", function () {
        const at = picks.indexOf(i);
        if (multi) {
          if (at >= 0) { picks.splice(at, 1); b.classList.remove("on"); }
          else { picks.push(i); b.classList.add("on"); }
        } else {
          wrap.querySelectorAll(".opt").forEach(function (x) { x.classList.remove("on"); });
          b.classList.add("on");
          picks.length = 0;
          picks.push(i);
        }
      });
      wrap.appendChild(b);
    });
    box.appendChild(wrap);
    if (ev.hint) box.appendChild(el("div", "hint", ev.hint));
    actsInto(box, [
      { cls: "act primary", text: "提交", run: function () {
        const labels = picks.map(function (i) {
          const o = opts[i];
          return typeof o === "string" ? o : (o.label || o.value || String(i));
        });
        return API.post("/api/answer", { call_id: cid, picks: labels });
      } },
    ]);
  }

  function renderArtifact(ev) {
    artLinkInto(feed)({ name: ev.name, file: ev.file, size: ev.size });
  }
  function renderImages(toks) {
    if (!toks || !toks.length) return;
    hideEmpty();
    feed.appendChild(imagesBox(toks));
    scrollEnd(false);
  }

  function resetRound() {
    curRaw = "";
    curMsg = null;
    curBubble = null;
    curReason = null;
    curFlow = null;
    lastUsage = null;
    curStep = 0;
  }

  function setBusy(on) {
    const v = !!on;
    if (v === busy) {
      paintBtns();
      return;
    }
    busy = v;
    if (busy && !roundStart) roundStart = Date.now();
    if (!busy) { roundStart = 0; setWork(""); }
    paintBtns();
  }
  function paintBtns() {
    if (sendBtn) sendBtn.hidden = busy;
    if (stopBtn) stopBtn.hidden = !busy;
  }

  /* 一轮结束：给气泡底下补一行「多久 · 多少 tok」，然后清态。 */
  function finishRound(errText) {
    if (errText) addLine("err", errText);
    if (curMsg && curBubble && curRaw) {
      const metas = [];
      const secs = roundStart ? (Date.now() - roundStart) / 1000 : 0;
      if (secs > 0.4) metas.push(secs.toFixed(1) + "s");
      if (lastUsage) metas.push(lastUsage + " tok");
      if (metas.length) {
        const meta = el("div", "hint", metas.join(" · "));
        curMsg.querySelector(".msg-col").appendChild(meta);
      }
      curBubble.innerHTML = MD.md(curRaw);          // 收尾再画一次，别停在半截
      // 念的是这一轮正文（不是思考流、不是工具输出），所以按气泡里的字来
      const lb = ttsButton(curMsg.querySelector(".msg-col"));
      // 自动朗读（#26）：只在一轮真正说完时念一句新的，翻历史（renderHistory）
      // 不经过这儿，所以躺着翻旧账不会被念起来。移动到上面的、正在跑的都不念。
      if (readCfg().auto && lb && !errText) {
        // 等一帧让气泡布局落定再开口，否则系统朗读拿到的是半截文字
        requestAnimationFrame(function () { speak(curMsg.querySelector(".msg-col"), lb); });
      }
    }
    resetRound();
    setBusy(false);
    scrollEnd(false);
  }

  function handle(ev) {
    if (!ev || !ev.type) return;
    if (markSeen(ev.seq)) return;
    switch (ev.type) {
      case "status":
        if (ev.text) setWork(ev.text);
        break;
      case "step":
        // 步号照旧给，但别再写成「14/999」——999 是步数上限，不是任务进度，
        // 写成 x/y 会让人以为这辈子只跑到 1.4%（#64）。上限单独说清。
        if (ev.index) {
          curStep = Number(ev.index) || 0;
          setWork("第 " + ev.index + " 步" + (ev.of ? " · 上限 " + ev.of + " 步" : ""));
        }
        break;
      case "delta":
        if (!ev.text) break;
        ensureRound();
        curRaw += ev.text;
        schedulePaint();
        break;
      case "reasoning":
        if (!curReason) curReason = makeReason();
        curReason.body.textContent += ev.text || "";
        curReason.count.textContent = curReason.body.textContent.length;
        break;
      case "tool_call":
        if (!curFlow) curFlow = makeFlow();
        // 顶栏当场改成「第 7 步 · 正在用 search_web」——「在跑什么」这一问
        // 应当在这行字里就有答案，不必点开折叠的思考块（#64）。
        setWork((curStep ? "第 " + curStep + " 步 · " : "") + "正在用 " + (ev.name || "工具"));
        curFlow.total += 1;
        curFlow.running += 1;
        const call = el("div", "tool");
        call.innerHTML = "<b>" + MD.esc(ev.name || "?") + "</b> " +
          MD.esc(JSON.stringify(ev.args || {}));
        curFlow.body.appendChild(call);
        refreshFlow(curFlow);
        break;
      case "tool_result":
        if (!curFlow) curFlow = makeFlow();
        if (curFlow.running > 0) curFlow.running -= 1;
        if (ev.ok) curFlow.ok += 1; else curFlow.fail += 1;
        renderToolResult(ev, curFlow.body);
        refreshFlow(curFlow);
        break;
      case "progress":
        if (ev.total && ev.done != null) {
          const pct = Math.max(0, Math.min(100, Math.round(ev.done / ev.total * 100)));
          setWork((ev.name || "进行中") + " " + pct + "%");
        }
        break;
      case "usage":
        const u = ev.usage || {};
        const tot = (u.prompt_tokens || 0) + (u.completion_tokens || 0);
        lastUsage = tot || null;
        break;
      case "metrics":
        if (ev.tps) setWork(Number(ev.tps).toFixed(1) + " tok/s");
        break;
      case "context":
        break;
      case "plan":
      case "task_plan":
        if (Array.isArray(ev.steps) && ev.steps.length) {
          addLine("", "计划 " + ev.steps.length + " 步（任务页看细节）");
        }
        break;
      case "task_phase":
        if (ev.state) addLine("", "任务 · " + String(ev.state));
        break;
      case "acceptance":
      case "guard":
      case "task_done":
        addLine("", ev.type === "task_done" ? "任务结束：一条结果已落，去任务页看"
                                           : "任务页有新动静（S9-3 接）");
        break;
      case "question": renderQuestion(ev); break;
      case "approval": renderApproval(ev); break;
      case "grant": renderGrant(ev); break;
      case "deny":
        addLine("", "无人值守拒绝 · " + (ev.name || "") +
          (ev.detail || ev.what ? " · " + (ev.detail || ev.what) : ""));
        break;
      case "artifact": renderArtifact(ev); break;
      case "image": renderImages(ev.images); break;
      case "note": if (ev.text) addLine("", ev.text); break;
      case "error":
        finishRound(ev.message || "出错了");
        scheduleRefresh();
        break;
      case "done":
        finishRound("");
        scheduleRefresh();
        break;
      default: break;
    }
  }

  // ── 历史 ───────────────────────────────────────────────────
  function renderHistory(msgs) {
    feed.innerHTML = "";
    (msgs || []).forEach(function (m) {
      if (!m || typeof m !== "object") return;
      if (m.role === "user") appendUser(m.content || "", m.images);
      else if (m.role === "assistant") appendBot(m.content || "", (m.ui && m.ui.arts) || [], m.images);
      else if (m.role === "note") addLine("", m.content || "");
    });
    if (!feed.children.length) showEmpty();
    stick = true;
    scrollEnd(true);
  }

  // ── 状态 ───────────────────────────────────────────────────
  let refreshing = false;
  let refreshAgain = false;

  async function refreshState() {
    if (refreshing) { refreshAgain = true; return null; }
    refreshing = true;
    let got = null;
    try {
      const s = await API.get("/api/state");
      got = s;
      setConn("on", "已连接");
      paintState(s);
      const sid = (s.session && s.session.id) || "";
      // 上一轮收尾漏了（丢 done 事件）：把整段历史重画一遍，别让人只看到半截气泡（#65）。
      if (resyncNext) { resyncNext = false; histSession = ""; }
      if (sid !== histSession) {
        histSession = sid;
        renderHistory(s.history);
      }
      setBusy(s.busy);
    } catch (e) {
      setConn("err", (e && e.message) || "连不上");
    } finally {
      refreshing = false;
      if (refreshAgain) { refreshAgain = false; return refreshState(); }
    }
    return got;
  }

  // 事件一来就刷新，但别把电脑问爆：300ms 合并一次
  let bounce = 0;
  function scheduleRefresh() {
    clearTimeout(bounce);
    bounce = setTimeout(refreshState, 300);
  }

  // ── 发 / 停 ────────────────────────────────────────────────
  function autoGrow() {
    if (!input) return;
    input.style.height = "auto";
    input.style.height = Math.min(120, input.scrollHeight) + "px";
  }

  // 待发图片：口径照老页——先 createObjectURL 做本地预览（不占服务端往返），
  // 再单张 POST /api/attach 换 id；发送时只带 id 数组。
  let pendingImgs = [];
  const MAX_IMGS = 6;

  function readAsDataURL(f) {
    return new Promise(function (res) {
      const fr = new FileReader();
      fr.onload = function () { res(fr.result || ""); };
      fr.onerror = function () { res(""); };
      fr.readAsDataURL(f);
    });
  }

  function renderThumbs() {
    if (!thumbs) return;
    thumbs.innerHTML = "";
    thumbs.hidden = pendingImgs.length === 0;
    pendingImgs.forEach(function (im, i) {
      // 三态：传着 / 失败 / 好了。以前只有「好了」一种，其余两种情况界面一动不动，
      // 人在手机上只会看到「点了没反应」（2026-12-31 20:10 真机原话：「不知是失败了还是成功了」）。
      const t = el("div", "thumb" + (im.busy ? " busy" : "") + (im.err ? " err" : ""));
      if (im.busy) {
        const tip = el("span", "why");
        tip.textContent = "传…";
        t.appendChild(tip);
        t.title = "正在上传：" + (im.name || "");
      } else if (im.err) {
        const tip = el("span", "why");
        tip.textContent = im.err;
        t.appendChild(tip);
        t.title = (im.name || "") + "：" + im.err;
      } else {
        const img = document.createElement("img");
        img.src = im.url;
        img.alt = im.name || "待发图片";
        t.appendChild(img);
      }
      const rm = el("button", "rm");
      rm.type = "button";
      rm.title = "移除这张";
      rm.setAttribute("aria-label", "移除这张");
      rm.textContent = "×";
      rm.addEventListener("click", function () {
        URL.revokeObjectURL(im.url);
        pendingImgs.splice(i, 1);
        renderThumbs();
      });
      t.appendChild(rm);
      thumbs.appendChild(t);
    });
  }

  // 手机端只收图片：后缀白名单在 core/attach.MIME 之外多认 heic/heif——浏览器能解就
  // 转成 JPEG 再传（iPhone 直拍常是它），解不了就当场说清，别让它静默消失。
  const IMG_EXT = /\.(png|jpe?g|webp|gif|bmp|heic|heif)$/i;
  const PNG_EXT = /\.(png|gif|bmp)$/i;
  const MAX_ONE = 8 * 1024 * 1024;   // 与 server.py 的 MAX_ATTACH 对齐：单张 8 MB
  const MAX_SIDE = 2048;             // 长边上限：再大对模型没意义，只让上传变慢

  // 上传前把图规整一遍（2026-12-31 用户提的「png 清晰度最高」）：
  //   截图 / 图表（png gif bmp）**留 PNG 无损**——文字边缘和细线不该被再压一道；
  //   照片（jpg webp）留 JPEG q0.92，**不转 PNG**：一张 5 MB 的 JPG 转 PNG 能涨到
  //     30–40 MB，而清晰度一点也不会回来（JPG 里已经丢掉的细节变不回去），传得慢还占盘；
  //   HEIC 交给浏览器解成 JPEG。
  // 只有「长边超限」或「格式该换」才重画，其余原样发，一次画质都不多损失。
  function decodeImage(f) {
    return new Promise(function (res, rej) {
      const url = URL.createObjectURL(f);
      const img = new Image();
      img.onload = function () { res({ img: img, url: url }); };
      img.onerror = function () { URL.revokeObjectURL(url); rej(new Error("read")); };
      img.src = url;
    });
  }

  async function normalize(f) {
    const name = String(f.name || "");
    const wantPng = PNG_EXT.test(name) || !/\.(jpe?g|webp|heic|heif)$/i.test(name);
    let got;
    try {
      got = await decodeImage(f);
    } catch (e) {
      return { err: "这张读不出来" };
    }
    const img = got.img;
    const w = img.naturalWidth || img.width || 0;
    const h = img.naturalHeight || img.height || 0;
    const scale = (w && h) ? Math.min(1, MAX_SIDE / Math.max(w, h)) : 1;
    // 够小、够清晰、后缀本来就是这一类（png 留 png、照片留 jpg）——原样发，不重画
    const sameKind = wantPng ? /\.png$/i.test(name) : /\.jpe?g$/i.test(name);
    if (scale === 1 && f.size <= MAX_ONE && (sameKind || /\.gif$/i.test(name))) {
      URL.revokeObjectURL(got.url);
      return { blob: f, name: name };
    }
    const cv = document.createElement("canvas");
    cv.width = Math.max(1, Math.round(w * scale));
    cv.height = Math.max(1, Math.round(h * scale));
    const cx = cv.getContext("2d");
    if (!cx) {
      URL.revokeObjectURL(got.url);
      return { blob: f, name: name };
    }
    cx.drawImage(img, 0, 0, cv.width, cv.height);
    URL.revokeObjectURL(got.url);
    const type = wantPng ? "image/png" : "image/jpeg";
    const blob = await new Promise(function (res) {
      cv.toBlob(res, type, wantPng ? undefined : 0.92);
    });
    if (!blob) return { blob: f, name: name };
    const base = name.replace(/\.[^.]+$/, "") || "图片";
    return { blob: blob, name: base + (wantPng ? ".png" : ".jpg") };
  }

  async function pickFiles(files) {
    const list = Array.prototype.slice.call(files || []).slice(0, MAX_IMGS);
    if (!list.length) return;
    // 先把占位排出来：从相册读一张几 MB 的图要一两秒、再传上去还要几秒，
    // 这期间界面一动不动，人只会以为「点了没反应」。
    const slots = list.map(function (f) {
      const slot = { id: "", url: URL.createObjectURL(f), name: f.name, busy: true, err: "" };
      pendingImgs.push(slot);
      return slot;
    });
    renderThumbs();
    for (let i = 0; i < list.length; i++) {
      const f = list[i];
      const slot = slots[i];
      if (!IMG_EXT.test(f.name || "")) {
        URL.revokeObjectURL(slot.url);
        slot.url = "";
        slot.busy = false;
        slot.err = "不是图片";
        renderThumbs();
        continue;
      }
      const got = await normalize(f);
      if (got.err) {
        URL.revokeObjectURL(slot.url);
        slot.url = "";
        slot.busy = false;
        slot.err = got.err;
        renderThumbs();
        continue;
      }
      if (got.blob.size > MAX_ONE) {
        slot.busy = false;
        slot.err = Math.max(1, Math.round(got.blob.size / 1048576)) + "MB 太大";
        renderThumbs();
        continue;
      }
      const thumbUrl = URL.createObjectURL(got.blob);
      const data = String(await readAsDataURL(got.blob)).split(",")[1] || "";
      let id = "";
      let why = "";
      try {
        const r = await API.post("/api/attach", { files: [{ name: got.name, data: data }] });
        id = ((r && r.images) || [])[0] || "";
        // 服务端会逐张说清是格式不对、图坏了还是太大——照它的原话显，
        // 不要一律「没传上去」（那种话只告诉人失败了，没告诉人怎么办）。
        const bad = ((r && r.failed) || [])[0];
        if (!id && bad && bad.reason) why = bad.reason;
      } catch (e) {
        why = "没连上电脑";
      }
      slot.busy = false;
      slot.name = got.name;
      if (id) {
        slot.id = id;
        URL.revokeObjectURL(slot.url);
        slot.url = thumbUrl;   // 缩略图换成规整后那份：看到的就是真发出去的那张
      } else {
        URL.revokeObjectURL(thumbUrl);
        URL.revokeObjectURL(slot.url);
        slot.url = "";
        slot.err = why || "没传上去";
      }
      renderThumbs();
    }
  }

  async function send() {
    if (!input) return;
    const text = input.value.trim();
    // 只带已经换到 id 的那几张：还在传的、传失败的都不许混进消息里变成空票
    const ready = pendingImgs.filter(function (i) { return i.id; });
    const ids = ready.map(function (i) { return i.id; });
    const urls = ready.map(function (i) { return i.url; });
    if (!text && !ids.length) {
      toast(pendingImgs.some(function (i) { return i.busy; })
        ? "图还在传，等它一下" : "图没传上去，重选一张或者直接说话");
      return;
    }
    if (busy) { toast("上一轮还在跑，等它或者点「停下」"); return; }
    input.value = "";
    autoGrow();
    appendUser(text, urls);
    pendingImgs = [];
    renderThumbs();
    ensureRound();
    setBusy(true);
    try {
      await API.post("/api/chat", { text: text, images: ids });
    } catch (e) {
      finishRound((e && e.message) || "发不出去");
    }
  }

  async function stopNow() {
    try {
      await API.post("/api/stop", {});
      toast("已让它停");
    } catch (e) {
      toast((e && e.message) || "停不下来");
    }
    scheduleRefresh();
  }

  // ── 启动 ───────────────────────────────────────────────────
  async function boot() {
    applyTheme(themePref(), false);
    bindViewport();
    bindStrip();
    bindScroll();
    // 起始页：#/tasks、#/me/engine 这类直接落那一页（存书签、从别处点过来）；
    // 没有 hash 就落对话，并把地址补上，免得之后返回键没得退。
    const start = routePath() || "chat";
    if (!location.hash && history.replaceState) history.replaceState(null, "", "#/" + start);
    paintRoute(ROUTE_VIEW[start] ? start : "chat");

    MQ.addEventListener("change", function () {
      if (themePref() === "auto") applyTheme("auto", false);
    });

    document.querySelectorAll("[data-pref]").forEach(function (b) {
      b.addEventListener("click", function () {
        applyTheme(b.dataset.pref, true);
        toast("外观已切到「" + b.textContent.trim() + "」");
      });
    });

    document.querySelectorAll(".tab").forEach(function (t) {
      t.addEventListener("click", function () { go(t.dataset.tab); });
    });

    // 地址变了就重画：手机返回键 / 侧滑 / 直接改地址都走这一条（#66）。
    window.addEventListener("hashchange", function () { paintRoute(routePath() || "chat"); });

    // 列表里每一行、二级页返回、对话页「新对话」，一律在这里收口，
    // 不给每个页面各写一遍点击（写漏一处就有一行点不动）。
    document.addEventListener("click", function (e) {
      const hit = e.target.closest ? e.target.closest("[data-go],[data-back],[data-new]") : null;
      if (!hit) return;
      if (hit.dataset.back) {
        // 有得退就退（从二级页回一级页），没得退就落回本 tab 首页
        if (history.length > 1) history.back();
        else go(VIEW_TAB[ROUTE_VIEW[routePath()] || "chat"] || "chat");
        return;
      }
      if (hit.dataset.new) { go("chat"); newSession(); return; }
      if (hit.dataset.go) go(hit.dataset.go);
    });

    if (sendBtn) sendBtn.addEventListener("click", send);
    if (stopBtn) stopBtn.addEventListener("click", stopNow);
    if (jumpBtn) {
      jumpBtn.addEventListener("click", function () {
        stick = true;
        scrollEnd(true);
      });
    }
    if (input) input.addEventListener("input", autoGrow);
    const attach = $("attach");
    const fileInput = $("file");
    if (attach && fileInput) {
      attach.addEventListener("click", function () { fileInput.click(); });
      fileInput.addEventListener("change", function () {
        // 先**拷贝成数组**再清 value：`fileInput.files` 是活引用，安卓上清 value
        // 会把同一个 FileList 原地清空，先清后取就永远是一份空列表——
        // 表现就是「点了＋、选完图、什么也没发生」（2026-12-31 20:20 真机踩到）。
        const picked = Array.prototype.slice.call(fileInput.files || []);
        fileInput.value = "";   // 同一张再选一次也要能触发 change
        if (!picked.length) {
          toast("没选到图（这一下浏览器没给文件）");
          return;
        }
        pickFiles(picked);
      });
    }
    MD.bindCopy(feed, toast);

    const goalBtn = $("goalBtn");
    if (goalBtn) goalBtn.addEventListener("click", dispatchGoal);
    const newBtn = $("newSess");
    if (newBtn) newBtn.addEventListener("click", newSession);
    // 搜会话：纯本地过滤，敲一个字就重画，不回服务端。
    const qEl = $("sessSearch");
    if (qEl) {
      let bodyTimer = 0;
      qEl.addEventListener("input", function () {
        sessKey = "";
        paintSessions(null);
        // 正文检索（#60）：停手 300ms 再问一次，别每敲一个字就一趟；
        // 一个字不搜（中文一个字召回太宽，噪声比信号多）。
        const q = (qEl.value || "").trim();
        window.clearTimeout(bodyTimer);
        if (q.length < 2) {
          sessBody = { q: "", hits: [], index: true };
          sessKey = "";
          paintSessions(null);
          return;
        }
        bodyTimer = window.setTimeout(function () { searchBody(q); }, 300);
      });
    }
    bindChips();
    bindEngines();
    bindHost();
    bindReadCard();

    const s = await refreshState();
    const since = (s && s.seq) || 0;
    API.sse(handle, function (alive) {
      if (alive) { setConn("on", "已连接"); scheduleRefresh(); }
      // 断线也要问一次 state（#65）：流断了不代表活没干完，靠快照对上有无在跑，
      // 免得页头停在最后一个事件上，人在那边干等一个已经结束的任务。
      else { setConn("err", "重连中…"); scheduleRefresh(); }
    }, { since: since });

    // 手机切回前台：系统可能已经把 SSE 挂了，回来先对一次快照（#65）。
    // 这一步很便宜，却能消掉最常见的那句抱怨——「跑完了怎么还显示推理中」。
    document.addEventListener("visibilitychange", function () {
      if (document.hidden) return;
      setConn("on", "已连接");
      scheduleRefresh();
    });
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", boot);
  } else {
    boot();
  }
})();
