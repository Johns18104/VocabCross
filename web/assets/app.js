/* 观词渡 VocabCross —— 本地优先的单页应用 */
(() => {
  "use strict";

  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => [...r.querySelectorAll(s)];
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const today = () => new Date().toISOString().slice(0, 10);
  const now = () => Date.now();

  /* ---------------- 存储 ---------------- */
  const KEY = "er.";
  const load = (k, d) => {
    try { const v = localStorage.getItem(KEY + k); return v ? JSON.parse(v) : d; } catch (e) { return d; }
  };
  const save = (k, v) => localStorage.setItem(KEY + k, JSON.stringify(v));

  const PRESET = {
    cet6: { 科技: 30, 科学: 20, 社会: 25, 经济: 15, 环境: 5, 健康: 5 },
    ielts: { 科技: 15, 科学: 30, 社会: 20, 经济: 10, 环境: 15, 健康: 10 },
  };

  const defaultSettings = () => ({
    purpose: "cet6", level: "B2", minutes: 10,
    weights: { ...PRESET.cet6 },
    fs: 19, lh: 1.95, theme: "auto", vhit: true, examOnly: false, rdw: "wide",
  });

  let S = Object.assign(defaultSettings(), load("settings", {}));
  let DB = { articles: [], links: [] };
  let VOCAB = load("vocab", {});        // lemma -> entry
  let HL = load("hl", {});              // articleId -> [{p,s,e,c,note,ts}]
  let CARDS = load("cards", []);
  let LOG = load("log", {});            // date -> {words,ms,arts,new}
  let READ = load("read", []);          // [articleId]
  let SAVED = load("saved", []);        // 收藏 / 稍后读 [{id,title,topic,cefr,words,ts}]
  let POS = load("pos", {});            // 读到哪儿 {articleId:{p,y,ts}}
  let scrollHandler = null;             // 阅读进度监听，切页时要摘掉
  let seen = load("seen", {});          // 查词次数统计 {date:{n,words}}
  let DICT = null, dictLoading = null;

  /* ---------------- 本地数据包 ----------------
     双击 index.html（file://）时，浏览器不允许 fetch 同目录的数据文件，词典、正文、
     题库一个都读不到。而 <script> 不受这个限制，所以 tools/make_local.py 把库打成
     web/data/local.js。只在 file:// 下加载，走 http 时根本不会去请求这个 4.8MB 的文件。 */
  let VCLOCAL = null;
  const localReady = (() => {
    if (location.protocol !== "file:") return Promise.resolve(null);
    return new Promise((res) => {
      const s = document.createElement("script");
      s.src = "data/local.js";
      s.onload = () => { VCLOCAL = window.__VC_LOCAL || null; res(VCLOCAL); };
      s.onerror = () => res(null);
      document.head.appendChild(s);
    });
  })();
  const localFile = (rel) => {
    const k = String(rel).split("?")[0];
    return VCLOCAL && VCLOCAL.files && VCLOCAL.files[k] ? VCLOCAL.files[k] : null;
  };

  const persistTimer = {};
  const push = (k, v) => { clearTimeout(persistTimer[k]); persistTimer[k] = setTimeout(() => save(k, v), 180); };

  /* ---------------- 词典 ---------------- */
  function loadDict() {
    if (DICT) return Promise.resolve(DICT);
    if (dictLoading) return dictLoading;
    dictLoading = localReady
      .then((L) => (L && L.files && L.files["data/dict.json"]) || fetch("data/dict.json").then((r) => r.json()))
      .then((d) => { DICT = d; return d; })
      .catch(() => { DICT = {}; return DICT; });
    return dictLoading;
  }
  const SUF = [["ies", "y"], ["ves", "f"], ["iest", "y"], ["ier", "y"], ["es", ""], ["s", ""],
               ["ied", "y"], ["ed", ""], ["ed", "e"], ["ing", ""], ["ing", "e"], ["ly", ""],
               ["er", ""], ["er", "e"], ["est", ""], ["est", "e"]];
  function lemma(w) {
    if (!DICT) return w.toLowerCase();
    const lw = w.toLowerCase();
    if (DICT[lw]) return lw;
    for (const [a, b] of SUF) {
      if (lw.endsWith(a) && lw.length - a.length >= 3) {
        let c = lw.slice(0, lw.length - a.length) + b;
        if (DICT[c]) return c;
        if (c.length > 3 && c[c.length - 1] === c[c.length - 2] && DICT[c.slice(0, -1)]) return c.slice(0, -1);
      }
    }
    return lw;
  }
  function lookup(w) {
    if (!DICT) return null;
    const l = lemma(w);
    const e = DICT[l];
    if (!e) return null;
    return { word: l, phon: e[0], trans: e[1], tags: e[2] ? e[2].split(" ").filter(Boolean) : [], frq: e[3] };
  }
  const tagLabel = { zk: "中考", gk: "高考", cet4: "四级", cet6: "六级", ky: "考研", ielts: "雅思", toefl: "托福", gre: "GRE" };

  /* ---------------- 数据 ----------------
     文章库由 GitHub Actions 每天抓取后提交到 Johns18104/VocabCross。
     两条链路同时发，谁先回用谁：
       · jsDelivr（gcore 节点）——境内实测 120KB/s，快
       · api.github.com——境内只有 20–40KB/s，但一定拿得到最新提交
     都挂了再退到页面同目录的 data/ 副本（file:// 直接打开时就靠它）。
     push 之后 workflow 会 purge 一次 jsDelivr，CDN 不会停在昨天的旧库上。
     库分两层：index.json（元数据，约 90KB，首页只靠它渲染）+ data/s/N.json
     （正文分片，每片 90KB 左右——这个尺寸是照「打开一篇要等多久」定的）。 */
  const REPO = "https://api.github.com/repos/Johns18104/VocabCross/contents/";
  const MIRROR = ["https://gcore.jsdelivr.net/gh/Johns18104/VocabCross@main/",
                  "https://fastly.jsdelivr.net/gh/Johns18104/VocabCross@main/"];
  /* 第三条路：raw.githubusercontent.com。没有匿名限额（api.github.com 是每 IP 每小时 60 次，
     在共享出口的网络上很容易撞满），也带 CORS；国内不少网络连不通，所以只当备胎。 */
  const RAW = "https://raw.githubusercontent.com/Johns18104/VocabCross/main/";
  /* 第四条路，也是自建云端之后的首选：页面和数据同一个域。
     只要页面不是从 GitHub/jsDelivr 那几处拿的，就说明它跑在自己的服务器上
     （云端或本地 http 预览），此时 data/ 就在旁边，没有跨域、没有限额、没有 CDN 缓存。 */
  const SELF = location.protocol.startsWith("http") &&
               !/(^|\.)(github\.io|jsdelivr\.net|githubusercontent\.com)$/.test(location.hostname);
  // 分片重新划分过一次（350KB → 96KB），同名文件里装的已经不是同一批文章，
  // 旧的 localStorage 缓存必须作废，否则会拿着 s/0.json 的旧内容找不到 id。
  const DB_CACHE = "vc_idx2";
  const SHARD_CACHE = "vc_sh2_";
  const shardMem = {};

  function b64utf8(b64) {
    const bin = atob(String(b64).replace(/\s/g, ""));
    const bytes = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
    return new TextDecoder("utf-8").decode(bytes);
  }

  /* 带超时的取文本：链路卡住时不能一直等，得让另一条顶上来 */
  function timed(url, ms, opt) {
    const ctl = new AbortController();
    const timer = setTimeout(() => ctl.abort(), ms);
    return fetch(url, Object.assign({ signal: ctl.signal }, opt || {}))
      .then((r) => (r.ok ? r.text() : Promise.reject(new Error("HTTP " + r.status))))
      .finally(() => clearTimeout(timer));
  }

  function asJSON(txt) {
    try { return JSON.parse(txt); } catch (e) { throw new Error("not json"); }
  }

  function viaApi(path, ms) {
    const bust = path + "?t=" + Math.floor(Date.now() / 3e5);
    return timed(REPO + bust, ms, { headers: { Accept: "application/vnd.github+json" } })
      .then((txt) => {
        const j = JSON.parse(txt);
        if (!j.content) throw new Error("empty");
        return JSON.parse(b64utf8(j.content));
      });
  }

  function viaRaw(path, ms) {
    return timed(RAW + path + "?r=" + Math.floor(Date.now() / 6e5), ms).then(asJSON);
  }

  async function getJSON(rel, cacheKey) {
    const path = rel.split("?")[0];
    const keep = (d) => {
      if (cacheKey && d) { try { localStorage.setItem(cacheKey, JSON.stringify(d)); } catch (e) {} }
      return d;
    };
    // file:// 打开时走本地数据包：一次拿全，不发请求（也发不出去）
    await localReady;
    const local = localFile(path);
    if (local) return keep(local);
    /* 自建云端：数据就在同一个域里，直接拿。不走下面那几条跨域链路——
       它们的意义是「绕开国内访问 GitHub 的困难」，而同源没有这个问题。 */
    if (SELF) {
      try { return keep(await timed(path, 15000).then(asJSON)); } catch (e) {}
    }
    // 第一轮：CDN 与 API 同时发，先到先用。API 慢但一定有，CDN 快但可能还没同步。
    try {
      return keep(await Promise.any([timed(MIRROR[0] + path, 9000).then(asJSON), viaApi(path, 20000)]));
    } catch (e) {}
    // 第二轮：备用 CDN 节点 → raw.githubusercontent → 页面同目录的副本（离线也能读）
    for (const fn of [() => timed(MIRROR[1] + path, 9000).then(asJSON),
                      () => viaRaw(path, 12000),
                      () => timed(path + "?v=" + Date.now(), 15000).then(asJSON)]) {
      try { return keep(await fn()); } catch (e) {}
    }
    return null;
  }

  /* 索引只有一个文件、路径固定，CDN 却可能还停在上一次的内容——而分片路径就写在
     索引里，拿到旧索引就会去请求已经不存在的旧分片（404）。所以索引不能「谁先到用谁」：
     先让 CDN 那份把页面画出来，再等 API 那份（权威）校准。分片走版本目录，
     内容不会变，谁先到都无所谓。 */
  const shardPaths = (d) => (d && d.shards ? d.shards.map((s) => s.file).join("|") : "");

  function applyIndex(d) {
    if (!d || !d.articles || !d.articles.length) return false;
    const before = shardPaths(DB);
    const prev = DB.articles.length ? new Map(DB.articles.map((a) => [a.id, a])) : null;
    DB = d;
    if (before && before !== shardPaths(d)) {
      Object.keys(shardMem).forEach((k) => delete shardMem[k]);
      d.articles.forEach((a) => { a._tried = false; a._apiTried = false; });
      dropShardCaches();
    }
    /* 索引被校准（CDN 旧版 → API 权威版）时，DB 里的文章对象全是重新建的，正文就丢了——
       原来会因此再去请求一次分片，运气不好就落到「正文没取到」。已经拉到手的正文按 id
       搬过去，换索引不动正在读的这一篇。 */
    if (prev) d.articles.forEach((a) => { const o = prev.get(a.id); if (o && o.body) a.body = o.body; });
    return true;
  }

  async function loadIndex() {
    try { applyIndex(JSON.parse(localStorage.getItem(DB_CACHE) || "null")); } catch (e) {}

    /* file:// 打开时用本地包里的索引直接画：它和同目录那几个 JSON 是同一版，路径一定对得上。
       CDN 那份反而可能更旧，不能拿它盖掉（这正是「正文闪一下又没了」的上游原因）。
       本地包在的时候也不去问 CDN 了，只问 API/raw，有更新的才换。 */
    await localReady;
    const seed = VCLOCAL && VCLOCAL.idx;
    if (seed && applyIndex(seed)) route();

    /* 自建云端：索引就在同源，拿到就是权威版，不用再等 API 校准、也不用担心 CDN 停在旧版。
       拿不到（服务刚被回收、冷启动中）才退到下面那三路。 */
    if (SELF) {
      try {
        const s = await timed("data/index.json", 20000).then(asJSON);
        if (applyIndex(s)) {
          try { localStorage.setItem(DB_CACHE, JSON.stringify(s)); } catch (e) {}
          route();
          return;
        }
      } catch (e) {}
    }

    const paint = seed ? null : timed(MIRROR[0] + "data/index.json", 9000).then(asJSON).then((d) => ({ src: "cdn", d })).catch(() => null);
    const auth = viaApi("data/index.json", 20000).then((d) => ({ src: "api", d })).catch(() => null);
    const raw = viaRaw("data/index.json", 12000).then((d) => ({ src: "raw", d })).catch(() => null);
    const ok = (p) => p.then((v) => { if (!v) throw new Error("none"); return v; });

    /* 谁先到用谁，但要记住是谁：分片路径就写在索引里，而 jsDelivr 的旧副本可能停在一周前，
       拿它去请求分片必然 404（而且要把三条链路的超时全等完）。API 那份是权威的，
       它先到就直接用它、不再校准——实测境内它常常比 CDN 还快。 */
    let first = null;
    if (!seed) {
      try { first = await Promise.any([ok(paint), ok(auth), ok(raw)]); } catch (e) {}
      if (first && applyIndex(first.d)) route();
      if (first && first.src !== "cdn") {
        try { localStorage.setItem(DB_CACHE, JSON.stringify(first.d)); } catch (e) {}
        return;
      }
    }

    const good = await (seed ? auth.then((v) => v || raw) : auth);
    if (good && shardPaths(good.d)) {
      const changed = seed ? shardPaths(good.d) !== shardPaths(seed) : (first ? shardPaths(good.d) !== shardPaths(first.d) : false);
      if (applyIndex(good.d) && changed) route();   // 分片路径变了才重画，否则不打扰阅读
      try { localStorage.setItem(DB_CACHE, JSON.stringify(good.d)); } catch (e) {}
    } else if (!DB.articles.length) {
      /* CDN 与 API 都不通（断网、被墙、接口限额）时，退回页面同目录那份副本。
         以前只给正文分片留了这条路，索引没有——结果库明明在本地，首页还是那句「正在载入」。 */
      try {
        const local = asJSON(await timed("data/index.json?v=" + Date.now(), 15000));
        if (applyIndex(local)) route();
      } catch (e) {}
      if (!DB.articles.length) loadFail();     // 全都不通，别让人对着「正在载入」干等
    }
  }

  function loadFail() {
    document.body.innerHTML = `<div class="wrap" style="padding-top:72px;color:var(--ink3);font-size:14px;line-height:1.9">
      文章库没载入成功。<br>
      <button class="ghost" id="ldBtn" style="margin-top:10px">重试</button>
      <div style="font-size:12px;padding-top:14px">这个页面若是用 file:// 双击打开的，浏览器不允许它读同目录的数据文件，请用本地服务或线上地址。</div>
    </div>`;
    const b = $("#ldBtn");
    if (b) b.onclick = () => { document.body.innerHTML = `<div class="wrap" style="padding-top:80px;color:var(--ink3);font-size:14px">正在载入文章库…</div>`; loadIndex(); };
  }

  /* 正文按分片懒加载：打开某篇时才拉它所在的那一片，读完缓存在内存 + localStorage */
  /* CDN 与 API 竞速的代价：CDN 可能还停在上一版（缓存 12 小时）。
     索引说这篇在第 N 片、而本地/缓存的那一片里找不到它，就是碰上了这种情况——
     直接问 API 要一次同一片，不走 CDN。 */
  async function refetchShard(file, key) {
    for (const ask of [() => viaApi("data/" + file, 20000), () => viaRaw("data/" + file, 15000)]) {
      try {
        const fresh = await ask();
        if (key && fresh) { try { localStorage.setItem(key, JSON.stringify(fresh)); } catch (e) {} }
        return fresh;
      } catch (e) {}
    }
    return null;
  }

  async function ensureBody(a) {
    if (!a || a.body || a._tried) return a;
    const sh = (DB.shards || []).find((s) => s.ids.includes(a.id));
    if (!sh) { a._tried = true; return a; }
    const key = SHARD_CACHE + sh.file;
    let pack = shardMem[sh.file];
    if (!pack) {
      try { pack = JSON.parse(localStorage.getItem(key) || "null"); } catch (e) {}
      if (pack) shardMem[sh.file] = pack;
    }
    if (!pack) {
      pack = await getJSON("data/" + sh.file + "?ref=main", key);
      if (pack) shardMem[sh.file] = pack;
    }
    let full = pack && (pack.articles || []).find((x) => x.id === a.id);
    if (!full && !a._apiTried) {
      a._apiTried = true;
      /* 索引旧了：CDN 那份指着的是上一版分片（同一个文件里装的已经不是这批文章，或者干脆 404）。
         先问一次索引——路径变了就换库重画，省得在旧路径上把三条链路都等一遍。
         顺序是「同目录副本 → API → raw」：副本跟页面是同一版，一读就到，而且和页面同源，
         经本地服务打开时连限额都不吃；api.github.com 那边匿名只有每小时 60 次。 */
      for (const ask of [() => timed("data/index.json?v=" + Date.now(), 8000).then(asJSON),
                         () => viaApi("data/index.json", 12000),
                         () => viaRaw("data/index.json", 10000)]) {
        let freshIdx = null;
        try { freshIdx = await ask(); } catch (e) { continue; }
        const nowSh = freshIdx && (freshIdx.shards || []).find((s) => s.ids.includes(a.id));
        if (nowSh && nowSh.file !== sh.file && applyIndex(freshIdx)) {
          try { localStorage.setItem(DB_CACHE, JSON.stringify(freshIdx)); } catch (e) {}
          route();
          return a;
        }
        if (nowSh) break;              // 别的源路径也一样，说明索引没旧，问题在这一片本身
      }
      const fresh = await refetchShard(sh.file, key);
      if (fresh) {
        shardMem[sh.file] = fresh;
        full = (fresh.articles || []).find((x) => x.id === a.id);
      }
    }
    if (full) Object.assign(a, full);
    else a._tried = true;
    return a;
  }

  function dropShardCaches() {
    try {
      Object.keys(localStorage).filter((k) => k.indexOf(SHARD_CACHE) === 0).forEach((k) => localStorage.removeItem(k));
    } catch (e) {}
  }
  loadIndex();

  /* ---------------- 路由 ----------------
     每画一次页面就换一个号。异步的正文/题目回来时先对号——页面早换了人，就别再往上写。
     之前就是缺这个：换索引时重画过一次，而旧那一次的取正文请求最后才失败回来，
     把已经画好的正文整页换成「正文没取到」，看起来就是「正文闪一下又没了」。 */
  let renderGen = 0;

  function route() {
    const h = location.hash.replace(/^#/, "") || "/";
    const [, page, id] = h.split("/");
    renderGen++;
    if (scrollHandler) { window.removeEventListener("scroll", scrollHandler); scrollHandler = null; }
    window.scrollTo(0, 0);
    closePop(); closeSel();
    if (!DB.articles.length) {
      document.body.innerHTML = `<div class="wrap" style="padding-top:80px;color:var(--ink3);font-size:14px">正在载入文章库…</div>`;
      return;
    }
    if (page === "read" && id) return viewReader(id);
    if (page === "all") return viewAll();
    if (page === "saved") return viewSaved();
    if (page === "vocab") return viewVocab();
    if (page === "cards") return viewCards();
    if (page === "stats") return viewStats();
    if (page === "settings") return viewSettings();
    return viewHome();
  }
  window.addEventListener("hashchange", route);

  function navBar(active) {
    const items = [["/", "今日"], ["/all", "全部"], ["/saved", "收藏"], ["/vocab", "生词"], ["/cards", "论点"], ["/stats", "周报"], ["/settings", "设置"]];
    return `<header class="top"><div class="wrap">
      <div class="logo">观词<span>·</span>渡</div>
      <nav>${items.map(([u, t]) => `<a href="#${u}" class="${active === u ? "on" : ""}">${t}</a>`).join("")}</nav>
      <button class="iconbtn" id="themeBtn" title="切换深色">${S.theme === "dark" ? "☀" : "☾"}</button>
    </div></header>`;
  }
  function applyTheme() {
    const dark = S.theme === "dark" || (S.theme === "auto" && matchMedia("(prefers-color-scheme: dark)").matches);
    document.documentElement.dataset.theme = dark ? "dark" : "light";
  }
  /* 版心宽度：三档写在 html[data-rdw] 上，CSS 用 --rdw 变量接管，换页/刷新都不用重算 */
  const RDW = { wide: "宽", full: "满宽", mid: "适中" };
  function applyLayout() {
    if (!RDW[S.rdw]) S.rdw = "wide";
    document.documentElement.dataset.rdw = S.rdw;
  }
  function cycleLayout() {
    const order = ["wide", "full", "mid"];
    S.rdw = order[(order.indexOf(S.rdw) + 1) % order.length];
    save("settings", S);
    applyLayout();
    toast(`版心：${RDW[S.rdw]}${S.rdw === "mid" ? "（约 72 字/行，最省眼）" : ""}`);
    return RDW[S.rdw];
  }
  function bindChrome() {
    const b = $("#themeBtn");
    if (b) b.onclick = () => {
      const dark = document.documentElement.dataset.theme === "dark";
      S.theme = dark ? "light" : "dark"; save("settings", S); applyTheme();
      b.textContent = dark ? "☾" : "☀";
    };
  }

  /* ---------------- 选文 ---------------- */
  function lvlScore(a, want) {
    if (a === want) return 34;
    const order = ["B1", "B2", "C1"];
    return Math.abs(order.indexOf(a) - order.indexOf(want)) === 1 ? 17 : 2;
  }
  function recentLookupRate() {
    const days = Object.keys(seen).sort().slice(-6);
    let n = 0, w = 0;
    days.forEach((d) => { n += (seen[d].n || 0); w += (seen[d].words || 0); });
    return w > 60 ? (n / w) * 100 : null;
  }
  function effectiveLevel() {
    const rate = recentLookupRate();
    if (rate == null) return S.level;
    const order = ["B1", "B2", "C1"];
    let i = order.indexOf(S.level);
    if (rate > 8 && i > 0) i -= 1;
    if (rate < 3 && i < 2) i += 1;
    return order[i];
  }
  /* 「换一组」：平时那点随机只够微调，点了按钮就把扰动放大，
     让第 8 名附近也能翻上来——不然同一档难度永远推同几篇。 */
  let pickSalt = 0;
  function saltOf(id) {
    let h = pickSalt | 0;
    for (let i = 0; i < id.length; i++) h = (h * 31 + id.charCodeAt(i)) | 0;
    return Math.abs(h % 60) - 30;
  }

  function pickSet() {
    const target = S.minutes * 112;
    const lvl = effectiveLevel();
    const pool = DB.articles
      .filter((a) => (S.weights[a.topic] || 0) > 0)
      .map((a) => ({
        a,
        s: (S.weights[a.topic] || 0) * 1.6 + lvlScore(a.cefr, lvl) + (READ.includes(a.id) ? -26 : 0)
           + (pickSalt ? saltOf(a.id) : Math.random() * 7),
      }))
      .sort((x, y) => y.s - x.s);
    const cands = pool.slice(0, 8).map((x) => x.a);
    if (!cands.length && DB.articles.length) cands.push(DB.articles[0]);
    let best = null;
    const consider = (arr) => {
      const words = arr.reduce((s, a) => s + a.words, 0);
      const topics = new Set(arr.map((a) => a.topic)).size;
      let cost = Math.abs(words - target) / 110 + (arr.length - 1) * 1.4 + (arr.length - topics) * 2.2;
      if (!best || cost < best.cost) best = { list: arr, words, cost };
    };
    for (let i = 0; i < cands.length; i++) {
      consider([cands[i]]);
      for (let j = i + 1; j < cands.length; j++) {
        consider([cands[i], cands[j]]);
        for (let k = j + 1; k < cands.length; k++) consider([cands[i], cands[j], cands[k]]);
      }
    }
    return { list: best.list, total: best.words, target, lvl };
  }

  /* ---------------- 首页 ---------------- */
  function pickLinks(n) {
    const by = {};
    DB.links.forEach((l) => (by[l.source] = by[l.source] || []).push(l));
    const out = [];
    let guard = 0;
    while (out.length < n && guard++ < 20) {
      let added = false;
      for (const k of Object.keys(by)) {
        if (by[k].length) { out.push(by[k].shift()); added = true; }
        if (out.length >= n) break;
      }
      if (!added) break;
    }
    return out;
  }

  function viewHome() {
    const { list, total, lvl } = pickSet();
    const mins = Math.max(3, Math.round(total / 112));
    const links = pickLinks(3);
    const resume = lastReadable();
    const savedTop = SAVED.slice(0, 3);
    document.body.innerHTML = `${navBar("/")}
    <div class="wrap">
      <div class="hero">
        <h1>今天读点什么</h1>
        <p>按你选的口径配好了一组，读完大约 ${mins} 分钟。文章全部来自开放授权源，正文原样不改。</p>
      </div>
      ${resume ? `<a class="resume" href="#/read/${resume.a.id}">
        <span class="rk">接着上次</span>
        <span class="rt">${esc(resume.a.title)}</span>
        <span class="rm">读到第 ${resume.pos.p + 1} 段 · ${resume.a.words} 词 · ${new Date(resume.pos.ts).toISOString().slice(5, 10)}</span>
        <span class="ra">继续 →</span>
      </a>` : ""}
      <div class="controls">
        <div class="seg" id="segPurpose">
          <button data-v="cet6" class="${S.purpose === "cet6" ? "on" : ""}">六级</button>
          <button data-v="ielts" class="${S.purpose === "ielts" ? "on" : ""}">雅思</button>
        </div>
        <div class="seg" id="segLevel">
          ${["B1", "B2", "C1"].map((l) => `<button data-v="${l}" class="${S.level === l ? "on" : ""}">${l}</button>`).join("")}
        </div>
        <div class="seg" id="segMin">
          ${[5, 10, 15, 20, 30].map((m) => `<button data-v="${m}" class="${S.minutes === m ? "on" : ""}">${m} 分</button>`).join("")}
        </div>
        <span class="tagline">当前难度 ${lvl}${lvl !== S.level ? "（自适应）" : ""} · 共 ${total} 词</span>
        <button class="pill" id="shuffleBtn">换一组</button>
      </div>
      <div class="list">
        ${list.map((a, i) => `
          <div class="acard">
            <div class="num">0${i + 1}</div>
            <div class="body">
              <h3><a href="#/read/${a.id}">${esc(a.title)}</a></h3>
              <div class="meta">
                <span class="chip lvl">${a.cefr}</span>
                <span class="chip">${esc(a.topic)}</span>
                <span>${a.words} 词 · 约 ${Math.max(2, Math.round(a.words / 112))} 分钟</span>
                <span>${esc(a.source)}</span>
                ${a.excerpt ? '<span class="chip">节选</span>' : ""}
                ${READ.includes(a.id) ? '<span class="chip">已读</span>' : ""}
              </div>
            </div>
            <div class="side"><a href="#/read/${a.id}"><button class="primary">开始读</button></a></div>
          </div>`).join("")}
      </div>
      ${savedTop.length ? `<div class="section-t">收藏 · 稍后读 <a href="#/saved" style="font-weight:400;font-size:12px;margin-left:8px">全部 ${SAVED.length} 篇 ›</a></div>
      <div class="list">
        ${savedTop.map((s) => `<div class="acard">
          <div class="body">
            <h3><a href="#/read/${s.id}">${esc(s.title)}</a></h3>
            <div class="meta">
              <span class="chip lvl">${esc(s.cefr || "")}</span>
              <span class="chip">${esc(s.topic || "")}</span>
              <span>${s.words || 0} 词 · 约 ${Math.max(2, Math.round((s.words || 0) / 112))} 分钟</span>
              ${POS[s.id] ? '<span class="chip">读到一半</span>' : ""}
            </div>
          </div>
          <div class="side"><a href="#/read/${s.id}"><button class="ghost">${POS[s.id] ? "接着读" : "打开"}</button></a></div>
        </div>`).join("")}
      </div>` : ""}
      ${links.length ? `<div class="section-t">值得一读 · 站外</div>
      <div class="list">
        ${links.map((l) => `<div class="linkcard">
          <h4>${esc(l.title)}</h4>
          <p>${esc(l.summary || "")}</p>
          <div class="meta"><span class="chip">${esc(l.source)}</span><a href="${esc(l.url)}" target="_blank" rel="noopener">去原文 ↗</a></div>
        </div>`).join("")}
      </div>` : ""}
    </div>`;
    bindChrome();
    $$("#segPurpose button").forEach((b) => (b.onclick = () => { S.purpose = b.dataset.v; S.weights = { ...PRESET[b.dataset.v] }; save("settings", S); viewHome(); }));
    $$("#segLevel button").forEach((b) => (b.onclick = () => { S.level = b.dataset.v; save("settings", S); viewHome(); }));
    $$("#segMin button").forEach((b) => (b.onclick = () => { S.minutes = +b.dataset.v; save("settings", S); viewHome(); }));
    const shuf = $("#shuffleBtn");
    if (shuf) shuf.onclick = () => { pickSalt = (pickSalt + 977) | 0; viewHome(); };
  }

  /* ---------------- 全部文章 ----------------
     首页一次只配一组（三篇以内），库里一百多篇平时露不出来。
     这里补一个能翻的地方：筛题材/难度、按长短或难易排、搜标题、只看未读。
     纯前端过滤，不发请求——数据早就在 index.json 里了。 */
  const ALLF = { topic: "", lvl: "", sort: "words", q: "", unread: false };
  const SORTS = [["words", "最短优先"], ["words-d", "最长优先"],
                 ["lvl", "由易到难"], ["lvl-d", "由难到易"]];

  function viewAll() {
    const topics = [...new Set(DB.articles.map((a) => a.topic))].filter(Boolean).sort();
    let list = DB.articles.slice();
    if (ALLF.topic) list = list.filter((a) => a.topic === ALLF.topic);
    if (ALLF.lvl) list = list.filter((a) => a.cefr === ALLF.lvl);
    if (ALLF.unread) list = list.filter((a) => !READ.includes(a.id));
    const q = ALLF.q.trim().toLowerCase();
    if (q) list = list.filter((a) => (a.title + " " + (a.topic || "") + " " + (a.source || "")).toLowerCase().includes(q));
    const LV = { B1: 1, B2: 2, C1: 3 };
    list.sort((x, y) => {
      if (ALLF.sort === "words") return (x.words || 0) - (y.words || 0);
      if (ALLF.sort === "words-d") return (y.words || 0) - (x.words || 0);
      if (ALLF.sort === "lvl") return (LV[x.cefr] || 9) - (LV[y.cefr] || 9) || (x.words || 0) - (y.words || 0);
      return (LV[y.cefr] || 0) - (LV[x.cefr] || 0) || (x.words || 0) - (y.words || 0);
    });

    const seg = (id, cur, opts) => `<div class="seg" id="${id}">${opts.map(([v, t]) =>
      `<button data-v="${v}" class="${cur === v ? "on" : ""}">${t}</button>`).join("")}</div>`;

    document.body.innerHTML = `${navBar("/all")}
    <div class="wrap">
      <div class="hero">
        <h1>全部文章</h1>
        <p>库里 ${DB.articles.length} 篇，都是开放授权源。按你手上有多少时间挑一篇就行。</p>
      </div>
      <div class="controls">
        <input id="allq" placeholder="搜标题 / 来源" value="${esc(ALLF.q)}" style="min-width:180px">
        ${seg("segLvl", ALLF.lvl, [["", "全部难度"], ["B1", "B1"], ["B2", "B2"], ["C1", "C1"]])}
        <select id="allSort">${SORTS.map(([v, t]) => `<option value="${v}"${ALLF.sort === v ? " selected" : ""}>${t}</option>`).join("")}</select>
        <button class="pill${ALLF.unread ? " on" : ""}" id="allUnread">只看未读</button>
        <span class="tagline">筛出 ${list.length} 篇</span>
      </div>
      <div class="controls" style="margin-top:-6px">
        ${seg("segTopic", ALLF.topic, [["", "全部题材"], ...topics.map((t) => [t, t])])}
      </div>
      ${list.length ? `<div class="list">
        ${list.map((a) => `<div class="acard">
          <div class="body">
            <h3><a href="#/read/${a.id}">${esc(a.title)}</a></h3>
            <div class="meta">
              <span class="chip lvl">${esc(a.cefr || "")}</span>
              <span class="chip">${esc(a.topic || "")}</span>
              <span>${a.words || 0} 词 · 约 ${Math.max(2, Math.round((a.words || 0) / 112))} 分钟</span>
              <span>${esc(a.source || "")}</span>
              ${READ.includes(a.id) ? '<span class="chip">已读</span>' : ""}
              ${POS[a.id] ? '<span class="chip">读到一半</span>' : ""}
              ${isSaved(a.id) ? '<span class="chip">已收藏</span>' : ""}
            </div>
          </div>
          <div class="side"><a href="#/read/${a.id}"><button class="${POS[a.id] ? "ghost" : "primary"}">${POS[a.id] ? "接着读" : "开始读"}</button></a></div>
        </div>`).join("")}
      </div>` : `<div class="empty">这个组合下没有文章，放宽一点试试。</div>`}
    </div>`;
    bindChrome();
    const qEl = $("#allq");
    qEl.oninput = () => { ALLF.q = qEl.value; clearTimeout(qEl._t); qEl._t = setTimeout(() => { viewAll(); const n = $("#allq"); n.focus(); n.setSelectionRange(n.value.length, n.value.length); }, 260); };
    $("#allSort").onchange = (e) => { ALLF.sort = e.target.value; viewAll(); };
    $("#allUnread").onclick = () => { ALLF.unread = !ALLF.unread; viewAll(); };
    $$("#segLvl button").forEach((b) => (b.onclick = () => { ALLF.lvl = b.dataset.v; viewAll(); }));
    $$("#segTopic button").forEach((b) => (b.onclick = () => { ALLF.topic = b.dataset.v; viewAll(); }));
  }

  /* ---------------- 阅读器 ---------------- */
  let readStart = 0, lookedUp = 0, readArticle = null;
  let posTimer = null;

  /* 收藏与读到哪里：都只存本地，不联网。收藏存快照元数据（标题/题材/词数），
     正文按需再拉；进度只存滚动像素与段落号，几十字节一条。 */
  const isSaved = (id) => SAVED.some((x) => x.id === id);
  function toggleSaved(a) {
    if (isSaved(a.id)) SAVED = SAVED.filter((x) => x.id !== a.id);
    else SAVED.unshift({ id: a.id, title: a.title, topic: a.topic, cefr: a.cefr, words: a.words, url: a.url, source: a.source, ts: now() });
    save("saved", SAVED);
    return isSaved(a.id);
  }
  function bindSaveBtn(a) {
    const b = $("#saveBtn");
    if (!b) return;
    b.onclick = () => {
      const on = toggleSaved(a);
      b.textContent = on ? "已收藏" : "收藏";
      toast(on ? "已加入收藏" : "已从收藏移除");
    };
  }
  function trackProgress(a) {
    if (scrollHandler) { window.removeEventListener("scroll", scrollHandler); scrollHandler = null; }
    const art = $("#art");
    if (!art) return;
    scrollHandler = () => {
      clearTimeout(posTimer);
      posTimer = setTimeout(() => {
        let idx = 0;
        art.querySelectorAll("p").forEach((p, i) => { if (p.offsetTop - 140 <= window.scrollY) idx = i; });
        if (idx === 0 && window.scrollY < 200) return;   // 刚打开就别记
        POS[a.id] = { p: idx, y: Math.round(window.scrollY), ts: now() };
        const ids = Object.keys(POS).sort((x, y) => POS[y].ts - POS[x].ts);
        ids.slice(120).forEach((k) => delete POS[k]);    // 只留最近 120 条
        push("pos", POS);
      }, 500);
    };
    window.addEventListener("scroll", scrollHandler, { passive: true });
  }
  function lastReadable() {
    const ids = Object.keys(POS).sort((x, y) => POS[y].ts - POS[x].ts);
    for (const id of ids) {
      const a = DB.articles.find((x) => x.id === id);
      if (a && POS[id].y > 200) return { a, pos: POS[id] };
    }
    return null;
  }
  function viewSaved() {
    document.body.innerHTML = `${navBar("/saved")}
    <div class="wrap page">
      <h1>收藏</h1>
      <p class="sub">共 ${SAVED.length} 篇。读到一半退出的文章也会留在这里，点开接着读。</p>
      ${SAVED.length ? `<div class="list">${SAVED.map((s) => {
        const alive = DB.articles.some((x) => x.id === s.id);   // 库里只留 60 天，旧收藏可能已下架
        return `<div class="acard">
        <div class="body">
          <h3>${alive ? `<a href="#/read/${s.id}">${esc(s.title)}</a>` : esc(s.title)}</h3>
          <div class="meta">
            <span class="chip lvl">${esc(s.cefr || "")}</span>
            <span class="chip">${esc(s.topic || "")}</span>
            <span>${s.words || 0} 词 · 约 ${Math.max(2, Math.round((s.words || 0) / 112))} 分钟</span>
            <span>收藏于 ${new Date(s.ts).toISOString().slice(0, 10)}</span>
            ${READ.includes(s.id) ? '<span class="chip">已读</span>' : ""}
            ${alive ? (POS[s.id] ? '<span class="chip">读到一半</span>' : "") : '<span class="chip warn">已下架</span>'}
          </div>
        </div>
        <div class="side">
          ${alive ? `<a href="#/read/${s.id}"><button class="primary">${POS[s.id] ? "接着读" : "开始读"}</button></a>`
                  : (s.url ? `<a href="${esc(s.url)}" target="_blank" rel="noopener"><button class="ghost">原文 ↗</button></a>` : "")}
          <button class="ghost" data-un="${s.id}">✕</button>
        </div>
      </div>`; }).join("")}</div>` : `<div class="empty">还没有收藏。阅读页右上角点「收藏」即可。</div>`}
    </div>`;
    bindChrome();
    $$("[data-un]").forEach((b) => (b.onclick = () => {
      SAVED = SAVED.filter((x) => x.id !== b.dataset.un); save("saved", SAVED); viewSaved();
    }));
  }

  /* 正文没到之前，先把「这篇文章是什么」摆出来：标题、难度、来源都是索引里现成的，
     只有段落要等分片。以前这里是一行「正在载入正文…」的白屏，等十几秒很煎熬。 */
  function readerSkeleton(a) {
    const para = (ws) => `<p>${ws.map((w) => `<span class="sk" style="width:${w}%"></span>`).join("")}</p>`;
    const body = [para([100, 97, 62]), para([100, 99, 88, 44]), para([100, 93, 70])].join("");
    return `${navBar("")}
    <div class="reader">
      <div class="rhead">
        <h1>${esc(a.title)}</h1>
        <div class="meta">
          <span class="chip lvl">${a.cefr || ""}</span>
          <span class="chip">${esc(a.topic || "")}</span>
          <span>${a.words || 0} 词</span>
          <span>${esc((a.authors || []).join(", ") || a.source || "")}</span>
        </div>
      </div>
      <div class="skeleton">${body}</div>
      <div class="sk-note">正在取正文…</div>
    </div>`;
  }

  /* 正文真的拿不到时：给重试和一条出口，别只让人「刷新一次试试」。 */
  function readerFail(a) {
    document.body.innerHTML = `${navBar("")}
    <div class="reader">
      <div class="sub" style="padding:56px 0 14px">正文没取到。这一片多半还没同步过来。</div>
      <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center">
        <button class="ghost" id="rtBtn">重试</button>
        <a href="${esc(a.url)}" target="_blank" rel="noopener"><button class="ghost">先读原文 ↗</button></a>
      </div>
      <div class="sub" style="color:var(--ink3);font-size:12px;padding-top:16px">
        如果这个页面是用 file:// 直接双击打开的，浏览器不允许它读同目录的数据文件，请用本地服务或线上地址打开。
      </div>
    </div>`;
    bindChrome();
    const b = $("#rtBtn");
    if (b) b.onclick = () => {
      const sh = (DB.shards || []).find((s) => s.ids.includes(a.id));
      if (sh) { delete shardMem[sh.file]; try { localStorage.removeItem(SHARD_CACHE + sh.file); } catch (e) {} }
      a._tried = false; a._apiTried = false;
      viewReader(a.id);
    };
  }

  function viewReader(id) {
    const gen = renderGen;
    const a = DB.articles.find((x) => x.id === id);
    if (!a) { location.hash = "/"; return; }
    if (!a.body) {
      document.body.innerHTML = readerSkeleton(a);
      bindChrome();
      ensureBody(a).then(() => {
        if (gen !== renderGen) return;         // 这一页已经被重画过了，别插手
        if (!a.body) return readerFail(a);
        const cur = DB.articles.find((x) => x.id === id);
        if (cur && !cur.body) cur.body = a.body;   // 索引刚被换掉时，把正文挂到新的那个对象上
        viewReader(id);
      });
      return;
    }
    readArticle = a; readStart = now(); lookedUp = 0;
    const hls = HL[id] || [];
    document.body.innerHTML = `${navBar("")}
    <div class="reader">
      <div class="rhead">
        <h1>${esc(a.title)}</h1>
        <div class="meta">
          <span class="chip lvl">${a.cefr}</span>
          <span class="chip">${esc(a.topic)}</span>
          <span>${a.words} 词</span>
          <span>${esc((a.authors || []).join(", ") || a.source)}</span>
          <span>${esc(a.published || "")}</span>
        </div>
        <div class="rtools">
          <button class="ghost" id="fsDown">A−</button>
          <button class="ghost" id="fsUp">A+</button>
          <button class="ghost" id="lhBtn">行距</button>
          <button class="ghost" id="rdwBtn" title="版心宽度：宽 / 满宽 / 适中">版心·${RDW[S.rdw] || "宽"}</button>
          <button class="ghost" id="vhitBtn">生词重逢 ${S.vhit ? "开" : "关"}</button>
          <button class="ghost" id="saveBtn">${isSaved(a.id) ? "已收藏" : "收藏"}</button>
          <button class="ghost" id="doneBtn">标记读完</button>
          <a href="${esc(a.url)}" target="_blank" rel="noopener" style="margin-left:auto"><button class="ghost">原文 ↗</button></a>
        </div>
      </div>
      <article id="art">${a.body.map((p, i) => `<p data-i="${i}"></p>`).join("")}</article>
      <div class="lic">
        By ${esc((a.authors || []).join(", ") || a.source)} · 原载 <a href="${esc(a.url)}" target="_blank" rel="noopener">${esc(a.source)}</a>
        · 许可 ${esc(a.license)} · 正文未作改动${a.excerpt ? "（节选，全文见原文链接）" : ""}
      </div>
      <section class="quiz" id="quizbox"></section>
    </div>
    <div class="selbar" id="selbar">
      <button data-c="y" title="黄色底"><span class="dot" style="background:var(--hl-y)"></span></button>
      <button data-c="g" title="绿色底"><span class="dot" style="background:var(--hl-g)"></span></button>
      <button data-c="b" title="蓝色底"><span class="dot" style="background:var(--hl-b)"></span></button>
      <button data-c="p" title="粉色底"><span class="dot" style="background:var(--hl-p)"></span></button>
      <div class="sep"></div>
      <button data-t="u" title="下划线"><span class="gly u">U</span></button>
      <button data-t="s" title="删除线"><span class="gly s">S</span></button>
      <div class="sep"></div>
      <button class="txt" data-a="word" title="查这个词">查词</button>
      <button class="txt" data-a="vocab" title="加进生词本">＋生词</button>
      <button class="txt" data-a="card" title="存为论点卡">★论点</button>
    </div>
    <div class="pop" id="pop"></div>`;
    bindChrome();
    document.documentElement.style.setProperty("--fs", S.fs + "px");
    document.documentElement.style.setProperty("--lh", S.lh);

    a.body.forEach((p, i) => renderPara(a, i));
    bindReaderEvents(a, hls);
    mountQuiz(a);
    bindSaveBtn(a);
    trackProgress(a);
    const back = POS[a.id];
    if (back && back.y > 200) {
      setTimeout(() => { window.scrollTo(0, back.y); toast("接着上次的位置"); }, 80);
    }

    /* 词典是异步来的，第一遍画的时候还没有词形还原，标不出生词。
       拿到词典就整篇重画一次——不然「生词重逢」关着时，这篇里刚收的词
       下次打开这篇看不到框。 */
    loadDict().then(() => a.body.forEach((p, i) => renderPara(a, i)));
  }

  /* ---------------- 读后自测 ----------------
     题目由 Actions 预生成、全用户共享（同一篇文章所有人看到同一套题），
     按需拉分片，运行时零 LLM 调用。 */
  const QIDX_KEY = "vc_qidx", QSH_KEY = "vc_q_";
  const quizMem = {};
  const QTYPE = { detail: "细节", vocab: "词义", main: "主旨", infer: "推断", ref: "指代" };
  const normTxt = (s) => String(s || "").replace(/[’‘]/g, "'").replace(/[“”]/g, '"').replace(/\s+/g, " ").trim().toLowerCase();

  async function quizOf(a) {
    if (!DB.qidx) {
      try { DB.qidx = JSON.parse(localStorage.getItem(QIDX_KEY) || "null"); } catch (e) {}
      if (!DB.qidx) DB.qidx = await getJSON("data/q/index.json", QIDX_KEY);
    }
    const idx = DB.qidx;
    if (!idx || !idx.shards) return null;
    let sh = idx.shards.find((s) => s.ids.includes(a.id));
    if (!sh && !DB._qidxTried) {       // 题库索引可能还是 CDN 的旧版
      DB._qidxTried = true;
      try {
        const fresh = await viaApi("data/q/index.json", 20000);
        if (fresh && fresh.shards) {
          DB.qidx = fresh;
          try { localStorage.setItem(QIDX_KEY, JSON.stringify(fresh)); } catch (e) {}
          sh = fresh.shards.find((s) => s.ids.includes(a.id));
        }
      } catch (e) {}
    }
    if (!sh) return null;
    const key = QSH_KEY + sh.file;
    let pack = quizMem[sh.file];
    if (!pack) { try { pack = JSON.parse(localStorage.getItem(key) || "null"); } catch (e) {} }
    if (!pack) pack = await getJSON("data/" + sh.file + "?ref=main", key);
    if (!pack) return null;
    quizMem[sh.file] = pack;
    let hit = (pack.items || []).find((x) => x.a === a.id);
    if (!hit && !a._qTried) {          // 同 ensureBody：CDN 可能还是旧的一片
      a._qTried = true;
      const fresh = await refetchShard(sh.file, key);
      if (fresh) { quizMem[sh.file] = fresh; hit = (fresh.items || []).find((x) => x.a === a.id); }
    }
    return hit || null;
  }

  /* 运行时出题：题库里还没有这篇时，用免密钥的免费模型现场生成一套。
     不配任何 key 也能用，代价是慢（20-40 秒）且免费额度有限，所以结果会存在本地。 */
  const QGEN_KEY = "vc_qgen";
  const FREE_LLM = "https://text.pollinations.ai/openai";
  const FREE_MODEL = "openai-fast";
  const QSYS = "你是一位给中国英语学习者出阅读理解题的老师。题目只用来检查读者是否真的读懂了这篇文章，" +
    "不是模拟考试真题，不必迁就某年真题的风格。出题要克制、准确，宁可朴素也不要含糊。";
  const QSET = {
    cet6: { label: "六级侧重", fifth: "infer", hint: "第五题出推断题：需要结合一两句推出结论或因果，不能直接照抄原文。" },
    ielts: { label: "雅思侧重", fifth: "ref", hint: "第五题出指代题：问某句里 this / these / they / such 这类词指的是什么，选项必须用同义改写，不能照抄原文。" },
  };

  function localQuizzes() {
    try { return JSON.parse(localStorage.getItem(QGEN_KEY) || "{}"); } catch (e) { return {}; }
  }
  function localQuiz(a) {
    return localQuizzes()[a.id] || null;
  }
  function evOk(ev, hay) {
    const n = normTxt(ev).replace(/^["'\s]+|["'\s]+$/g, "");
    if (n.length < 24) return false;
    if (hay.includes(n)) return true;
    // 模型偶尔会自动加省略号，允许首尾各匹配一段
    const head = n.slice(0, 60), tail = n.slice(-60);
    return hay.includes(head) && hay.includes(tail);
  }

  async function genQuizOnline(a, purpose) {
    const cfg = QSET[purpose] || QSET.cet6;
    const body = (a.body || []).join("\n\n").slice(0, 9000);
    const user = `文章标题：${a.title}
难度：${a.cefr || "B2"}，${a.words || 0} 词

正文：
${body}

请出 5 道单选题，题型固定为：2 道细节题、1 道词义题、1 道主旨题，以及 1 道${cfg.fifth}题。
${cfg.hint}

硬性要求：
1. 题干和选项用英文；选项必须用同义改写，不要照抄原文短语（词义题问的那个词本身除外）。
2. 四个选项长度接近，都必须在语法和文章语境上讲得通；干扰项要做成"读快了会选"的那种，
   不能一眼排除，也不能靠常识就能猜出答案。
3. evidence 字段必须逐字摘自原文，是能直接支撑正确答案的那一句，不要改写、不要拼接。
4. explain 用中文，先讲正确答案为什么对，再用一句话说明最容易误选的干扰项错在哪里。

只输出 JSON，格式：
{"items":[{"type":"detail","stem":"...","options":["...","...","...","..."],"answer":0,"evidence":"...","explain":"..."}]}
其中 answer 是正确选项的下标（0-3），type 取 detail / vocab / main / ${cfg.fifth}。`;

    const r = await fetch(FREE_LLM, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        model: FREE_MODEL, temperature: 0.35,
        messages: [{ role: "system", content: QSYS }, { role: "user", content: user }],
      }),
    });
    if (!r.ok) {
      const why = r.status === 402 ? "免费额度暂时用完了，过一会儿再点，或先读别的篇目"
        : r.status === 429 || r.status === 503 ? "免费通道正在排队，等一会儿再点"
        : "免费通道暂时不可用（" + r.status + "）";
      throw new Error(why);
    }
    const j = await r.json();
    const text = ((j.choices || [{}])[0].message || {}).content || "";
    const t = text.replace(/^```(?:json)?|```$/gm, "").trim();
    const i = t.indexOf("{"), k = t.lastIndexOf("}");
    if (i < 0 || k <= i) throw new Error("模型返回的格式不对，再点一次试试");
    let data;
    try { data = JSON.parse(t.slice(i, k + 1)); } catch (e) { throw new Error("模型返回的格式不对，再点一次试试"); }

    const hay = normTxt((a.body || []).join(" "));
    const items = (data.items || []).filter((it) =>
      it && Array.isArray(it.options) && it.options.length === 4 && it.stem && it.explain &&
      Number.isInteger(it.answer) && it.answer >= 0 && it.answer <= 3 &&
      evOk(it.evidence, hay)
    ).slice(0, 5);
    if (items.length < 4) throw new Error("生成的题目没通过校验，再点一次试试");

    const pack = { a: a.id, t: a.title, sets: { [purpose]: { label: cfg.label, items } } };
    const all = localQuizzes();
    all[a.id] = pack;
    try { localStorage.setItem(QGEN_KEY, JSON.stringify(all)); } catch (e) {}
    return pack;
  }

  function mountQuiz(a) {
    const box = $("#quizbox");
    if (!box) return;
    box.innerHTML = `<div class="qh"><b>读后自测</b><span>针对这篇出的 5 道题，只验读懂没有，不对应任何真题</span></div>
      <button class="ghost" id="quizStart">开始</button>`;
    $("#quizStart").onclick = async () => {
      box.innerHTML = `<div class="qh"><b>读后自测</b><span>载入题目…</span></div>`;
      const q = (await quizOf(a)) || localQuiz(a);
      if (q) return renderQuiz(box, a, q);
      const cached = QSET[S.purpose] ? S.purpose : "cet6";
      box.innerHTML = `<div class="qh"><b>读后自测</b><span>题库里还没有这篇的题</span></div>
        <p class="sub" style="margin:0 0 12px">可以用免费模型现场出一套（${esc(QSET[cached].label)}，5 题），
        大约 20–40 秒。生成的题目会留在本机，下次不用重出。</p>
        <button class="ghost" id="quizGen">免费生成题目</button>
        <span class="sub" id="quizGenTip" style="margin-left:10px"></span>`;
      $("#quizGen").onclick = async () => {
        const btn = $("#quizGen"), tip = $("#quizGenTip");
        btn.disabled = true; btn.style.opacity = .6;
        tip.textContent = "正在生成，请别关页面…";
        try {
          const pack = await genQuizOnline(a, cached);
          renderQuiz(box, a, pack);
        } catch (e) {
          btn.disabled = false; btn.style.opacity = 1;
          tip.textContent = e.message || "生成失败";
        }
      };
    };
  }

  function renderQuiz(box, a, q) {
    const keys = Object.keys(q.sets || {});
    if (!keys.length) return;
    let cur = keys.includes(S.purpose) ? S.purpose : keys[0];
    const draw = () => {
      const set = q.sets[cur];
      const items = set.items || [];
      const picks = items.map(() => -1);
      box.innerHTML = `
        <div class="qh"><b>读后自测</b>
          <span>${esc(set.label || "")} · ${items.length} 题</span>
          ${keys.length > 1 ? `<span style="margin-left:auto;display:flex;gap:6px">${keys.map((k) =>
            `<button class="ghost" data-set="${k}" style="font-size:12px;padding:2px 8px;${k === cur ? "border-color:var(--accent);color:var(--accent)" : ""}">${esc(q.sets[k].label || k)}</button>`).join("")}</span>` : ""}
        </div>
        ${items.map((it, i) => `<div class="q" data-i="${i}">
            <div class="qs"><span class="qi">${i + 1}.</span><span>${esc(it.stem)}</span><span class="qtag">${QTYPE[it.type] || "理解"}</span></div>
            ${it.options.map((o, k) => `<button class="opt" data-i="${i}" data-k="${k}">${"ABCD"[k]}. ${esc(o)}</button>`).join("")}
            <div class="exp">${esc(it.explain)}<br><span class="ev" data-i="${i}">看原文依据</span></div>
          </div>`).join("")}
        <button class="ghost" id="quizSubmit">提交答案</button>`;

      box.querySelectorAll("[data-set]").forEach((b) => (b.onclick = () => { cur = b.dataset.set; draw(); }));
      box.querySelectorAll(".opt").forEach((b) => (b.onclick = () => {
        if (b.disabled) return;
        const i = +b.dataset.i;
        picks[i] = +b.dataset.k;
        box.querySelectorAll(`.opt[data-i="${i}"]`).forEach((x) => x.classList.remove("pick"));
        b.classList.add("pick");
      }));
      box.querySelectorAll(".ev").forEach((b) => (b.onclick = () => jumpToEvidence(items[+b.dataset.i].evidence)));

      $("#quizSubmit").onclick = () => {
        if (picks.includes(-1)) { toast("还有题没选"); return; }
        let ok = 0;
        const byType = {};
        items.forEach((it, i) => {
          const right = picks[i] === it.answer;
          if (right) ok++;
          byType[it.type] = byType[it.type] || { n: 0, ok: 0 };
          byType[it.type].n++;
          if (right) byType[it.type].ok++;
          box.querySelector(`.q[data-i="${i}"]`).classList.add("done");
          box.querySelectorAll(`.opt[data-i="${i}"]`).forEach((b) => {
            const k = +b.dataset.k;
            b.disabled = true;
            b.classList.remove("pick");
            if (k === it.answer) b.classList.add("good");
            else if (k === picks[i]) b.classList.add("bad");
          });
        });
        const weak = Object.keys(byType).filter((t) => byType[t].ok < byType[t].n)
          .map((t) => `${QTYPE[t] || t} ${byType[t].ok}/${byType[t].n}`).join("、");
        const sum = document.createElement("div");
        sum.className = "qsum";
        sum.innerHTML = `答对 <b>${ok} / ${items.length}</b>${weak ? ` · 失分在 ${esc(weak)}` : " · 全对"}`;
        $("#quizSubmit").replaceWith(sum);
        const L = LOG[today()] || (LOG[today()] = { words: 0, ms: 0, arts: 0, new: 0 });
        L.quiz = L.quiz || { n: 0, ok: 0 };
        L.quiz.n += items.length;
        L.quiz.ok += ok;
        save("log", LOG);
      };
    };
    draw();
  }

  /* 跳到原文里那句依据并闪一下 */
  function jumpToEvidence(ev) {
    const t = normTxt(ev).slice(0, 90);
    if (!readArticle || !t) return;
    const i = readArticle.body.findIndex((p) => normTxt(p).includes(t));
    if (i < 0) { toast("原文里没找到这句"); return; }
    const p = $(`#art p[data-i="${i}"]`);
    if (!p) return;
    p.scrollIntoView({ behavior: "smooth", block: "center" });
    const old = p.style.background;
    p.style.transition = "background .4s";
    p.style.background = "var(--vhit)";
    setTimeout(() => { p.style.background = old; }, 2200);
  }

  function renderPara(a, i) {
    const el = $(`#art p[data-i="${i}"]`);
    if (!el) return;
    const text = a.body[i];
    const decos = [];
    /* 生词：生词重逢开着就全篇框；关着也把「这篇里刚收的词」框出来——
       刚加进生词本，总得在当前这篇里马上看见它。 */
    if (DICT && Object.keys(VOCAB).length) {
      const re = /[A-Za-z][A-Za-z'-]*/g;
      let m;
      while ((m = re.exec(text))) {
        const l = lemma(m[0]);
        const v = VOCAB[l];
        if (v && (S.vhit || v.aid === a.id)) decos.push({ s: m.index, e: m.index + m[0].length, k: "v", w: l });
      }
    }
    const mine = (HL[a.id] || []).filter((h) => h.p === i);
    mine.forEach((h) => decos.push({ s: h.s, e: h.e, k: "h", c: h.c || "y", t: h.t || "", note: h.note }));

    if (!decos.length) { el.textContent = text; return; }
    const pts = new Set([0, text.length]);
    decos.forEach((d) => { pts.add(Math.max(0, d.s)); pts.add(Math.min(text.length, d.e)); });
    const arr = [...pts].sort((x, y) => x - y);
    let html = "";
    for (let k = 0; k < arr.length - 1; k++) {
      const s = arr[k], e = arr[k + 1];
      if (s === e) continue;
      const seg = esc(text.slice(s, e));
      const cover = decos.filter((d) => d.s <= s && d.e >= e);
      const h = cover.find((d) => d.k === "h");
      const v = cover.find((d) => d.k === "v");
      if (h) {
        const cls = h.t === "u" ? "u" : h.t === "s" ? "st" : h.c;
        html += `<span class="hl ${cls}${h.note ? " hasnote" : ""}" data-s="${s}" data-e="${e}" data-p="${i}">${seg}</span>`;
      } else if (v) html += `<span class="vhit" data-w="${esc(v.w)}" title="生词本：${esc(v.w)}">${seg}</span>`;
      else html += seg;
    }
    el.innerHTML = html;
  }

  function bindReaderEvents(a) {
    $("#fsUp").onclick = () => { S.fs = Math.min(26, S.fs + 1); save("settings", S); document.documentElement.style.setProperty("--fs", S.fs + "px"); };
    $("#fsDown").onclick = () => { S.fs = Math.max(15, S.fs - 1); save("settings", S); document.documentElement.style.setProperty("--fs", S.fs + "px"); };
    $("#lhBtn").onclick = () => {
      S.lh = S.lh >= 2.2 ? 1.6 : +(S.lh + 0.15).toFixed(2);
      save("settings", S); document.documentElement.style.setProperty("--lh", S.lh);
    };
    $("#rdwBtn").onclick = (e) => { e.currentTarget.textContent = "版心·" + cycleLayout(); };
    $("#vhitBtn").onclick = () => { S.vhit = !S.vhit; save("settings", S); viewReader(a.id); };
    $("#doneBtn").onclick = () => finishRead(a);
    $(".reader").addEventListener("click", (e) => {
      // 正在划词时不要把标记弹窗顶出来
      const sel = window.getSelection();
      if (sel && !sel.isCollapsed && sel.toString().trim()) return;
      const vb = e.target.closest(".vhit");
      if (vb) { showWord(vb.dataset.w || vb.textContent, null, vb.getBoundingClientRect()); return; }
      const hl = e.target.closest(".hl");
      if (hl) openHlPop(hl, a);
    });
  }
  /* 这两个监听挂在 document 上，只能挂一次；以前写在 bindReaderEvents 里，
     每进一篇就多一份，选中与 Esc 会重复触发。 */
  document.addEventListener("mouseup", onSelect);
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") { closePop(); closeSel(); } });

  let selInfo = null;
  function onSelect(e) {
    // 点工具条和弹窗上的按钮，本身会把选区清掉，这时候不能当成「取消选中」
    if (e && e.target && e.target.closest && e.target.closest("#selbar, #pop")) return;
    if (!$("#art")) return;
    const sel = window.getSelection();
    const txt = sel ? sel.toString().trim() : "";
    // 选完又点了一下空白处：选区没了就立刻收起，别留在页面上挡字
    if (!sel || sel.isCollapsed || !txt) { closeSel(); closePop(); return; }
    const node = sel.anchorNode;
    const p = node && (node.nodeType === 1 ? node : node.parentElement).closest("p[data-i]");
    if (!p) { closeSel(); return; }
    const range = sel.getRangeAt(0);
    if (!p.contains(range.startContainer) || !p.contains(range.endContainer)) { closeSel(); return; }
    const s = offIn(p, range.startContainer, range.startOffset);
    const e2 = offIn(p, range.endContainer, range.endOffset);
    selInfo = { p: +p.dataset.i, s: Math.min(s, e2), e: Math.max(s, e2), text: txt };
    placeSelBar(range.getBoundingClientRect());
  }
  function placeSelBar(r) {
    const bar = $("#selbar");
    closePop();                       // 批注弹窗和工具条会压在一起，划词时先让弹窗让位
    selInfo.rect = r;
    bar.classList.add("show");
    const bw = bar.offsetWidth || 260, bh = bar.offsetHeight || 40;
    bar.style.left = Math.max(8, Math.min(innerWidth - bw - 8, r.left + r.width / 2 - bw / 2)) + "px";
    let top = r.top - bh - 10;
    if (top < 8) top = r.bottom + 10;                 // 贴着顶部就翻到下面
    bar.style.top = Math.min(innerHeight - bh - 8, top) + "px";
    bar.querySelectorAll("[data-c]").forEach((b) => (b.onclick = () => addHl("", b.dataset.c)));
    bar.querySelectorAll("[data-t]").forEach((b) => (b.onclick = () => addHl(b.dataset.t, "")));
    bar.querySelector('[data-a="word"]').onclick = () => {
      const s = selInfo;
      closeSel();
      showWord(s.text, s, s.rect);
    };
    bar.querySelector('[data-a="vocab"]').onclick = addSelWord;
    bar.querySelector('[data-a="card"]').onclick = () => { addCard(selInfo.text, readArticle); closeSel(); toast("已存入论点卡"); };
  }
  /* 工具条上的「＋生词」：只收一个词，收了就把这篇里的这个词框出来 */
  function addSelWord() {
    const raw = selInfo.text.trim();
    const w = raw.replace(/^[^A-Za-z]+|[^A-Za-z]+$/g, "");
    if (!w) return;
    if (/\s/.test(w)) { toast("生词本按单个词收，选中一个词再加"); return; }
    loadDict().then(() => {
      const e = lookup(w);
      if (!e) { toast("内置词典里没有这个词，可能是专有名词"); return; }
      const ctx = selInfo ? sentenceAt(readArticle.body[selInfo.p], selInfo.s) : "";
      addVocab(e, ctx, readArticle);
      closeSel(); window.getSelection().removeAllRanges();
    });
  }
  function offIn(root, node, off) {
    const r = document.createRange();
    r.selectNodeContents(root);
    r.setEnd(node, off);
    return r.toString().length;
  }
  function closeSel() { selInfo = null; const b = $("#selbar"); if (b) b.classList.remove("show"); }

  /* style 为空表示底色高亮，用 color 上色；"u" 下划线、"s" 删除线 */
  function addHl(style, color) {
    if (!selInfo) return;
    const a = readArticle;
    const arr = HL[a.id] || (HL[a.id] = []);
    arr.push({ p: selInfo.p, s: selInfo.s, e: selInfo.e, c: color || "y", t: style || "", note: "", ts: now() });
    save("hl", HL);
    renderPara(a, selInfo.p);
    closeSel(); window.getSelection().removeAllRanges();
  }

  /* ---------------- 词典弹窗 ---------------- */
  function showWord(raw, info, rect) {
    const w = (raw || "").trim().replace(/^[^A-Za-z]+|[^A-Za-z]+$/g, "");
    if (!w) return;
    const pop = $("#pop");
    pop.classList.add("show");
    pop.innerHTML = `<div class="w">${esc(w)}</div><div class="none">词典加载中…</div>`;
    placePop(pop, rect);
    loadDict().then(() => {
      const e = lookup(w);
      const ctx = info && readArticle ? sentenceAt(readArticle.body[info.p], info.s) : "";
      if (!e) {
        pop.innerHTML = `<div class="w">${esc(w)}</div>
          <div class="none">内置词典里没有这个词（可能是专有名词或超纲词）。</div>
          <div class="acts"><button id="pEudic">用欧路查</button><button id="pCopy">复制</button><button id="pClose">关闭</button></div>`;
      } else {
        const tags = e.tags.map((t) => tagLabel[t]).filter(Boolean).slice(0, 3);
        const inBook = !!VOCAB[e.word];
        pop.innerHTML = `<div class="w">${esc(e.word)}<span class="ph">${esc(e.phon || "")}</span></div>
          ${tags.length ? `<div style="margin:6px 0 2px">${tags.map((t) => `<span class="chip lvl">${t}</span>`).join(" ")}</div>` : ""}
          <div class="tr">${esc(e.trans)}</div>
          ${ctx ? `<div class="ctx">${esc(ctx)}</div>` : ""}
          <div class="acts">
            <button id="pAdd" class="${inBook ? "" : "primary"}">${inBook ? "已在生词本" : "＋ 生词本"}</button>
            <button id="pEudic">欧路</button>
            <button id="pCopy">复制</button>
            <button id="pClose">关闭</button>
          </div>`;
        $("#pAdd").onclick = () => { addVocab(e, ctx, readArticle); closePop(); };
      }
      $("#pEudic").onclick = () => { location.href = "eudic://lp-dict/" + encodeURIComponent(w); };
      $("#pCopy").onclick = () => { navigator.clipboard.writeText(w); toast("已复制"); };
      $("#pClose").onclick = closePop;
      lookedUp++;
      const d = today();
      seen[d] = seen[d] || { n: 0, words: 0 };
      seen[d].n++; push("seen", seen);
    });
  }
  function placePop(pop, rect) {
    const w = 320, h = 240;
    let x = rect.left + rect.width / 2 - w / 2;
    let y = rect.bottom + 10;
    x = Math.max(10, Math.min(innerWidth - w - 10, x));
    if (y + h > innerHeight - 20) y = Math.max(10, rect.top - h - 10);
    pop.style.left = x + "px"; pop.style.top = y + "px";
  }
  function closePop() { const p = $("#pop"); if (p) p.classList.remove("show"); }

  function sentenceAt(text, idx) {
    let s = idx, e = idx;
    while (s > 0 && !/[.!?]/.test(text[s - 1])) s--;
    while (e < text.length && !/[.!?]/.test(text[e])) e++;
    return text.slice(s, Math.min(text.length, e + 1)).trim().slice(0, 220);
  }

  function openHlPop(el, a) {
    const p = +el.dataset.p, s = +el.dataset.s, e = +el.dataset.e;
    const h = (HL[a.id] || []).find((x) => x.p === p && x.s === s && x.e === e);
    if (!h) return;
    const pop = $("#pop");
    pop.classList.add("show");
    const txt = a.body[p].slice(s, e);
    const cls = h.t === "u" ? "u" : h.t === "s" ? "st" : (h.c || "y");
    pop.innerHTML = `<div class="tr"><span class="hl ${cls}">${esc(txt)}</span></div>
      <div class="hlstyle">
        <button data-ht="" class="${!h.t ? "on" : ""}">底色</button>
        <button data-ht="u" class="${h.t === "u" ? "on" : ""}">下划线</button>
        <button data-ht="s" class="${h.t === "s" ? "on" : ""}">删除线</button>
      </div>
      <input id="noteIn" placeholder="写点批注…" value="${esc(h.note || "")}" style="width:100%;margin-bottom:10px">
      <div class="acts"><button id="hSave" class="primary">保存</button><button id="hDel">删除标记</button><button id="hClose">关闭</button></div>`;
    placePop(pop, el.getBoundingClientRect());
    $$("[data-ht]", pop).forEach((b) => (b.onclick = () => {
      h.t = b.dataset.ht;
      if (!h.t && !h.c) h.c = "y";
      save("hl", HL); renderPara(a, p);
      const again = $(`#art p[data-i="${p}"] .hl[data-s="${s}"][data-e="${e}"]`);
      closePop();
      if (again) openHlPop(again, a);
    }));
    $("#hSave").onclick = () => { h.note = $("#noteIn").value.trim(); save("hl", HL); renderPara(a, p); closePop(); };
    $("#hDel").onclick = () => { HL[a.id] = (HL[a.id] || []).filter((x) => x !== h); save("hl", HL); renderPara(a, p); closePop(); };
    $("#hClose").onclick = closePop;
    setTimeout(() => $("#noteIn") && $("#noteIn").focus(), 50);
  }

  /* ---------------- 生词本 ---------------- */
  function addVocab(e, ctx, a) {
    VOCAB[e.word] = {
      w: e.word, phon: e.phon || "", trans: e.trans, tags: e.tags,
      ctx: ctx || "", aid: a ? a.id : "", title: a ? a.title : "",
      src: a ? a.source : "", ts: now(),
    };
    save("vocab", VOCAB);
    const n = Object.keys(VOCAB).length;
    toast(`已加入生词本 · 共 ${n} 词`);
    const d = today();
    LOG[d] = LOG[d] || { words: 0, ms: 0, arts: 0, new: 0 };
    LOG[d].new = (LOG[d].new || 0) + 1;
    push("log", LOG);
    // 收完立刻把这篇里所有同形词都框出来，不用等重新进页面
    if (readArticle && $("#art")) readArticle.body.forEach((_, i) => renderPara(readArticle, i));
  }

  function viewVocab() {
    const list = Object.values(VOCAB).sort((a, b) => b.ts - a.ts);
    const tags = ["cet6", "ielts", "ky", "toefl"];
    const cur = sessionStorage.getItem("vtag") || "";
    const shown = cur ? list.filter((v) => v.tags.includes(cur)) : list;
    document.body.innerHTML = `${navBar("/vocab")}
    <div class="wrap page">
      <h1>生词本</h1>
      <p class="sub">共 ${list.length} 词 · 点词可回看原句，导出后可导入欧路或 Anki</p>
      <div class="row">
        <button class="${!cur ? "primary" : ""}" data-t="">全部</button>
        ${tags.map((t) => `<button class="${cur === t ? "primary" : ""}" data-t="${t}">${tagLabel[t]} ${list.filter((v) => v.tags.includes(t)).length}</button>`).join("")}
        <span style="flex:1"></span>
        <select id="expSel">
          <option value="xlsx">导出 Excel (CSV)</option>
          <option value="momo">导出墨墨词单 (.txt)</option>
          <option value="eudic">导出欧路生词本 (.txt)</option>
          <option value="anki">导出 Anki (.txt)</option>
          <option value="md">导出 Markdown</option>
        </select>
        <button class="primary" id="expBtn">导出</button>
      </div>
      ${shown.length ? `<table class="tbl">
        <thead><tr><th style="width:130px">词</th><th>释义</th><th style="width:34%">原句</th><th style="width:56px"></th></tr></thead>
        <tbody>${shown.map((v) => `<tr>
          <td><div class="w">${esc(v.w)}</div><div style="font-size:11.5px;color:var(--ink3)">${esc(v.phon || "")}</div>
          ${v.tags.includes("cet6") ? '<span class="chip lvl" style="margin-top:4px">六级</span>' : v.tags.includes("ielts") ? '<span class="chip lvl" style="margin-top:4px">雅思</span>' : ""}</td>
          <td class="tr2">${esc(v.trans)}</td>
          <td class="ctx" title="${esc(v.ctx)}">${esc(v.ctx || "")}</td>
          <td><button class="ghost" data-del="${esc(v.w)}" title="删除">✕</button></td>
        </tr>`).join("")}</tbody></table>` : `<div class="empty">还没有生词。阅读时选中单词，点工具条上的「＋生词」。</div>`}
    </div>`;
    bindChrome();
    $$("[data-t]").forEach((b) => (b.onclick = () => { sessionStorage.setItem("vtag", b.dataset.t); viewVocab(); }));
    $$("[data-del]").forEach((b) => (b.onclick = () => {
      delete VOCAB[b.dataset.del]; save("vocab", VOCAB); viewVocab();
    }));
    $("#expBtn").onclick = () => exportVocab($("#expSel").value, shown);
  }

  /* ---------------- 导出 ---------------- */
  function dl(name, text, type) {
    const blob = new Blob([text], { type: type || "text/plain;charset=utf-8" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob); a.download = name; a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 4000);
  }
  function exportVocab(kind, list) {
    if (!list.length) return toast("没有可导出的词");
    const d = today().replace(/-/g, "");
    if (kind === "xlsx") {
      const rows = [["单词", "音标", "释义", "考试标签", "原句", "出处", "收藏日期"]];
      list.forEach((v) => rows.push([v.w, v.phon, v.trans, v.tags.map((t) => tagLabel[t] || t).join("/"),
        v.ctx, v.title, new Date(v.ts).toISOString().slice(0, 10)]));
      const csv = "\ufeff" + rows.map((r) => r.map((c) => `"${String(c == null ? "" : c).replace(/"/g, '""')}"`).join(",")).join("\r\n");
      dl(`生词本_${d}.csv`, csv, "text/csv;charset=utf-8");
    } else if (kind === "eudic") {
      const txt = list.map((v) => `${v.w}\t${v.trans.replace(/\s+/g, " ")}`).join("\r\n");
      dl(`欧路生词本_${d}.txt`, "\ufeff" + txt, "text/plain;charset=utf-8");
      toast("手机欧路：生词本 → + → 从文件导入");
    } else if (kind === "momo") {
      // 墨墨的自定义词单只认词，释义由它自己按词库匹配，带释义反而可能串行
      const txt = list.map((v) => v.w).join("\r\n");
      dl(`墨墨词单_${d}.txt`, "\ufeff" + txt, "text/plain;charset=utf-8");
      toast("墨墨：我的 → 自定义单词本 → 导入，选这个 txt");
    } else if (kind === "anki") {
      const head = "#separator:tab\n#html:true\n#columns:Front\tBack\n";
      const txt = head + list.map((v) => `${v.w}\t${esc(v.phon ? `[${v.phon}] ` : "")}${esc(v.trans)}<br><i>${esc(v.ctx || "")}</i>`).join("\n");
      dl(`Anki导词_${d}.txt`, txt, "text/plain;charset=utf-8");
      toast("Anki：文件 → 导入 → 选这个 txt");
    } else {
      const md = list.map((v) => `## ${v.w}\n\n- 音标：${v.phon || "-"}\n- 释义：${v.trans}\n- 标签：${v.tags.map((t) => "#" + (tagLabel[t] || t)).join(" ")}\n${v.ctx ? `- 原句：> ${v.ctx}\n` : ""}- 出处：${v.title || ""}\n`).join("\n");
      dl(`生词本_${d}.md`, `---\ntags: [生词本]\ncreated: ${today()}\n---\n\n${md}`, "text/markdown;charset=utf-8");
    }
  }

  /* ---------------- 论点卡 ---------------- */
  function addCard(text, a) {
    CARDS.unshift({ id: now(), quote: text.trim().slice(0, 400), aid: a ? a.id : "", title: a ? a.title : "", topic: a ? a.topic : "", tag: "", ts: now() });
    save("cards", CARDS);
  }
  function viewCards() {
    document.body.innerHTML = `${navBar("/cards")}
    <div class="wrap page">
      <h1>论点卡</h1>
      <p class="sub">阅读时选中句子，点工具条上的「★论点」存进来。写作文时按话题翻，比空想例子快。</p>
      <div class="row">
        <input id="q" placeholder="搜句子 / 出处" style="flex:1;min-width:200px">
        <input id="qt" placeholder="话题标签，如 城市化" style="width:150px">
        <button id="addManual">手动添加</button>
      </div>
      ${CARDS.length ? `<div class="list">${CARDS.map((c) => `<div class="acard">
        <div class="body">
          <h3 style="font-size:16.5px">“${esc(c.quote)}”</h3>
          <div class="meta">
            ${c.tag ? `<span class="chip lvl">${esc(c.tag)}</span>` : ""}
            <span class="chip">${esc(c.topic || "未分类")}</span>
            <span>${esc(c.title || "手动")}</span>
            <a href="#/read/${c.aid}">回到原文</a>
          </div>
        </div>
        <div class="side"><button class="ghost" data-del="${c.id}">✕</button></div>
      </div>`).join("")}</div>` : `<div class="empty">还没有论点卡。读到好句子，选中后点工具条上的「★论点」。</div>`}
    </div>`;
    bindChrome();
    $$("[data-del]").forEach((b) => (b.onclick = () => { CARDS = CARDS.filter((c) => String(c.id) !== b.dataset.del); save("cards", CARDS); viewCards(); }));
    $("#addManual").onclick = () => { const q = prompt("粘贴一句观点原文："); if (q) { addCard(q, null); viewCards(); } };
  }

  /* ---------------- 周报 ---------------- */
  function viewStats() {
    const days = [...Array(7)].map((_, i) => {
      const d = new Date(); d.setDate(d.getDate() - (6 - i));
      return d.toISOString().slice(0, 10);
    });
    const tot = days.reduce((acc, d) => {
      const x = LOG[d] || {};
      acc.words += x.words || 0; acc.ms += x.ms || 0; acc.arts += x.arts || 0; acc.new += x.new || 0;
      return acc;
    }, { words: 0, ms: 0, arts: 0, new: 0 });
    const maxW = Math.max(1, ...days.map((d) => (LOG[d] || {}).words || 0));
    const all = Object.keys(VOCAB).length;
    const c6 = Object.values(VOCAB).filter((v) => v.tags.includes("cet6")).length;
    const il = Object.values(VOCAB).filter((v) => v.tags.includes("ielts")).length;
    document.body.innerHTML = `${navBar("/stats")}
    <div class="wrap page">
      <h1>最近七天</h1>
      <p class="sub">只看自己有没有在推进，不做排行榜。</p>
      <div class="stat">
        <div class="box"><div class="n">${tot.arts}</div><div class="l">篇</div></div>
        <div class="box"><div class="n">${tot.words.toLocaleString()}</div><div class="l">词</div></div>
        <div class="box"><div class="n">${Math.round(tot.ms / 60000)}</div><div class="l">分钟</div></div>
        <div class="box"><div class="n">${tot.new}</div><div class="l">新增生词</div></div>
      </div>
      <div class="bars">
        ${days.map((d) => {
          const w = (LOG[d] || {}).words || 0;
          return `<div class="bar"><span class="t">${d.slice(5)}</span>
            <span class="track"><span class="fill" style="width:${(w / maxW) * 100}%"></span></span>
            <span style="width:52px;text-align:right;color:var(--ink3)">${w}</span></div>`;
        }).join("")}
      </div>
      <div class="section-t">生词本构成</div>
      <p class="sub">共 ${all} 词，其中六级词 ${c6}、雅思词 ${il}。按每天新收 8 个词算，墨墨 4900 的额度够用 ${Math.round(4900 / 8 / 30)} 个月——所以先别急着扩容。</p>
    </div>`;
    bindChrome();
  }

  /* ---------------- 设置 ---------------- */
  function viewSettings() {
    const topics = ["科技", "科学", "社会", "经济", "环境", "健康"];
    const sum = Object.values(S.weights).reduce((a, b) => a + b, 0);
    document.body.innerHTML = `${navBar("/settings")}
    <div class="wrap page settings">
      <h1>设置</h1>
      <p class="sub">改动即时生效，存在这台机器上。</p>
      <div class="field">
        <label>用途</label>
        <div class="seg" id="sPurpose">
          <button data-v="cet6" class="${S.purpose === "cet6" ? "on" : ""}">六级</button>
          <button data-v="ielts" class="${S.purpose === "ielts" ? "on" : ""}">雅思</button>
        </div>
        <div class="hint">切换用途会把下面的题材配比重置成对应预置。</div>
      </div>
      <div class="field">
        <label>难度</label>
        <div class="seg" id="sLevel">
          ${["B1", "B2", "C1"].map((l) => `<button data-v="${l}" class="${S.level === l ? "on" : ""}">${l}</button>`).join("")}
        </div>
        <div class="hint">B1 生词率约 5%，B2 约 8–10%，C1 约 12% 以上。近一周查词率会自动微调推荐（大于 8% 降一档，小于 3% 升一档）。</div>
      </div>
      <div class="field">
        <label>每天读多久</label>
        <div class="seg" id="sMin">
          ${[5, 10, 15, 20, 30].map((m) => `<button data-v="${m}" class="${S.minutes === m ? "on" : ""}">${m} 分钟</button>`).join("")}
        </div>
      </div>
      <div class="field">
        <label>题材配比 <span style="color:var(--ink3);font-weight:400">（合计 ${sum}%）</span></label>
        ${topics.map((t) => `<div class="wrow"><span class="nm">${t}</span>
          <input type="range" min="0" max="50" step="5" value="${S.weights[t] || 0}" data-topic="${t}">
          <span class="val">${S.weights[t] || 0}%</span></div>`).join("")}
        <div class="hint">六级偏社会议论，雅思偏学术说明。库里现在科学类最多，科技类偏少，权重差别太大会选不满。</div>
      </div>
      <div class="field">
        <label>生词重逢</label>
        <div class="seg" id="sVhit">
          <button data-v="1" class="${S.vhit ? "on" : ""}">开</button>
          <button data-v="0" class="${!S.vhit ? "on" : ""}">关</button>
        </div>
        <div class="hint">打开后，文章里凡是生词本中的词都会被框出来。关掉时，当前这篇里刚收的词仍会框。</div>
      </div>
      <div class="field">
        <label>版心宽度</label>
        <div class="seg" id="sRdw">
          ${[["wide", "宽"], ["full", "满宽"], ["mid", "适中"]].map(([v, t]) => `<button data-v="${v}" class="${S.rdw === v ? "on" : ""}">${t}</button>`).join("")}
        </div>
        <div class="hint">宽：随窗口铺开（默认，大屏最多 1440px）。满宽：真正贴到浏览器两边。适中：约 720px，一行 70 来个词，长时间读最省眼。</div>
      </div>
      <div class="field">
        <label>数据</label>
        <div class="row">
          <button id="expAll">导出全部数据备份</button>
          <button id="impAll">导入备份</button>
          <input type="file" id="impFile" accept=".json" style="display:none">
          <button class="ghost" id="resetBtn" style="color:#b4553f">清空本机数据</button>
        </div>
        <div class="hint">备份包含生词本、标记、论点卡和阅读记录。换电脑时导入即可。</div>
      </div>
    </div>`;
    bindChrome();
    $$("#sPurpose button").forEach((b) => (b.onclick = () => { S.purpose = b.dataset.v; S.weights = { ...PRESET[b.dataset.v] }; save("settings", S); viewSettings(); }));
    $$("#sLevel button").forEach((b) => (b.onclick = () => { S.level = b.dataset.v; save("settings", S); viewSettings(); }));
    $$("#sMin button").forEach((b) => (b.onclick = () => { S.minutes = +b.dataset.v; save("settings", S); viewSettings(); }));
    $$("#sVhit button").forEach((b) => (b.onclick = () => { S.vhit = b.dataset.v === "1"; save("settings", S); viewSettings(); }));
    $$("#sRdw button").forEach((b) => (b.onclick = () => { S.rdw = b.dataset.v; save("settings", S); applyLayout(); viewSettings(); }));
    $$('input[data-topic]').forEach((r) => {
      r.oninput = () => {
        S.weights[r.dataset.topic] = +r.value;
        r.nextElementSibling.textContent = r.value + "%";
        save("settings", S);
        const tot = Object.values(S.weights).reduce((a, b) => a + b, 0);
        const lab = $(".field label span");
        if (lab) lab.textContent = `（合计 ${tot}%）`;
      };
    });
    $("#expAll").onclick = () => dl(`观词渡备份_${today()}.json`,
      JSON.stringify({ settings: S, vocab: VOCAB, hl: HL, cards: CARDS, log: LOG, read: READ }, null, 1), "application/json");
    $("#impAll").onclick = () => $("#impFile").click();
    $("#impFile").onchange = (e) => {
      const f = e.target.files[0]; if (!f) return;
      const fr = new FileReader();
      fr.onload = () => {
        try {
          const d = JSON.parse(fr.result);
          if (d.settings) { S = Object.assign(defaultSettings(), d.settings); save("settings", S); }
          if (d.vocab) { VOCAB = d.vocab; save("vocab", VOCAB); }
          if (d.hl) { HL = d.hl; save("hl", HL); }
          if (d.cards) { CARDS = d.cards; save("cards", CARDS); }
          if (d.log) { LOG = d.log; save("log", LOG); }
          if (d.read) { READ = d.read; save("read", READ); }
          toast("导入完成"); viewSettings();
        } catch (err) { toast("文件解析失败"); }
      };
      fr.readAsText(f);
    };
    $("#resetBtn").onclick = () => {
      if (!confirm("会清空本机的生词本、标记、论点卡和记录，确定？")) return;
      Object.keys(localStorage).filter((k) => k.startsWith(KEY)).forEach((k) => localStorage.removeItem(k));
      location.reload();
    };
  }

  /* ---------------- 读完 ---------------- */
  function finishRead(a) {
    const ms = now() - readStart;
    const d = today();
    LOG[d] = LOG[d] || { words: 0, ms: 0, arts: 0, new: 0 };
    LOG[d].words += a.words; LOG[d].ms += ms; LOG[d].arts += 1;
    if (!READ.includes(a.id)) READ.push(a.id);
    delete POS[a.id];
    seen[d] = seen[d] || { n: 0, words: 0 };
    seen[d].words += a.words;
    save("log", LOG); save("read", READ); save("pos", POS);
    toast(`记下了：${a.words} 词 · ${Math.max(1, Math.round(ms / 60000))} 分钟`);
    setTimeout(() => (location.hash = "/"), 800);
  }

  /* ---------------- 杂项 ---------------- */
  let toastT;
  function toast(msg) {
    let t = $(".toast");
    if (!t) { t = document.createElement("div"); t.className = "toast"; document.body.appendChild(t); }
    t.textContent = msg; t.classList.add("show");
    clearTimeout(toastT); toastT = setTimeout(() => t.classList.remove("show"), 1900);
  }

  applyTheme();
  applyLayout();
  matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => { if (S.theme === "auto") applyTheme(); });
})();
