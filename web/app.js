/* Oversyte dashboard: tiny hash-routed SPA, no build step. */
(() => {
  "use strict";

  // ---------- helpers ----------
  const $ = (s, el = document) => el.querySelector(s);
  const $$ = (s, el = document) => [...el.querySelectorAll(s)];
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const app = $("#app");
  // static demo build (deploy/build_static_demo.py): data comes from demo.js, not a server
  const DEMO = !!window.OVERSYTE_DEMO;

  class AuthError extends Error {}

  async function api(path, opts = {}) {
    const init = { credentials: "same-origin", headers: {}, ...opts };
    if (opts.body && typeof opts.body !== "string") {
      init.body = JSON.stringify(opts.body);
      init.headers["Content-Type"] = "application/json";
    }
    const res = await fetch(path, init);
    if (res.status === 401 && path !== "/api/login") {
      state.me.authed = false;
      const next = encodeURIComponent(location.pathname + location.hash || "/");
      location.replace(`/auth/login?next=${next}`);
      throw new AuthError("Sign in required");
    }
    const data = res.headers.get("content-type")?.includes("json") ? await res.json() : null;
    if (!res.ok) throw new Error(data?.detail || `Request failed (${res.status})`);
    return data;
  }

  function toast(msg, opts = {}) {
    const t = $("#toast");
    t.textContent = msg;
    t.className = "toast" + (opts.alert ? " alert" : "");
    t.hidden = false;
    t.onclick = () => { t.hidden = true; opts.onClick?.(); };
    clearTimeout(toast._t);
    toast._t = setTimeout(() => (t.hidden = true), opts.ms || 3500);
  }

  function ago(ts) {
    const s = Math.max(0, Date.now() / 1000 - ts);
    if (s < 45) return "just now";
    if (s < 3600) return `${Math.round(s / 60)} min ago`;
    if (s < 86400) return `${Math.round(s / 3600)} h ago`;
    return new Date(ts * 1000).toLocaleDateString(undefined, { month: "short", day: "numeric" });
  }
  const fullTime = (ts) => new Date(ts * 1000).toLocaleString(undefined,
    { weekday: "short", month: "short", day: "numeric", hour: "numeric", minute: "2-digit", second: "2-digit" });

  const STATUS_LABEL = { new: "Needs review", escalated: "Escalated", theft: "Theft", false_alarm: "Not theft", dismissed: "Dismissed" };
  const METHOD_LABEL = { pocket: "Pocket", bag: "Bag", waistband: "Waistband / clothing",
    waistband_or_clothing: "Waistband / clothing", walked_out_with_item: "Walked out with item", cash: "Cash", other: "Other" };
  const isOwner = () => state.me.role !== "staff";
  const suspicious = (ev) => ev.level === "review";

  const svg = (paths) => `<svg class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">${paths}</svg>`;
  const I = {
    alert: svg(`<path d="m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3"/><path d="M12 9v4"/><path d="M12 17h.01"/>`),
    check: svg(`<circle cx="12" cy="12" r="10"/><path d="m9 12 2 2 4-4"/>`),
    x: svg(`<circle cx="12" cy="12" r="10"/><path d="m15 9-6 6"/><path d="m9 9 6 6"/>`),
    eye: svg(`<path d="M2 12s3-7 10-7 10 7 10 7-3 7-10 7-10-7-10-7Z"/><circle cx="12" cy="12" r="3"/>`),
    download: svg(`<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><path d="m7 10 5 5 5-5"/><path d="M12 15V3"/>`),
    upload: svg(`<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><path d="m17 8-5-5-5 5"/><path d="M12 3v12"/>`),
    trash: svg(`<path d="M3 6h18"/><path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6"/><path d="M8 6V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2"/>`),
    phone: svg(`<rect x="5" y="2" width="14" height="20" rx="2"/><path d="M12 18h.01"/>`),
    chart: svg(`<path d="M3 3v18h18"/><path d="M18 17V9"/><path d="M13 17V5"/><path d="M8 17v-3"/>`),
    logout: svg(`<path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4"/><path d="m16 17 5-5-5-5"/><path d="M21 12H9"/>`),
    clock: svg(`<circle cx="12" cy="12" r="10"/><path d="M12 6v6l4 2"/>`),
    zap: svg(`<path d="M13 2 3 14h9l-1 8 10-12h-9l1-8z"/>`),
    send: svg(`<path d="m22 2-7 20-4-9-9-4Z"/><path d="M22 2 11 13"/>`),
    play: `<svg width="18" height="18" viewBox="0 0 24 24" fill="currentColor"><path d="M8 5.5v13a1 1 0 0 0 1.5.87l11-6.5a1 1 0 0 0 0-1.74l-11-6.5A1 1 0 0 0 8 5.5z"/></svg>`,
    chevron: svg(`<path d="m9 18 6-6-6-6"/>`),
    lock: svg(`<rect x="3" y="11" width="18" height="11" rx="2"/><path d="M7 11V7a5 5 0 0 1 10 0v4"/>`),
    store: svg(`<path d="M2 10l2-6h16l2 6z"/><path d="M4 10v10h16V10"/><path d="M10 20v-5h4v5"/>`),
    plus: svg(`<path d="M12 5v14"/><path d="M5 12h14"/>`),
    wifi: svg(`<path d="M5 12.55a11 11 0 0 1 14.08 0"/><path d="M1.42 9a16 16 0 0 1 21.16 0"/><path d="M8.53 16.11a6 6 0 0 1 6.95 0"/><path d="M12 20h.01"/>`),
    panel: svg(`<rect x="3" y="3" width="18" height="18" rx="2"/><path d="M9 3v18"/>`),
    home: svg(`<path d="M3 10.5 12 3l9 7.5"/><path d="M5 9.5V21h14V9.5"/>`),
    inbox: svg(`<path d="M22 12h-6l-2 3h-4l-2-3H2"/><path d="M5.45 5.11 2 12v6a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2v-6l-3.45-6.89A2 2 0 0 0 16.76 4H7.24a2 2 0 0 0-1.79 1.11z"/>`),
    grid: svg(`<rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/><rect x="14" y="14" width="7" height="7" rx="1"/>`),
    flask: svg(`<path d="M9 3h6"/><path d="M10 3v6L4.5 19a1.5 1.5 0 0 0 1.3 2h12.4a1.5 1.5 0 0 0 1.3-2L14 9V3"/>`),
    chevDown: svg(`<path d="m6 9 6 6 6-6"/>`),
    up: svg(`<path d="m18 15-6-6-6 6"/>`),
    down: svg(`<path d="m6 9 6 6 6-6"/>`),
    check2: svg(`<path d="M20 6 9 17l-5-5"/>`),
    x2: svg(`<path d="M18 6 6 18"/><path d="m6 6 12 12"/>`),
    userPlus: svg(`<path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M19 8v6"/><path d="M22 11h-6"/>`),
    flag: svg(`<path d="M4 22V4"/><path d="M4 15s1-1 4-1 5 2 8 2 4-1 4-1V3s-1 1-4 1-5-2-8-2-4 1-4 1"/>`),
    play2: svg(`<path d="m6 3 14 9-14 9V3z"/>`),
    zone: svg(`<path d="M3 7V5a2 2 0 0 1 2-2h2"/><path d="M17 3h2a2 2 0 0 1 2 2v2"/><path d="M21 17v2a2 2 0 0 1-2 2h-2"/><path d="M7 21H5a2 2 0 0 1-2-2v-2"/><rect x="7" y="7" width="10" height="10" rx="1"/>`),
  };
  const ICON = {
    logo: `<img src="/icon.svg" alt="">`,
    bell: svg(`<path d="M6 8a6 6 0 0 1 12 0c0 7 3 9 3 9H3s3-2 3-9"/><path d="M10.3 21a1.94 1.94 0 0 0 3.4 0"/>`),
    cam: svg(`<path d="m16 13 5.2 3.1a.5.5 0 0 0 .8-.4V8.3a.5.5 0 0 0-.8-.4L16 11"/><rect x="2" y="6" width="14" height="12" rx="2"/>`),
    gear: `<svg class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 0 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06A1.65 1.65 0 0 0 4.68 15a1.65 1.65 0 0 0-1.51-1H3a2 2 0 0 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06A1.65 1.65 0 0 0 9 4.68a1.65 1.65 0 0 0 1-1.51V3a2 2 0 0 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06A1.65 1.65 0 0 0 19.4 9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 0 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z"/></svg>`,
    shield: `<svg class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/><path d="m9 12 2 2 4-4"/></svg>`,
    back: `<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="m15 18-6-6 6-6"/></svg>`,
  };

  // ---------- state ----------
  const state = {
    me: { authed: false, store_name: "" },
    filter: "",
    unreviewed: 0,
    newestTs: 0,
    cleanup: [],
  };

  function cleanupView() {
    state.cleanup.forEach((fn) => { try { fn(); } catch (_) {} });
    state.cleanup = [];
    // close MJPEG connections
    $$("img[data-live]").forEach((img) => (img.src = ""));
  }

  // ---------- shell ----------
  const brandHTML = () => `<div class="brand"><img src="/brand/oversyte-logo-sm.png" alt="Oversyte"></div>`;
  // Camera features only show when at least one camera is switched on in config.yaml.
  const hasCams = () => (state.cams ? state.cams.total : state.me.cameras || 0) > 0;
  // Oversyte staff tools (Accuracy lab, the AI's view of the camera, timings). Customers never get
  // them; staff see the customer dashboard unless they switch them on in Settings (this browser only).
  const teamToolsOn = () => { try { return localStorage.getItem("oversyte-team-tools") === "1"; } catch (_) { return false; } };
  const team = () => !!state.me.lab && teamToolsOn();
  // ---------- time and text formatting (security staff need exact times) ----------
  // TODO: backend: a per-store timezone; until then, the browser's.
  const tzLabel = () => new Intl.DateTimeFormat("en-US", { timeZoneName: "short" }).formatToParts(new Date())
    .find((p) => p.type === "timeZoneName")?.value || "";
  const hms = (ts) => new Date(ts * 1000).toLocaleTimeString("en-GB", { hour12: false });
  const isToday = (ts) => new Date(ts * 1000).toDateString() === new Date().toDateString();
  const dayShort = (ts) => new Date(ts * 1000).toLocaleDateString("en-US", { month: "short", day: "numeric" });
  const stamp = (ts) => (isToday(ts) ? hms(ts) : `${dayShort(ts)} ${hms(ts)}`);
  const fullStamp = (ts) => `${new Date(ts * 1000).toLocaleDateString("en-US", { weekday: "short", month: "short", day: "numeric", year: "numeric" })} ${hms(ts)} ${tzLabel()}`;
  const dur = (s) => (s == null ? "—" : s < 60 ? `${Math.round(s)}s` : s < 3600 ? `${Math.round(s / 60)}m` : `${(s / 3600).toFixed(1)}h`);
  // proper capitalization for names typed in lower case ("jane smith" -> "Jane Smith")
  const nice = (s) => { s = String(s || "").trim(); return s && s === s.toLowerCase() ? s.replace(/(^|\s)\S/g, (c) => c.toUpperCase()) : s; };

  const QSTATUS = { new: "Open", escalated: "Escalated", theft: "Confirmed", false_alarm: "Dismissed", dismissed: "Dismissed" };
  const BEHAVIOR = { pocket: "Concealment · pocket", bag: "Concealment · bag", waistband: "Concealment · clothing",
    waistband_or_clothing: "Concealment · clothing", walked_out_with_item: "Walk-out with item", cash: "Cash theft", other: "Suspicious handling" };
  const behavior = (ev) => ev.is_test ? "Test alert" : BEHAVIOR[ev.region] || "Suspicious handling";
  const qpill = (ev) => ev.is_test ? `<span class="pill test">Test</span>`
    : `<span class="pill ${esc(ev.status)}">${QSTATUS[ev.status] || esc(ev.status)}</span>`;
  const confTag = (c) => `<span class="conf ${c}" title="Model confidence: ${c}"><i></i><i></i><i></i>${c === "high" ? "High" : c === "medium" ? "Med" : "Low"}</span>`;

  // ---------- theme (light / dark / system) and collapsible sidebar ----------
  const pref = (k, v) => { try { if (v === undefined) return localStorage.getItem(k); if (v === null) localStorage.removeItem(k); else localStorage.setItem(k, v); } catch (_) {} return null; };
  const applyTheme = () => { const t = pref("oversyte-theme"); if (t) document.documentElement.dataset.theme = t; else delete document.documentElement.dataset.theme; };
  applyTheme();

  // ---------- shell ----------
  const statusPillHTML = () => {
    const c = state.cams;
    if (!c) return `<span class="syspill" data-syspill><i class="sd"></i>Connecting…</span>`;
    if (!c.total) return `<span class="syspill" data-syspill><i class="sd"></i>No cameras</span>`;
    const tone = c.online === c.total ? "ok" : c.online ? "warn" : "bad";
    const rows = (c.list || []).map((x) => `<li><i class="sd ${x.connected ? "ok" : "bad"}"></i><span>${esc(x.name)}</span><small>${x.connected ? "Online" : "Offline"}</small></li>`).join("");
    return `<span class="syspill ${tone}" data-syspill tabindex="0"><i class="sd ${tone}"></i><b class="mono">${c.online}/${c.total}</b> cameras online
      <span class="pop"><b>Cameras</b><ul>${rows}</ul></span></span>`;
  };
  const sideStatus = () => DEMO ? "Recorded demo" : !hasCams() ? "Setup in progress"
    : !state.cams ? "Connecting…" : state.cams.online === state.cams.total ? `${state.cams.total} camera${state.cams.total === 1 ? "" : "s"} online`
    : `${state.cams.total - state.cams.online} offline`;
  const liveChip = statusPillHTML;  // older pages still call this
  const pageHead = (eyebrow, title, sub, right = "") => `
    <div class="page-head"><div>
      ${eyebrow ? `<div class="eyebrow">${eyebrow}</div>` : ""}<h1>${title}</h1>${sub ? `<p class="sub">${sub}</p>` : ""}
    </div>${right}</div>`;
  const PAGE_TITLE = { alerts: "Overview", incidents: "Incidents", live: "Live view", cameras: "Cameras",
    reports: "Reports", settings: "Settings", lab: "Accuracy lab" };
  const initials = (name) => nice(name || "?").split(/\s+/).map((w) => w[0]).slice(0, 2).join("").toUpperCase();

  function shell(tab, html) {
    const open = state.openCount || 0;
    const badge = open ? `<span class="dot">${open > 99 ? "99+" : open}</span>` : "";
    const link = (t, href, icon, label, extra = "") =>
      `<a href="${href}" data-nav="${t}" class="${tab === t ? "active" : ""}" title="${label}">${icon}<span>${label}</span>${extra}</a>`;
    const user = state.me.user || {};
    const store = esc(nice(state.me.store_name));
    document.body.classList.toggle("side-collapsed", pref("oversyte-side") === "collapsed");
    app.innerHTML = `
      <aside class="sidebar">
        <div class="side-top">${brandHTML()}<button class="iconbtn" id="sidetoggle" type="button" title="Collapse sidebar" aria-label="Collapse sidebar">${I.panel}</button></div>
        <div class="store-switch"><span class="avatar sq">${esc(initials(state.me.store_name))}</span>
          <div class="grow"><b>${store}</b><small><i class="sd ${state.cams && state.cams.total && state.cams.online < state.cams.total ? "warn" : "ok"}"></i><span id="side-status">${sideStatus()}</span></small></div></div>
        <nav class="nav">
          ${link("alerts", "#/", I.home, "Overview")}
          ${link("incidents", "#/incidents", I.inbox, "Incidents", badge)}
          ${link("live", "#/live", I.grid, "Live view")}
          ${link("cameras", "#/cameras", ICON.cam, "Cameras")}
          ${link("reports", "#/reports", I.chart, "Reports")}
          ${link("settings", "#/settings", ICON.gear, "Settings")}
          ${team() ? `<div class="nav-label">Internal</div>${link("lab", "#/lab", I.flask, "Accuracy lab")}` : ""}
        </nav>
        ${user.name ? `<a class="side-user" href="#/settings" title="${esc(nice(user.name))}"><span class="avatar">${esc(initials(user.name))}</span>
          <span class="grow"><b>${esc(nice(user.name))}</b><small>${esc(user.email || (isOwner() ? "Owner" : "Staff"))}</small></span></a>` : ""}
      </aside>
      <header class="topbar">${brandHTML(false)}${statusPillHTML()}</header>
      <main id="view">
        <div class="appbar">
          <div class="menu-wrap">
            <button class="storebtn" type="button" data-menu>${store}${I.chevDown}</button>
            <div class="menu" hidden><div class="menu-label">Store</div>
              <div class="menu-item on">${I.check2}${store}</div>
              <a class="menu-item" href="#/settings">Store settings</a></div>
          </div>
          <span class="crumb-sep">/</span><b class="crumb">${PAGE_TITLE[tab] || ""}</b>
          <span class="grow"></span>
          ${statusPillHTML()}
          <span class="clock mono" id="clock" title="Store local time">${hms(Date.now() / 1000)} ${tzLabel()}</span>
          <div class="menu-wrap">
            <button class="iconbtn" type="button" data-menu data-bell aria-label="Notifications">${ICON.bell}${open ? `<span class="bell-dot"></span>` : ""}</button>
            <div class="menu wide" hidden id="bellmenu"><div class="menu-label">Open incidents</div><div class="menu-body"><div class="skel-line"></div></div></div>
          </div>
          <div class="menu-wrap">
            <button class="userbtn" type="button" data-menu aria-label="Account"><span class="avatar">${esc(initials(user.name || "U"))}</span></button>
            <div class="menu" hidden>
              <div class="menu-head"><b>${esc(nice(user.name || "Signed in"))}</b><small>${esc(user.email || "")}</small></div>
              <a class="menu-item" href="#/settings">Settings</a>
              <div class="menu-label">Theme</div>
              <div class="seg mini" id="themeseg">${[["", "System"], ["light", "Light"], ["dark", "Dark"]].map(([v, l]) =>
                `<button type="button" data-theme-set="${v}" class="${(pref("oversyte-theme") || "") === v ? "active" : ""}">${l}</button>`).join("")}</div>
              <button class="menu-item danger" type="button" data-logout>Sign out</button>
            </div>
          </div>
        </div>
        <div id="page">${html}</div>
      </main>`;
    $("#sidetoggle").onclick = () => {
      const c = !document.body.classList.contains("side-collapsed");
      document.body.classList.toggle("side-collapsed", c);
      pref("oversyte-side", c ? "collapsed" : null);
    };
    return $("#page");
  }

  // menus: one open at a time, closed by clicking elsewhere or Esc
  document.addEventListener("click", async (e) => {
    const btn = e.target.closest("[data-menu]");
    const inMenu = e.target.closest(".menu");
    $$(".menu").forEach((m) => { if (!btn || m !== btn.nextElementSibling) { if (!inMenu || m !== inMenu) m.hidden = true; } });
    if (btn) {
      const m = btn.nextElementSibling;
      m.hidden = !m.hidden;
      if (!m.hidden && btn.hasAttribute("data-bell")) {
        try {
          const evs = await api("/api/events?view=open&limit=6");
          $(".menu-body", m).innerHTML = evs.length ? evs.map((ev) => `<a class="menu-item ev" href="#/incidents?open=${ev.id}">
            <span class="mono">${esc(ev.event_no)}</span><span class="grow">${esc(ev.camera_name)}<small>${esc(behavior(ev))}</small></span><span class="mono t">${stamp(ev.ts)}</span></a>`).join("")
            + `<a class="menu-foot" href="#/incidents">View all incidents →</a>` : `<div class="menu-empty">No open incidents</div>`;
        } catch (_) {}
      }
    }
    const t = e.target.closest("[data-theme-set]");
    if (t) { pref("oversyte-theme", t.dataset.themeSet || null); applyTheme(); $$("[data-theme-set]").forEach((b) => b.classList.toggle("active", b === t)); }
    if (e.target.closest("[data-logout]")) { await api("/api/logout", { method: "POST" }); state.me.authed = false; renderLogin(); }
  });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") $$(".menu").forEach((m) => (m.hidden = true)); });
  setInterval(() => { const c = $("#clock"); if (c) c.textContent = `${hms(Date.now() / 1000)} ${tzLabel()}`; }, 1000);

  // ---------- login ----------
  function renderLogin() {
    const next = encodeURIComponent(location.pathname + location.hash || "/");
    location.replace(`/auth/login?next=${next}`);
  }

  // ---------- alerts ----------
  const meter = (score) => {
    const p = Math.round(score * 100);
    return `<div class="conf">Confidence <div class="meter ${score >= 0.75 ? "high" : score >= 0.6 ? "mid" : ""}"><i style="width:${p}%"></i></div><b>${p}%</b></div>`;
  };
  const statusPill = (ev) => ev.is_test ? `<span class="pill test">Test</span>`
    : suspicious(ev) && ev.status === "new" ? `<span class="pill review">Suspicious</span>`
    : `<span class="pill ${esc(ev.status)}">${esc(STATUS_LABEL[ev.status])}</span>`;


  const greeting = () => {
    const h = new Date().getHours();
    return h < 12 ? "Good morning" : h < 18 ? "Good afternoon" : "Good evening";
  };

  // ----- overview pieces -----
  const shortDay = (iso) => new Date(iso + "T12:00:00").toLocaleDateString(undefined, { month: "short", day: "numeric" });

  /** 14-day alert bars: one series, recessive grid, per-bar hover tooltip. */
  function activityChart(daily, W = 420, H = 190) {
    const L = 22, R = 4, T = 10, B = 26;
    const max = Math.max(...daily.map((d) => d.alerts));
    const top = max <= 4 ? 4 : Math.ceil(max / 4) * 4;
    const slot = (W - L - R) / daily.length, bw = Math.min(14, slot * 0.55);
    const y = (v) => T + (H - T - B) * (1 - v / top);
    const today = daily.at(-1).date;
    let s = `<svg viewBox="0 0 ${W} ${H}" class="chart-svg" role="img" aria-label="Alerts per day, last 14 days">`;
    [0, top].forEach((t) => {
      s += `<line x1="${L}" x2="${W - R}" y1="${y(t)}" y2="${y(t)}" class="grid${t === 0 ? " base" : ""}"/>`
        + `<text x="${L - 6}" y="${y(t) + 4}" text-anchor="end" class="tick">${t}</text>`;
    });
    daily.forEach((d, i) => {
      const cx = L + slot * i + slot / 2, x = cx - bw / 2, y0 = y(0);
      if (d.alerts > 0) {
        const yt = y(d.alerts), r = Math.min(3, (y0 - yt) / 2);
        s += `<path class="bar" d="M${x} ${y0}V${yt + r}Q${x} ${yt} ${x + r} ${yt}H${x + bw - r}Q${x + bw} ${yt} ${x + bw} ${yt + r}V${y0}Z"/>`;
      }
      if (i === 0 || i === daily.length - 1 || i === Math.floor(daily.length / 2)) {
        s += `<text x="${cx}" y="${H - 6}" text-anchor="middle" class="tick">${d.date === today ? "Today" : shortDay(d.date)}</text>`;
      }
      s += `<rect class="hit" data-i="${i}" x="${L + slot * i}" y="${T}" width="${slot}" height="${H - T - B}"/>`;
    });
    return s + "</svg>";
  }

  /** Setup steps, in order. ok = done; act = link, "test", or null (done by the installer). */
  function setupSteps(o) {
    const s = [
      { ok: o.cameras.total > 0, title: "Connect cameras", act: "#/add-camera", btn: "Connect a camera" },
      { ok: o.cameras.total > 0 && !o.cameras.no_shelves, title: "Mark shelves", act: o.cameras.total ? "#/cameras" : null, btn: "Mark shelves" },
    ];
    if (team()) s.push({ ok: o.accuracy.catch_rate != null, title: "Measure accuracy", act: "#/lab", btn: "Open Accuracy lab" });
    return s;
  }

  /** Store status: one quiet line when running; a short checklist while setting up. */
  function heroHTML(o) {
    const c = o.cameras, plural = (n, w) => `${n} ${w}${n === 1 ? "" : "s"}`;
    if (!c.total || c.no_shelves) {
      const steps = [
        { ok: c.total > 0, title: "Connect a camera", text: "Use the cameras or recorder the store already has.", href: "#/add-camera", btn: "Connect camera" },
        { ok: c.total > 0 && !c.no_shelves, title: "Mark the shelves", text: "Outline the shelves each camera can see.", href: "#/cameras", btn: "Mark shelves" },
        { ok: false, title: "Oversyte starts watching", text: "Every shelf visit is reviewed, around the clock.", href: null },
      ];
      const next = steps.findIndex((x) => !x.ok);
      return `<section class="setup">
        <div class="setup-head"><div><h2>Set up ${esc(state.me.store_name)}</h2><p>${steps.filter((x) => x.ok).length} of 2 steps complete</p></div></div>
        ${steps.map((x, i) => `<div class="setup-row ${x.ok ? "done" : i === next ? "next" : ""}">
          <span class="num">${x.ok ? I.check : i + 1}</span>
          <div class="grow"><b>${x.title}</b><small>${x.text}</small></div>
          ${i === next && x.href ? `<a class="btn small primary" href="${x.href}">${x.btn}</a>` : ""}</div>`).join("")}
      </section>`;
    }
    const offline = c.total - c.online;
    const meta = `${plural(c.total, "camera")} · ${plural(o.zones, "shelf zone")} · AI review ${o.ai_review ? "on" : "off"}`;
    if (offline) {
      return `<section class="status warn"><span class="sdot"></span><b>${plural(offline, "camera")} offline</b>
        <span class="muted">Those areas aren't being watched. Check the camera's power and internet.</span>
        <span class="grow"></span><a class="textlink" href="#/cameras">Check cameras →</a></section>`;
    }
    return `<section class="status ok"><span class="sdot"></span><b>Protected</b><span class="muted">${meta}</span>
      <span class="grow"></span><a class="textlink" href="#/cameras">View cameras →</a></section>`;
  }

  // ==================== operations console ====================

  // ---------- KpiStrip ----------
  function deltaTag(cur, prev, fmt = (x) => x) {
    if (cur == null) return "";
    if (prev == null) return `<span class="kd">no prior data</span>`;
    if (!prev) return cur ? `<span class="kd up">new</span>` : `<span class="kd">no change</span>`;
    const pct = Math.round(((cur - prev) / prev) * 100);
    if (!pct) return `<span class="kd">no change</span>`;
    return `<span class="kd ${pct > 0 ? "up" : "down"}" title="Previous period: ${fmt(prev)}">${pct > 0 ? "▲" : "▼"} ${Math.abs(pct)}%</span>`;
  }

  function sparkline(values) {
    const W = 64, H = 20, max = Math.max(1, ...values);
    const pts = values.map((v, i) => `${((i / Math.max(1, values.length - 1)) * W).toFixed(1)},${(H - 2 - (v / max) * (H - 4)).toFixed(1)}`).join(" ");
    return `<svg class="spark" viewBox="0 0 ${W} ${H}" width="${W}" height="${H}" aria-hidden="true"><polyline points="${pts}"/></svg>`;
  }

  function kpiStripHTML(o) {
    const k = o?.kpis;
    const cell = (label, value, extra = "", cls = "") =>
      `<div class="kc ${cls}"><span class="kl">${label}</span><span class="kv"><b class="mono">${value}</b>${extra}</span></div>`;
    if (!k) return ["Open incidents", "Last 24h", "Last 7 days", "Confirmed thefts · 30d", "Avg. time to review"]
      .map((l) => cell(l, `<span class="skel-num"></span>`)).join("");
    const week = (o.daily || []).slice(-7).map((d) => d.alerts);
    return cell("Open incidents", k.open, k.open ? `<a class="kd link" href="#/incidents">Review →</a>` : `<span class="kd">queue clear</span>`, k.open ? "alert" : "")
      + cell("Last 24h", k.last_24h, deltaTag(k.last_24h, k.prev_24h))
      + cell("Last 7 days", k.last_7d, `${sparkline(week)}${deltaTag(k.last_7d, k.prev_7d)}`)
      + cell("Confirmed thefts · 30d", k.theft_30d, deltaTag(k.theft_30d, k.prev_theft_30d))
      + cell("Avg. time to review", dur(k.avg_review_s), deltaTag(k.avg_review_s, k.prev_avg_review_s, dur));
  }

  // ---------- CameraTile ----------
  function cameraTilesHTML(cams, { live = false } = {}) {
    if (!cams.length) {
      return `<div class="empty-sm">${ICON.cam}<b>No cameras connected</b><span>Connect the store's cameras to start monitoring.</span>
        <a class="btn small primary" href="#/add-camera">${I.plus}Add camera</a></div>`;
    }
    return cams.map((c) => {
      const fresh = c.connected && c.frame_age != null && c.frame_age < 5;
      const tone = !c.connected ? "bad" : !c.shelves ? "warn" : "ok";
      const label = !c.connected ? "Offline" : !c.shelves ? "No shelf zones" : "Monitoring";
      const src = live ? liveURL(c.id) : `/api/cameras/${encodeURIComponent(c.id)}/snapshot.jpg?t=${Date.now()}`;
      return `<a class="ctile" href="#/camera/${encodeURIComponent(c.id)}" title="${esc(c.name)} · ${label}">
        ${c.connected ? `<img ${live ? "data-live" : `data-snap="${esc(c.id)}"`} src="${src}" alt="">` : `<i class="ctile-off">${ICON.cam}<span>No signal</span></i>`}
        <span class="ctile-top">${fresh ? `<span class="livetag">LIVE</span>` : c.last_frame ? `<span class="tstag mono">${hms(c.last_frame)}</span>` : ""}
          ${c.open ? `<span class="cnt mono" title="${c.open} open incident${c.open === 1 ? "" : "s"}">${c.open}</span>` : ""}</span>
        <span class="ctile-bot"><i class="sd ${tone}"></i><b>${esc(c.name)}</b><small>${label}</small></span></a>`;
    }).join("");
  }

  // ---------- ActivityHeatmap: day x hour of day, last 7 days ----------
  function heatmapHTML(times) {
    const days = [...Array(7)].map((_, i) => { const d = new Date(); d.setHours(0, 0, 0, 0); d.setDate(d.getDate() - 6 + i); return d; });
    const grid = days.map(() => Array(24).fill(0));
    for (const ts of times) {
      const t = new Date(ts * 1000), di = days.findIndex((d) => t >= d && t < new Date(d.getTime() + 86400000));
      if (di >= 0) grid[di][t.getHours()] += 1;
    }
    const total = times.length, max = Math.max(1, ...grid.flat());
    const lvl = (n) => (!n ? 0 : n / max > 0.75 ? 4 : n / max > 0.5 ? 3 : n / max > 0.25 ? 2 : 1);
    const dname = (d, i) => (i === 6 ? "Today" : d.toLocaleDateString("en-US", { weekday: "short" }));
    return `<div class="heat ${total ? "" : "is-empty"}">
      ${grid.map((row, i) => `<span class="hd">${dname(days[i], i)}</span>${row.map((n, h) =>
        `<i class="h${lvl(n)}" title="${dname(days[i], i)} ${String(h).padStart(2, "0")}:00–${String((h + 1) % 24).padStart(2, "0")}:00 · ${n} incident${n === 1 ? "" : "s"}"></i>`).join("")}`).join("")}
      <span></span>${[0, 6, 12, 18].map((h) => `<span class="hh" style="grid-column:${h + 2} / span 6">${String(h).padStart(2, "0")}:00</span>`).join("")}
      ${total ? "" : `<div class="heat-empty">No incidents in this period</div>`}</div>
      <div class="heat-legend"><span>Fewer</span><i class="h1"></i><i class="h2"></i><i class="h3"></i><i class="h4"></i><span>More</span><span class="grow"></span><span class="mono">${total} in 7 days</span></div>`;
  }

  // ---------- SystemHealthList ----------
  function healthHTML(rows, aiOn) {
    if (!rows.length) return `<div class="empty-sm"><span>No cameras to report on yet.</span></div>`;
    return `<table class="htable"><thead><tr><th>Camera</th><th class="r">Uptime</th><th class="r">Last frame</th><th class="r">FPS</th><th class="r">AI</th></tr></thead><tbody>
      ${rows.map((c) => `<tr><td><i class="sd ${c.connected ? (c.shelves ? "ok" : "warn") : "bad"}"></i>${esc(c.name)}
          <small>${c.connected ? (c.shelves ? "Online" : "No shelf zones") : "Offline"}</small></td>
        <td class="r mono">${c.uptime != null ? `${c.uptime.toFixed(1)}%` : "—"}</td>
        <td class="r mono">${c.connected && c.frame_age != null ? (c.frame_age < 5 ? "live" : `${Math.round(c.frame_age)}s ago`) : c.last_frame ? hms(c.last_frame) : "—"}</td>
        <td class="r mono">${c.connected ? (c.fps || 0).toFixed(1) : "—"}</td>
        <td class="r"><span class="onoff ${aiOn && c.shelves ? "on" : ""}">${aiOn && c.shelves ? "On" : "Off"}</span></td></tr>`).join("")}
      </tbody></table>`;  // TODO: backend: stream bitrate
  }

  // ---------- IncidentQueue ----------
  const RANGES = { "24h": 86400, "7d": 7 * 86400, "30d": 30 * 86400, all: 0 };

  function incidentQueue(root, opts = {}) {
    const q = { view: opts.view || "open", camera: "", behavior: "", confidence: "", range: opts.range || "7d",
      selected: new Set(), rows: [], counts: null, seen: null, expanded: new Set(), more: false, error: null, loading: true };
    const limit = opts.limit || 25;
    let cams = [], alive = true;

    root.innerHTML = `
      <div class="qbar" id="qbar"></div>
      <div class="qtable" role="table" aria-label="Incidents">
        <div class="qhead" role="row"><span><input type="checkbox" id="qall" aria-label="Select all"></span><span>Clip</span><span>Event</span><span>Camera</span>
          <span>Behavior</span><span><span class="lg">Confidence</span><span class="sm" title="Confidence">Conf.</span></span><span>Time</span><span>Status</span></div>
        <div id="qrows"></div>
      </div>
      <button class="more" id="qmore" hidden>Load more</button>`;

    const params = (extra = {}) => {
      const p = new URLSearchParams();
      if (q.camera) p.set("camera", q.camera);
      if (q.behavior) p.set("behavior", q.behavior);
      if (q.confidence) p.set("confidence", q.confidence);
      if (RANGES[q.range]) p.set("since", Date.now() / 1000 - RANGES[q.range]);
      for (const [k, v] of Object.entries(extra)) p.set(k, v);
      return p;
    };
    const sel = (id, label, cur, options) => `<label class="fsel"><span class="sr">${label}</span><select data-f="${id}" aria-label="${label}">
      ${options.map(([v, l]) => `<option value="${v}" ${v === cur ? "selected" : ""}>${l}</option>`).join("")}</select></label>`;

    function renderBar() {
      const c = q.counts || {};
      const n = q.selected.size;
      $("#qbar", root).innerHTML = n ? `<div class="bulk"><b class="mono">${n}</b> selected
          <button class="btn small" data-bulk="theft">${I.check2}Confirm theft</button>
          <button class="btn small" data-bulk="false_alarm">${I.x2}Dismiss</button>
          <div class="menu-wrap"><button class="btn small" data-menu>${I.userPlus}Assign${I.chevDown}</button><div class="menu" hidden id="assignmenu"><div class="menu-empty">Loading…</div></div></div>
          <button class="btn small" data-export>${I.download}Export clips</button>
          <span class="grow"></span><button class="linkbtn small" data-clear>Clear selection</button></div>`
        : `<div class="seg tabs" role="tablist">${[["open", "Open"], ["confirmed", "Confirmed"], ["dismissed", "Dismissed"], ["all", "All"]].map(([v, l]) =>
            `<button role="tab" aria-selected="${q.view === v}" class="${q.view === v ? "active" : ""}" data-view="${v}">${l}<span class="mono n">${c[v] ?? "–"}</span></button>`).join("")}</div>
          <span class="grow"></span>
          ${sel("camera", "Camera", q.camera, [["", "All cameras"], ...cams.map((x) => [x.id, x.name])])}
          ${sel("behavior", "Behavior", q.behavior, [["", "All behaviors"], ["pocket", "Concealment · pocket"], ["bag", "Concealment · bag"],
            ["waistband_or_clothing", "Concealment · clothing"], ["walked_out_with_item", "Walk-out"], ["cash", "Cash theft"]])}
          ${sel("confidence", "Confidence", q.confidence, [["", "Any confidence"], ["high", "High"], ["medium", "Medium"], ["low", "Low"]])}
          ${sel("range", "Time range", q.range, [["24h", "Last 24 hours"], ["7d", "Last 7 days"], ["30d", "Last 30 days"], ["all", "All time"]])}`;
    }

    // near-duplicates: same camera, each within 5 minutes of the previous one
    function groups(rows) {
      const out = [];
      for (const ev of rows) {
        const g = out[out.length - 1];
        if (g && !ev.is_test && g[0].camera_id === ev.camera_id && g[g.length - 1].ts - ev.ts <= 300 && !g[0].is_test) g.push(ev);
        else out.push([ev]);
      }
      return out;
    }

    const thumb = (ev) => `<span class="qthumb" ${ev.thumb_url ? `style="background-image:url('${esc(ev.thumb_url)}')"` : ""} ${ev.clip_url ? `data-clip="${esc(ev.clip_url)}"` : ""}>
      ${ev.thumb_url ? "" : ICON.cam}${ev.clip_url ? `<span class="playmark">${I.play2}</span>` : ""}</span>`;

    const rowHTML = (ev, child = false) => `<div class="qrow ${child ? "child" : ""} ${q.seen && !q.seen.has(ev.id) ? "fresh" : ""} ${q.selected.has(ev.id) ? "sel" : ""}" role="row" tabindex="0" data-id="${ev.id}">
      <span class="c-chk"><input type="checkbox" data-pick="${ev.id}" ${q.selected.has(ev.id) ? "checked" : ""} aria-label="Select ${esc(ev.event_no)}"></span>
      <span class="c-clip">${thumb(ev)}</span>
      <span class="c-id mono">${esc(ev.event_no)}</span>
      <span class="c-cam"><b>${esc(ev.camera_name)}</b><small class="mono">${esc(ev.camera_id)}</small></span>
      <span class="c-beh">${esc(behavior(ev))}</span>
      <span class="c-conf">${ev.is_test ? "—" : confTag(ev.confidence)}</span>
      <span class="c-time mono" title="${esc(ago(ev.ts))} · ${esc(fullStamp(ev.ts))}">${stamp(ev.ts)}</span>
      <span class="c-st">${qpill(ev)}${ev.assignee ? `<small class="asg" title="Assigned to ${esc(nice(ev.assignee))}">${esc(initials(ev.assignee))}</small>` : ""}</span></div>`;

    function renderRows() {
      const box = $("#qrows", root);
      if (q.loading && !q.rows.length) { box.innerHTML = [...Array(6)].map(() => `<div class="qrow skel"><span></span><span><i class="sk sk-thumb"></i></span><span><i class="sk"></i></span><span><i class="sk"></i></span><span><i class="sk"></i></span><span><i class="sk short"></i></span><span><i class="sk short"></i></span><span><i class="sk short"></i></span></div>`).join(""); return; }
      if (q.error) { box.innerHTML = `<div class="qempty">${I.alert}<b>Couldn't load incidents</b><span>${esc(q.error)}</span><button class="btn small" data-retry>Retry</button></div>`; return; }
      if (!q.rows.length) {
        const msg = { open: ["No open incidents", "Nothing needs review right now."], confirmed: ["No confirmed thefts", "Incidents you confirm as theft appear here."],
          dismissed: ["Nothing dismissed", "Incidents marked as not theft appear here."], all: ["No incidents", "Nothing has been flagged in this period."] }[q.view];
        box.innerHTML = `<div class="qempty">${ICON.shield}<b>${msg[0]}</b><span>${msg[1]}</span></div>`;
        return;
      }
      box.innerHTML = groups(q.rows).map((g) => {
        if (g.length === 1) return rowHTML(g[0]);
        const key = g[0].id, open = q.expanded.has(key), first = g[g.length - 1], last = g[0];
        const conf = g.some((e) => e.confidence === "high") ? "high" : g.some((e) => e.confidence === "medium") ? "medium" : "low";
        const allSel = g.every((e) => q.selected.has(e.id));
        return `<div class="qrow group ${open ? "open" : ""}" role="row" data-group="${key}" tabindex="0">
            <span class="c-chk"><input type="checkbox" data-pickgroup="${key}" ${allSel ? "checked" : ""} aria-label="Select group"></span>
            <span class="c-clip">${thumb(last)}</span>
            <span class="c-id"><span class="gcount mono">${g.length} events</span></span>
            <span class="c-cam"><b>${esc(last.camera_name)}</b><small class="mono">${esc(last.camera_id)}</small></span>
            <span class="c-beh">${esc(behavior(last))}${g.some((e) => e.region !== last.region) ? " +" : ""}</span>
            <span class="c-conf">${confTag(conf)}</span>
            <span class="c-time mono" title="${esc(fullStamp(first.ts))} – ${esc(fullStamp(last.ts))}">${hms(first.ts).slice(0, 5)}–${hms(last.ts).slice(0, 5)}</span>
            <span class="c-st">${qpill(last)}<span class="caret">${I.chevDown}</span></span></div>`
          + (open ? g.map((e) => rowHTML(e, true)).join("") : "");
      }).join("");
    }

    async function load(append = false) {
      try {
        const before = append && q.rows.length ? { before: q.rows[q.rows.length - 1].ts } : {};
        const [rows, counts] = await Promise.all([
          api("/api/events?" + params({ view: q.view, limit, ...before })),
          append ? Promise.resolve(q.counts) : api("/api/events/counts?" + params()),
        ]);
        if (!alive) return;
        q.error = null;
        q.rows = append ? q.rows.concat(rows) : rows;
        q.counts = counts;
        q.more = rows.length === limit;
      } catch (e) {
        if (e instanceof AuthError) return;
        q.error = e.message;
      }
      q.loading = false;
      renderBar(); renderRows();
      if (!q.seen) q.seen = new Set();
      q.rows.forEach((r) => q.seen.add(r.id));
      $("#qmore", root).hidden = !q.more || !opts.paged;
      $("#qall", root).checked = q.rows.length > 0 && q.rows.every((r) => q.selected.has(r.id));
      opts.onLoad?.(q.rows);
    }
    const reset = () => { q.rows = []; q.loading = true; q.selected.clear(); q.expanded.clear(); renderBar(); renderRows(); load(); };

    // hover preview: the clip plays in the thumbnail
    root.addEventListener("mouseover", (e) => {
      const t = e.target.closest(".qthumb[data-clip]");
      if (!t || $("video", t)) return;
      t.insertAdjacentHTML("beforeend", `<video src="${t.dataset.clip}" muted autoplay loop playsinline></video>`);
    });
    root.addEventListener("mouseout", (e) => {
      const t = e.target.closest(".qthumb[data-clip]");
      if (t && !t.contains(e.relatedTarget)) $("video", t)?.remove();
    });

    root.addEventListener("change", (e) => {
      const f = e.target.dataset.f;
      if (f) { q[f] = e.target.value; reset(); return; }
      if (e.target.id === "qall") { q.rows.forEach((r) => (e.target.checked ? q.selected.add(r.id) : q.selected.delete(r.id))); renderBar(); renderRows(); return; }
      const pick = e.target.dataset.pick, pg = e.target.dataset.pickgroup;
      if (pick) { e.target.checked ? q.selected.add(pick) : q.selected.delete(pick); renderBar(); renderRows(); }
      if (pg) { const g = groups(q.rows).find((x) => x[0].id === pg); g.forEach((r) => (e.target.checked ? q.selected.add(r.id) : q.selected.delete(r.id))); renderBar(); renderRows(); }
    });

    root.addEventListener("click", async (e) => {
      if (e.target.closest("input, select, label.fsel, .menu")) {
        const a = e.target.closest("[data-assign]");
        if (a) {
          await api("/api/events/bulk", { method: "POST", body: { ids: [...q.selected], assignee: a.dataset.assign } });
          toast(a.dataset.assign ? `Assigned to ${nice(a.dataset.assign)}` : "Unassigned"); q.selected.clear(); load(); refreshBadge();
        }
        return;
      }
      const v = e.target.closest("[data-view]");
      if (v) { q.view = v.dataset.view; reset(); return; }
      if (e.target.closest("[data-retry]")) { reset(); return; }
      if (e.target.closest("[data-clear]")) { q.selected.clear(); renderBar(); renderRows(); return; }
      const b = e.target.closest("[data-bulk]");
      if (b) {
        const n = q.selected.size;
        await api("/api/events/bulk", { method: "POST", body: { ids: [...q.selected], status: b.dataset.bulk } });
        toast(`${n} incident${n === 1 ? "" : "s"} ${b.dataset.bulk === "theft" ? "confirmed as theft" : "dismissed"}`);
        q.selected.clear(); load(); refreshBadge(); return;
      }
      if (e.target.closest("[data-export]")) { location.href = `/api/export.zip?ids=${[...q.selected].join(",")}`; return; }
      if (e.target.closest("[data-menu]") && $("#assignmenu", root)) {
        try {
          const users = await teamList();
          $("#assignmenu", root).innerHTML = `<div class="menu-label">Assign to</div>${users.map((u) =>
            `<button class="menu-item" type="button" data-assign="${esc(u.name)}"><span class="avatar xs">${esc(initials(u.name))}</span>${esc(nice(u.name))}</button>`).join("")}
            <button class="menu-item" type="button" data-assign="">Unassign</button>`;
        } catch (_) {}
        return;
      }
      const g = e.target.closest("[data-group]");
      if (g) { q.expanded.has(g.dataset.group) ? q.expanded.delete(g.dataset.group) : q.expanded.add(g.dataset.group); renderRows(); return; }
      const r = e.target.closest(".qrow[data-id]");
      if (r) openIncident(r.dataset.id);
    });
    root.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && e.target.matches(".qrow[data-id]")) openIncident(e.target.dataset.id);
      if (e.key === "Enter" && e.target.matches(".qrow[data-group]")) e.target.click();
    });
    $("#qmore", root).onclick = () => load(true);

    // the drawer walks the incidents in the order they're listed (groups expanded)
    const order = () => groups(q.rows).flat().map((r) => r.id);
    function openIncident(id) {
      incidentDrawer(id, { order, onChange: () => { load(); refreshBadge(); } });
    }

    api("/api/cameras").then((c) => { cams = c; renderBar(); }).catch(() => {});
    renderBar(); renderRows(); load();
    if (opts.open) openIncident(opts.open);
    const t = setInterval(() => { if (!q.selected.size) load(); }, 8000);
    return { reload: load, stop: () => { alive = false; clearInterval(t); } };
  }

  let teamCache = null;
  const teamList = async () => (teamCache ||= await api("/api/users"));

  // ---------- IncidentDrawer ----------
  let drawerClose = null;
  async function incidentDrawer(id, nav = {}) {
    drawerClose?.(true);
    const wrap = document.createElement("div");
    wrap.className = "drawer-wrap";
    wrap.innerHTML = `<div class="drawer-scrim" data-close></div><aside class="drawer" role="dialog" aria-modal="true" aria-label="Incident">
      <div class="dr-body"><div class="dr-skel"><i class="sk" style="width:40%"></i><i class="sk sk-video"></i><i class="sk"></i><i class="sk" style="width:70%"></i></div></div></aside>`;
    document.body.appendChild(wrap);
    requestAnimationFrame(() => wrap.classList.add("in"));
    const prevFocus = document.activeElement;
    let ev;

    const close = (instant) => {
      document.removeEventListener("keydown", onKey);
      drawerClose = null;
      if (instant) wrap.remove(); else { wrap.classList.remove("in"); setTimeout(() => wrap.remove(), 180); }
      prevFocus?.focus?.();
    };
    drawerClose = close;
    state.cleanup.push(() => close(true));

    const move = (step) => {
      const ids = nav.order?.() || [];
      const i = ids.indexOf(ev?.id);
      const next = ids[i + step];
      if (next) incidentDrawer(next, nav);
      return !!next;
    };
    const act = async (status) => {
      await api(`/api/events/${ev.id}`, { method: "PATCH", body: { status } });
      toast(`${ev.event_no}: ${status === "theft" ? "confirmed as theft" : status === "false_alarm" ? "dismissed" : "escalated"}`);
      nav.onChange?.();
      if (!move(1)) render(await api(`/api/events/${ev.id}`));
    };
    function onKey(e) {
      if (e.target.matches("input, textarea, select")) { if (e.key === "Escape") e.target.blur(); return; }
      const k = e.key.toLowerCase();
      if (k === "escape") close();
      else if (k === "j") move(1);
      else if (k === "k") move(-1);
      else if (k === "c" && ev && !ev.is_test) act("theft");
      else if (k === "d" && ev && !ev.is_test) act("false_alarm");
      else if (k === "e" && ev && !ev.is_test) act("escalated");
      else return;
      e.preventDefault();
    }
    document.addEventListener("keydown", onKey);
    wrap.addEventListener("click", (e) => { if (e.target.closest("[data-close]")) close(); });

    function render(data) {
      ev = data;
      const verb = { theft: "Confirmed as theft", false_alarm: "Dismissed", dismissed: "Dismissed", escalated: "Escalated", new: "Reopened" }[ev.status];
      const audit = ev.reviewed_at && ev.status !== "new" ? `${verb} by ${esc(nice(ev.reviewed_by || "Store owner"))} · <span class="mono">${hms(ev.reviewed_at)}</span>${isToday(ev.reviewed_at) ? "" : ` · ${dayShort(ev.reviewed_at)}`}`
        : "Not reviewed yet";
      const ids = nav.order?.() || [], pos = ids.indexOf(ev.id);
      $(".drawer", wrap).innerHTML = `
        <header class="dr-head">
          <div class="grow"><div class="dr-id"><span class="mono">${esc(ev.event_no)}</span>${qpill(ev)}</div>
            <h2>${esc(behavior(ev))} · ${esc(ev.camera_name)}</h2></div>
          ${pos >= 0 ? `<span class="mono dr-pos">${pos + 1} / ${ids.length}</span>
            <button class="iconbtn" data-prev title="Previous (K)" ${pos <= 0 ? "disabled" : ""}>${I.up}</button>
            <button class="iconbtn" data-next title="Next (J)" ${pos >= ids.length - 1 ? "disabled" : ""}>${I.down}</button>` : ""}
          <button class="iconbtn" data-close title="Close (Esc)" aria-label="Close">${I.x2}</button>
        </header>
        <div class="dr-body">
          <div class="dr-player">${ev.clip_url ? `<video id="drv" src="${esc(ev.clip_url)}" controls autoplay muted playsinline ${ev.thumb_url ? `poster="${esc(ev.thumb_url)}"` : ""}></video>`
            : ev.thumb_url ? `<img src="${esc(ev.thumb_url)}" alt="">` : `<div class="noclip">No video for this incident</div>`}</div>
          ${ev.clip_url ? `<div class="tl" id="tl" title="Click to seek"><i class="tl-play" id="tlp"></i><i class="tl-mark" id="tlm"></i></div>
          <div class="tl-legend"><span><i class="tl-key"></i>Detection <span class="mono" id="tld">—</span></span><span class="mono" id="tlt">00:00 / 00:00</span></div>
          <div class="frames" id="frames">${[...Array(6)].map(() => `<i class="sk sk-frame"></i>`).join("")}</div>` : ""}
          <dl class="meta">
            <div><dt>Event ID</dt><dd class="mono">${esc(ev.event_no)}</dd></div>
            <div><dt>Detected</dt><dd class="mono">${esc(fullStamp(ev.ts))}</dd></div>
            <div><dt>Camera</dt><dd>${esc(ev.camera_name)} <span class="mono muted">${esc(ev.camera_id)}</span></dd></div>
            <div><dt>Zone</dt><dd>Shelf zone</dd></div>
            <div><dt>Behavior</dt><dd>${esc(behavior(ev))}</dd></div>
            <div><dt>Confidence</dt><dd>${ev.is_test ? "—" : `${confTag(ev.confidence)} <span class="mono muted">${Math.round(ev.score * 100)}%</span>`}</dd></div>
            <div><dt>Assignee</dt><dd><select id="dr-asg" aria-label="Assignee"><option value="">Unassigned</option></select></dd></div>
            <div><dt>Source</dt><dd>${ev.ai ? (ev.ai.error ? "Pose rules (AI review failed)" : "AI shelf-visit review") : ev.is_test ? "Test" : "Pose rules"}</dd></div>
          </dl>
          <section class="dr-sec"><h3>Model reasoning</h3><p>${esc(ev.ai?.description || ev.reason || "—")}</p></section>
          <section class="dr-sec"><h3>Notes</h3><textarea id="dr-notes" rows="3" placeholder="What happened, what staff did…">${esc(ev.notes || "")}</textarea></section>
          <p class="audit">${I.clock}${audit}</p>
        </div>
        <footer class="dr-foot">
          ${ev.is_test ? `<span class="muted small">Test alerts can't be reviewed.</span>` : `
          <button class="btn primary" data-act="theft">${I.check2}Confirm theft <kbd>C</kbd></button>
          <button class="btn" data-act="false_alarm">${I.x2}Dismiss <kbd>D</kbd></button>
          <button class="btn" data-act="escalated">${I.flag}Escalate <kbd>E</kbd></button>`}
          <span class="grow"></span>
          ${ev.clip_url ? `<a class="iconbtn" href="${esc(ev.clip_url)}" download="${esc(ev.event_no)}.mp4" title="Download clip">${I.download}</a>` : ""}
        </footer>
        <div class="dr-keys"><kbd>J</kbd><kbd>K</kbd> next / previous · <kbd>C</kbd> confirm · <kbd>D</kbd> dismiss · <kbd>E</kbd> escalate · <kbd>Esc</kbd> close</div>`;

      $(".drawer [data-prev]", wrap)?.addEventListener("click", () => move(-1));
      $(".drawer [data-next]", wrap)?.addEventListener("click", () => move(1));
      $$(".drawer [data-act]", wrap).forEach((b) => (b.onclick = () => act(b.dataset.act)));
      $("#dr-notes", wrap).onchange = async (e) => { await api(`/api/events/${ev.id}`, { method: "PATCH", body: { notes: e.target.value } }); toast("Notes saved"); };
      teamList().then((users) => {
        const s = $("#dr-asg", wrap);
        if (!s) return;
        s.innerHTML += users.map((u) => `<option value="${esc(u.name)}" ${u.name === ev.assignee ? "selected" : ""}>${esc(nice(u.name))}</option>`).join("");
        s.onchange = async () => { await api(`/api/events/${ev.id}`, { method: "PATCH", body: { assignee: s.value } }); toast(s.value ? `Assigned to ${nice(s.value)}` : "Unassigned"); nav.onChange?.(); };
      }).catch(() => {});
      $(".drawer [data-close]", wrap).focus();
      if (ev.clip_url) wirePlayer();
    }

    function wirePlayer() {
      const v = $("#drv", wrap), tl = $("#tl", wrap);
      const mm = (s) => `${String(Math.floor(s / 60)).padStart(2, "0")}:${String(Math.floor(s % 60)).padStart(2, "0")}`;
      v.addEventListener("loadedmetadata", () => {
        const d = v.duration || 1, at = Math.min(ev.detect_offset || 0, d);
        $("#tlm", wrap).style.left = `${(at / d) * 100}%`;
        $("#tld", wrap).textContent = mm(at);
        keyFrames(ev.clip_url, d, at);
      });
      v.addEventListener("timeupdate", () => {
        $("#tlp", wrap).style.width = `${(v.currentTime / (v.duration || 1)) * 100}%`;
        $("#tlt", wrap).textContent = `${mm(v.currentTime)} / ${mm(v.duration || 0)}`;
      });
      tl.addEventListener("click", (e) => { const r = tl.getBoundingClientRect(); v.currentTime = ((e.clientX - r.left) / r.width) * (v.duration || 0); });
    }

    // key frames: grabbed from the clip in the browser (around the detection moment)
    async function keyFrames(src, d, at) {
      const box = $("#frames", wrap);
      try {
        const times = [0.08, 0.3, 0.5, 0.7, 0.92].map((f) => f * d).concat(at).sort((a, b) => a - b);
        const v = document.createElement("video");
        v.muted = true; v.preload = "auto"; v.src = src;
        await new Promise((r, j) => { v.onloadeddata = r; v.onerror = j; });
        const c = document.createElement("canvas");
        c.width = 192; c.height = 108;
        const out = [];
        for (const t of times) {
          await new Promise((r) => { v.onseeked = r; v.currentTime = Math.min(t, d - 0.05); });
          c.getContext("2d").drawImage(v, 0, 0, c.width, c.height);
          out.push({ t, url: c.toDataURL("image/jpeg", 0.7) });
        }
        if (!wrap.isConnected) return;
        box.innerHTML = out.map((f) => `<button class="frame ${f.t === at ? "key" : ""}" data-t="${f.t}" title="Jump to ${f.t.toFixed(1)} s">
          <img src="${f.url}" alt=""><span class="mono">${f.t.toFixed(1)}s</span></button>`).join("");
        box.onclick = (e) => { const b = e.target.closest("[data-t]"); if (b) { const pv = $("#drv", wrap); pv.currentTime = +b.dataset.t; pv.pause(); } };
      } catch (_) { box.remove(); }
    }

    try { render(await api(`/api/events/${encodeURIComponent(id)}`)); }
    catch (e) { if (!(e instanceof AuthError)) $(".dr-body", wrap).innerHTML = `<div class="qempty">${I.alert}<b>Couldn't load this incident</b><span>${esc(e.message)}</span></div>`; }
  }

  // ---------- pages ----------
  async function overviewView() {
    const view = shell("alerts", `
      <div class="ph"><h1>Overview</h1><span class="ph-sub mono" id="ph-sub"></span><span class="grow"></span>
        ${DEMO ? "" : `<a class="btn small" href="#/add-camera">${I.plus}Add camera</a>`}</div>
      <div id="setup"></div>
      <div class="kstrip" id="kpis">${kpiStripHTML(null)}</div>
      <div class="ops">
        <section class="pnl"><div class="pnl-h"><h2>Incident queue</h2><a class="textlink" href="#/incidents">Open full queue →</a></div><div id="queue"></div></section>
        <div class="ops-side">
          <section class="pnl"><div class="pnl-h"><h2>Live cameras</h2><a class="textlink" href="#/live">Live view →</a></div><div class="ctiles" id="tiles"><i class="sk sk-tile"></i><i class="sk sk-tile"></i></div></section>
          <section class="pnl"><div class="pnl-h"><h2>Activity</h2><span class="muted small">Incidents by hour · 7 days</span></div><div class="pnl-b" id="heat"><i class="sk sk-heat"></i></div></section>
          <section class="pnl"><div class="pnl-h"><h2>System health</h2><span class="muted small mono" id="ai-state"></span></div><div id="health"><i class="sk"></i><i class="sk"></i></div></section>
        </div>
      </div>`);
    const queue = incidentQueue($("#queue", view), { view: "open", range: "7d", limit: 25 });
    state.cleanup.push(queue.stop);
    let tileKey = "";
    const load = async () => {
      const [o, act] = await Promise.all([api("/api/overview"), api("/api/activity?days=7")]);
      $("#kpis", view).innerHTML = kpiStripHTML(o);
      $("#setup", view).innerHTML = !o.cameras.total || o.cameras.no_shelves ? heroHTML(o) : "";
      $("#ph-sub", view).textContent = `${new Date().toLocaleDateString("en-US", { weekday: "short", month: "short", day: "numeric", year: "numeric" })} · ${tzLabel()}`;
      const key = o.health.map((c) => `${c.id}:${c.connected}:${c.shelves}:${c.open}:${c.frame_age < 5}`).join();
      if (key !== tileKey) { $("#tiles", view).innerHTML = cameraTilesHTML(o.health.slice(0, 4)); tileKey = key; }
      $("#heat", view).innerHTML = heatmapHTML(act.times);
      $("#health", view).innerHTML = healthHTML(o.health, o.ai_review);
      $("#ai-state", view).textContent = `AI review ${o.ai_review ? "on" : "off"}`;
    };
    await load().catch(handleErr);
    const t = setInterval(() => load().catch(() => {}), 10000);
    const snaps = setInterval(() => $$("img[data-snap]", view).forEach((img) => {
      img.src = `/api/cameras/${encodeURIComponent(img.dataset.snap)}/snapshot.jpg?t=${Date.now()}`;
    }), 4000);
    state.cleanup.push(() => { clearInterval(t); clearInterval(snaps); });
  }

  async function incidentsView(openId) {
    const view = shell("incidents", `
      <div class="ph"><h1>Incidents</h1><span class="ph-sub">Review, confirm or dismiss what Oversyte flagged.</span></div>
      <section class="pnl"><div id="queue"></div></section>`);
    const queue = incidentQueue($("#queue", view), { view: "open", range: "30d", limit: 50, paged: true, open: openId });
    state.cleanup.push(queue.stop);
  }

  async function liveView() {
    const view = shell("live", `
      <div class="ph"><h1>Live view</h1><span class="ph-sub">All cameras, live.</span><span class="grow"></span>
        <div class="seg mini" id="cols">${[2, 3, 4].map((n) => `<button data-cols="${n}" class="${(+pref("oversyte-cols") || 3) === n ? "active" : ""}">${n}×</button>`).join("")}</div></div>
      <div class="ctiles big" id="wall" style="--cols:${+pref("oversyte-cols") || 3}"><i class="sk sk-tile"></i><i class="sk sk-tile"></i><i class="sk sk-tile"></i></div>`);
    const cams = await api("/api/cameras");
    $("#wall", view).innerHTML = cameraTilesHTML(cams, { live: true });
    $("#cols", view).onclick = (e) => {
      const b = e.target.closest("[data-cols]"); if (!b) return;
      pref("oversyte-cols", b.dataset.cols); $("#wall", view).style.setProperty("--cols", b.dataset.cols);
      $$("#cols button", view).forEach((x) => x.classList.toggle("active", x === b));
    };
  }

  async function reportsView() {
    const view = shell("reports", `
      <div class="ph"><h1>Reports</h1><span class="ph-sub">Last 30 days</span><span class="grow"></span>
        ${DEMO ? "" : `<a class="btn small" href="/api/export.zip">${I.download}Export reviewed clips</a>`}</div>
      <div class="kstrip" id="kpis">${kpiStripHTML(null)}</div>
      <div class="rgrid">
        <section class="pnl span2"><div class="pnl-h"><h2>Incidents per day</h2><span class="muted small mono" id="tot"></span></div><div class="pnl-b chart-wrap" id="chart"></div></section>
        <section class="pnl"><div class="pnl-h"><h2>By camera</h2></div><div id="bycam"></div></section>
        <section class="pnl"><div class="pnl-h"><h2>By behavior</h2></div><div id="bybeh"></div></section>
      </div>`);
    const since = Date.now() / 1000 - 30 * 86400;
    const [o, evs] = await Promise.all([api("/api/overview"), api(`/api/events?since=${since}&limit=200`)]);
    $("#kpis", view).innerHTML = kpiStripHTML(o);
    const total = o.daily.reduce((n, d) => n + d.alerts, 0);
    $("#tot", view).textContent = `${total} total`;
    $("#chart", view).innerHTML = activityChart(o.daily, Math.max(420, Math.round($("#chart", view).clientWidth - 24)), 220) + (total ? "" : `<div class="chart-empty">No incidents in this period</div>`);
    const table = (key, label) => {
      const m = new Map();
      for (const e of evs.filter((x) => !x.is_test)) {
        const k = key(e), r = m.get(k) || { k, n: 0, open: 0, theft: 0, dis: 0 };
        r.n++; if (e.status === "new" || e.status === "escalated") r.open++; else if (e.status === "theft") r.theft++; else r.dis++;
        m.set(k, r);
      }
      const rows = [...m.values()].sort((a, b) => b.n - a.n);
      return rows.length ? `<table class="htable"><thead><tr><th>${label}</th><th class="r">Incidents</th><th class="r">Open</th><th class="r">Confirmed</th><th class="r">Dismissed</th></tr></thead><tbody>
        ${rows.map((r) => `<tr><td>${esc(r.k)}</td><td class="r mono">${r.n}</td><td class="r mono">${r.open}</td><td class="r mono">${r.theft}</td><td class="r mono">${r.dis}</td></tr>`).join("")}</tbody></table>`
        : `<div class="empty-sm"><span>No incidents in this period.</span></div>`;
    };
    $("#bycam", view).innerHTML = table((e) => e.camera_name, "Camera");
    $("#bybeh", view).innerHTML = table(behavior, "Behavior");
  }

  // ---------- background polling: open count, camera status, new incidents ----------
  async function refreshBadge() {
    try {
      const [counts, cams] = await Promise.all([api("/api/events/counts"), api("/api/cameras")]);
      state.openCount = counts.open;
      state.unreviewed = counts.open;
      state.cams = { total: cams.length, online: cams.filter((c) => c.connected).length, list: cams };
      $$("[data-syspill]").forEach((el) => (el.outerHTML = statusPillHTML()));
      const side = $("#side-status");
      if (side) side.textContent = sideStatus();
      const tab = $('.nav a[data-nav="incidents"]');
      if (tab) {
        $(".dot", tab)?.remove();
        if (counts.open) tab.insertAdjacentHTML("beforeend", `<span class="dot">${counts.open > 99 ? "99+" : counts.open}</span>`);
      }
      const bell = $("[data-bell]");
      if (bell) { $(".bell-dot", bell)?.remove(); if (counts.open) bell.insertAdjacentHTML("beforeend", `<span class="bell-dot"></span>`); }
      const [latest] = await api("/api/events?limit=1");
      if (latest) {
        if (state.newestTs && latest.ts > state.newestTs && !$(".drawer-wrap")) {
          toast(`New incident ${latest.event_no} · ${latest.camera_name}`, { alert: true, ms: 8000,
            onClick: () => (location.hash = `#/incidents?open=${latest.id}`) });
        }
        state.newestTs = Math.max(state.newestTs, latest.ts);
      }
    } catch (_) {}
  }

  // ---------- incident ----------
  /** The vision AI's second opinion on an alert (oversyte/verify.py), if it was checked. */
  function aiReviewHTML(ai) {
    if (!ai) return "";
    if (ai.error) {
      return `<div class="card stack"><div class="card-head"><span class="ico-tile amber">${I.eye}</span><div class="grow">
        <h2>AI review unavailable</h2><p>The alert was sent without a second opinion.</p></div></div></div>`;
    }
    let verdict, tile, note;
    if (ai.verdict) {
      verdict = { theft: "Looks like theft", suspicious: "Suspicious: please check", normal: "Looks normal" }[ai.verdict] || ai.verdict;
      tile = { theft: "red", suspicious: "amber" }[ai.verdict] || "green";
      note = "";
    } else {
      verdict = ai.theft ? "Looks like theft" : ai.confidence === "low" ? "Unsure: please check" : "Probably not theft";
      tile = ai.theft ? "red" : ai.confidence === "low" ? "amber" : "green";
      note = ai.theft || ai.confidence === "low" ? "" : " · staff were not notified";
    }
    return `<div class="card stack"><div class="card-head"><span class="ico-tile ${tile}">${I.eye}</span><div class="grow">
        <h2>AI review: ${verdict}</h2><p>${esc(ai.confidence)} confidence${note}</p></div></div>
      <p class="saw" style="margin:0">${esc(ai.description)}</p></div>`;
  }

  async function eventView(id) {
    const view = shell("alerts", `<div class="empty"><div class="spinner" style="margin:auto"></div></div>`);
    const ev = await api(`/api/events/${encodeURIComponent(id)}`);
    const media = ev.clip_url
      ? `<video src="${esc(ev.clip_url)}" controls autoplay muted loop playsinline ${ev.thumb_url ? `poster="${esc(ev.thumb_url)}"` : ""}></video>`
      : ev.thumb_url ? `<img src="${esc(ev.thumb_url)}" alt="">` : `<span class="muted small">No video for this alert</span>`;
    view.innerHTML = `
      <a class="back" href="#/">${ICON.back}All alerts</a>
      <div class="detail">
        <div class="stack">
          <div class="player">${media}</div>
          <div class="row small muted">${I.clock}<span>${fullTime(ev.ts)}</span><span class="grow"></span>
            ${ev.clip_url ? `<a class="btn small" href="${esc(ev.clip_url)}" download="oversyte-${ev.id}.mp4">${I.download}Download clip</a>` : ""}</div>
        </div>
        <div class="stack">
          <div class="card stack">
            <div class="detail-title"><div class="grow">
                <div class="eyebrow" style="margin-bottom:6px">${ev.is_test ? "Test alert" : suspicious(ev) ? "Suspicious activity" : "Possible theft"}</div>
                <h1>${esc(ev.camera_name)}</h1></div>
              ${statusPill(ev).replace("<span ", '<span id="status-pill" ')}</div>
            <p class="saw">${esc(ev.ai?.description || ev.reason)}</p>
            <div class="small muted">${ago(ev.ts)}${METHOD_LABEL[ev.region] ? ` · ${esc(METHOD_LABEL[ev.region])}` : ""}${suspicious(ev) ? " · Oversyte wasn't sure: please check" : ""}</div>
            ${team() ? meter(ev.score) : ""}
          </div>
          ${team() ? aiReviewHTML(ev.ai) : ""}
          <div class="card stack">
            <div><h2>Was this theft?</h2>
              <p class="small muted" style="margin-top:4px">Watch the clip, then answer. It helps Oversyte learn your store.</p></div>
            <div class="actions">
              <button class="btn danger" data-s="theft"></button>
              <button class="btn" data-s="false_alarm"></button>
            </div>
            <label class="field"><span>Notes</span>
              <textarea id="notes" placeholder="What happened, what staff did…">${esc(ev.notes)}</textarea></label>
            <div class="row"><span class="grow"></span><button class="linkbtn danger small" id="del">${I.trash}Delete alert</button></div>
          </div>
        </div>
      </div>`;

    const paint = (status) => {
      $$(".actions .btn", view).forEach((b) => {
        const on = b.dataset.s === status;
        b.classList.toggle("chosen", on);
        b.innerHTML = { theft: on ? `${I.check}Marked as theft` : `${I.alert}Yes, theft`,
          false_alarm: on ? `${I.check}Marked as not theft` : `${I.x}No, not theft` }[b.dataset.s];
      });
      const pill = $("#status-pill", view);
      if (pill && !ev.is_test) pill.outerHTML = statusPill({ ...ev, status }).replace("<span ", '<span id="status-pill" ');
    };
    paint(ev.status);

    $(".actions", view).onclick = async (e) => {
      const b = e.target.closest("button");
      if (!b) return;
      const status = ev.status === b.dataset.s ? "new" : b.dataset.s;
      const upd = await api(`/api/events/${ev.id}`, { method: "PATCH", body: { status } });
      ev.status = upd.status;
      paint(ev.status);
      refreshBadge();
      toast(status === "new" ? "Marked as needs review" : `Saved: ${STATUS_LABEL[status]}`);
    };
    $("#notes", view).onchange = async (e) => {
      await api(`/api/events/${ev.id}`, { method: "PATCH", body: { notes: e.target.value } });
      toast("Notes saved");
    };
    $("#del", view).onclick = async () => {
      if (!confirm("Delete this alert and its clip?")) return;
      await api(`/api/events/${ev.id}`, { method: "DELETE" });
      location.hash = "#/";
    };
  }

  // ---------- cameras ----------
  async function camerasView() {
    const view = shell("cameras", pageHead("", "Cameras",
      DEMO ? "Recorded store footage, on a loop." : "Open a camera to see it live or change which shelves Oversyte watches.",
      `<div class="row">${liveChip()}${DEMO ? "" : `<a class="btn small primary" href="#/add-camera">${I.plus}Add camera</a>`}</div>`)
      + `<div class="cams" id="cams"></div>`);
    const cams = await api("/api/cameras");
    const grid = $("#cams", view);
    if (!cams.length) {
      grid.outerHTML = `<div class="card card-head"><span class="ico-tile">${ICON.cam}</span><div class="grow"><h2>No cameras yet</h2>
        <p>Connect the cameras or recorder your store already has. It takes about two minutes per camera; you'll need its address and login.</p></div></div>`;
      return;
    }
    grid.innerHTML = cams.map((c) => `
      <a class="cam" href="#/camera/${encodeURIComponent(c.id)}">
        <div class="view">
          ${c.video_url ? feedVideo(c) : c.connected ? `<img data-live src="${liveURL(c.id)}" alt="">` : `<span>${esc(c.error || "Connecting…")}</span>`}
          <span class="live-badge ${c.connected ? "" : "offline"}"><span class="pulse"></span>${DEMO ? "DEMO FEED" : c.connected ? "LIVE" : "OFFLINE"}</span>
          ${team() && c.connected && c.ai_ready ? `<span class="tr"><span class="pill glass">${c.people} ${c.people === 1 ? "person" : "people"}</span></span>` : ""}
          <div class="overlay-meta"><div class="grow"><b>${esc(c.name)}</b><small>${camLine(c)}</small></div>${I.chevron}</div>
        </div>
      </a>`).join("");
  }

  const liveURL = (id) => `/api/cameras/${encodeURIComponent(id)}/live?overlay=${team() ? 1 : 0}`;
  function camLine(c) {
    if (DEMO) return "Recorded demo footage";
    if (team()) {
      if (!c.connected) return esc(c.error || "Offline");
      if (c.error) return esc(c.error);
      if (!c.ai_ready) return "Loading AI…";
      if (c.ai_review_error) return "AI review is failing: " + esc(c.ai_review_error).slice(0, 80);
      return `AI active · ${c.analysis_ms} ms per frame · ${c.shelves} shelf zone${c.shelves === 1 ? "" : "s"}`;
    }
    if (!c.connected) return "Offline: check the camera's power and internet";
    if (!c.shelves) return "Not protected yet: mark the shelves";
    if (!c.ai_ready || c.error || c.ai_review_error) return "Starting up…";
    return "Protected";
  }
  // static demo: a recorded camera loop with the AI's boxes drawn in, instead of a live stream
  const feedVideo = (c, id = "") => `<video ${id ? `id="${id}"` : ""} src="${esc(c.video_url)}" autoplay muted loop playsinline></video>`;

  async function cameraView(id) {
    const enc = encodeURIComponent(id);
    const cams = await api("/api/cameras");
    const cam = cams.find((c) => c.id === id);
    if (!cam) { location.hash = "#/cameras"; return; }
    const view = shell("cameras", `
      <a class="back" href="#/cameras">${ICON.back}All cameras</a>
      ${pageHead("", esc(cam.name), `<span id="camline">${camLine(cam)}</span>`,
        DEMO ? "" : `<div class="row">${cam.added_from === "dashboard" && isOwner() ? `<button class="btn ghost" id="remove">${I.trash}Remove</button>` : ""}
          <button class="btn ${cam.shelves ? "" : "primary"}" id="edit">${I.zone}${cam.shelves ? "Edit shelves" : "Mark shelves"}</button></div>`)}
      <div class="stack">
        <div class="live-wrap zoomable big" id="wrap" ${cam.size ? `style="width:min(100%, calc(72vh * ${cam.size[0] / cam.size[1]}))"` : ""}>
          <div class="zoom-inner" id="zin">${cam.video_url ? feedVideo(cam, "live") : `<img data-live id="live" src="${liveURL(id)}" alt="">`}</div>
          <span class="live-badge ${cam.connected ? "" : "offline"}"><span class="pulse"></span>${DEMO ? "DEMO FEED" : cam.connected ? "LIVE" : "OFFLINE"}</span>
          <div class="zoom-ctl" id="zctl">
            <button data-z="out" title="Zoom out (−)">−</button><span id="zlevel">100%</span><button data-z="in" title="Zoom in (+)">+</button>
            <button data-z="reset" id="zreset" title="Reset zoom (0)" hidden>Reset</button>
          </div></div>
        <div id="panel"></div>
      </div>`);

    const legendHTML = team() ? `<div class="card stack">
      <div class="card-head"><span class="ico-tile violet">${I.zone}</span><div class="grow"><h2>How Oversyte reads this camera</h2>
        <p>Colors in the live view show what the AI is tracking.</p></div></div>
      <div class="legend">
        <span><i style="background:#78c850"></i>Shelf zone</span><span><i style="background:#969696"></i>Staff area</span>
        <span><i style="background:#c8c8c8"></i>Idle</span><span><i style="background:#ffc800"></i>Reaching</span>
        <span><i style="background:#ff8c00"></i>Holding item</span><span><i style="background:#eb2828"></i>Concealing</span>
      </div>
      <div><button class="btn small" id="test">${I.send}Send a test alert from this camera</button></div></div>`
      : cam.shelves ? "" : `<div class="card card-head"><span class="ico-tile amber">${I.zone}</span><div class="grow">
        <h2>Mark the shelves to protect this camera</h2>
        <p>Outline each shelf this camera can see. Whenever someone reaches into one, Oversyte watches what they do next. It takes about a minute.</p></div></div>`;
    const panel = $("#panel", view);
    panel.innerHTML = legendHTML;
    const bindTest = () => {
      const tb = $("#test", panel);
      if (tb) tb.onclick = () => sendTest(id, tb);
    };
    bindTest();

    const t = setInterval(async () => {
      try {
        const c = (await api("/api/cameras")).find((x) => x.id === id);
        if (c) $("#camline", view).textContent = camLine(c).replace(/<[^>]+>/g, "");
      } catch (_) {}
    }, 3000);
    state.cleanup.push(() => clearInterval(t));

    const zoom = makeZoomable($("#wrap", view), $("#zin", view), (z) => {
      $("#zlevel", view).textContent = `${Math.round(z * 100)}%`;
      $("#zreset", view).hidden = z <= 1.001;
    });
    $("#zctl", view).onclick = (e) => {
      const b = e.target.closest("button"); if (!b) return;
      e.stopPropagation();
      ({ in: () => zoom.by(1.5), out: () => zoom.by(1 / 1.5), reset: () => zoom.reset() })[b.dataset.z]();
    };
    $("#edit", view)?.addEventListener("click", () => zoneEditor(id, view, () => {
      if (team()) { panel.innerHTML = legendHTML; bindTest(); } else cameraView(id); // refresh the protected status
    }));
    $("#remove", view)?.addEventListener("click", async () => {
      if (!confirm(`Remove "${cam.name}"? Oversyte stops watching it. Its past alerts are kept.`)) return;
      try {
        await api(`/api/cameras/${enc}`, { method: "DELETE" });
        toast(`${cam.name} removed`);
        await refreshBadge();
        location.hash = hasCams() ? "#/cameras" : "#/";
      } catch (e) { handleErr(e); }
    });
    // arriving from the Add camera wizard: open the zone editor straight away
    if (sessionStorage.getItem("oversyte-draw") === id) {
      sessionStorage.removeItem("oversyte-draw");
      $("#edit", view)?.click();
    }
  }

  // ---------- add camera wizard ----------
  const CAM_BRANDS = [
    { id: "hikvision", name: "Hikvision", help: "Find the IP address with Hikvision's free <b>SADP</b> tool, or on the recorder's screen under Network. If your cameras plug into a recorder (NVR), use the recorder's IP and the camera's number on it." },
    { id: "dahua", name: "Dahua / Amcrest", help: "Find the IP address with Dahua's <b>ConfigTool</b>, or in the recorder's Network menu. If cameras plug into a recorder, use the recorder's IP and the camera's channel number." },
    { id: "reolink", name: "Reolink", help: "Switch RTSP on first: Reolink app → camera Settings → Network → Advanced → Server settings → <b>RTSP</b>. The IP address is under Network information." },
    { id: "uniview", name: "Uniview", help: "Find the IP address with Uniview's <b>EZTools</b>, or in the recorder's Network menu." },
    { id: "other", name: "Other brand", help: "Paste the camera's RTSP address. The manual or the maker's website lists the format; it starts with <code>rtsp://</code>." },
  ];

  async function addCameraView() {
    const view = shell("cameras", `<a class="back" href="${hasCams() ? "#/cameras" : "#/"}">${ICON.back}${hasCams() ? "All cameras" : "Overview"}</a>`
      + pageHead("Setup", "Add a camera", "Connect one of the store's cameras. It takes about two minutes.") + `<div id="wiz"></div>`);
    const wiz = $("#wiz", view);
    const f = { brand: "", name: "", host: "", port: "", username: "admin", password: "", channel: 1, substream: true, url: "" };
    let step = 1, result = null, busy = false;
    const STEPS = ["Brand", "Details", "Test", "Done"];
    const brand = () => CAM_BRANDS.find((b) => b.id === f.brand);
    const body = () => ({ ...f, port: f.port ? +f.port : null, channel: +f.channel || 1 });
    const stepsHTML = () => `<ol class="wiz-steps">${STEPS.map((s, i) =>
      `<li class="${i + 1 < step ? "done" : i + 1 === step ? "on" : ""}"><i>${i + 1 < step ? I.check : i + 1}</i>${s}</li>`).join("")}</ol>`;
    const networkNote = `<div class="banner info" style="margin:0">${I.wifi}<div>Oversyte's servers connect to your camera over the internet, so it must be reachable from outside the store:
      use the store's <b>public IP address or DDNS name</b>, with your router forwarding the RTSP port (usually 554) to the camera or recorder.
      Not sure how? Contact us and we'll set it up with you.</div></div>`;

    const read = () => $$("[data-f]", wiz).forEach((el) => {
      f[el.dataset.f] = el.type === "checkbox" ? el.checked : el.value.trim();
    });

    function paint() {
      let html = stepsHTML();
      if (step === 1) {
        html += `<div class="card stack"><h2>Which brand is the camera or recorder?</h2>
          <div class="brand-grid">${CAM_BRANDS.map((b) => `<button type="button" class="brand-opt ${f.brand === b.id ? "on" : ""}" data-brand="${b.id}">${ICON.cam}<b>${b.name}</b></button>`).join("")}</div>
          <p class="small muted" style="margin:0">Not sure? The brand is usually printed on the camera or the recorder box.</p></div>`;
      } else if (step === 2) {
        const other = f.brand === "other";
        html += `<div class="card stack">
          <div class="card-head"><span class="ico-tile">${ICON.cam}</span><div class="grow"><h2>${esc(brand().name)} camera details</h2>
            <p>${brand().help}</p></div></div>
          <label class="field"><span>Camera name (shown on alerts)</span><input type="text" data-f="name" maxlength="60" placeholder="Aisle 1" value="${esc(f.name)}"></label>
          ${other ? `<label class="field"><span>Stream address</span><input type="text" data-f="url" placeholder="rtsp://user:password@192.168.1.64:554/stream" value="${esc(f.url)}" autocomplete="off" spellcheck="false"></label>` : `
          <div class="form-grid">
            <label class="field"><span>Address (public IP or DDNS name)</span><input type="text" data-f="host" placeholder="203.0.113.25 or mystore.ddns.net" value="${esc(f.host)}" inputmode="decimal" autocomplete="off" spellcheck="false"></label>
            <label class="field"><span>Camera number</span><input type="text" data-f="channel" value="${esc(f.channel)}" inputmode="numeric"><small class="muted">1 for a single camera; its channel on a recorder</small></label>
            <label class="field"><span>Username</span><input type="text" data-f="username" value="${esc(f.username)}" autocomplete="off" spellcheck="false"></label>
            <label class="field"><span>Password</span><input type="password" data-f="password" value="${esc(f.password)}" autocomplete="new-password"></label>
          </div>
          <details class="adv"><summary>Advanced</summary><div class="form-grid" style="margin-top:12px">
            <label class="field"><span>RTSP port</span><input type="text" data-f="port" placeholder="554" value="${esc(f.port)}" inputmode="numeric"></label>
            <label class="check"><input type="checkbox" data-f="substream" ${f.substream ? "checked" : ""}> Use the low-resolution sub-stream (recommended: lighter on the store's internet, enough for detection)</label>
          </div></details>`}
          ${networkNote}
          <div class="row"><button class="btn" type="button" data-back>Back</button><span class="grow"></span>
            <button class="btn primary" type="button" data-next>Test connection</button></div></div>`;
      } else if (step === 3) {
        if (busy) {
          html += `<div class="card stack wiz-wait"><span class="spinner"></span><h2>Connecting to the camera…</h2>
            <p class="muted">This can take up to 15 seconds.</p></div>`;
        } else if (result?.ok) {
          html += `<div class="card stack">
            <div class="card-head"><span class="ico-tile green">${I.check}</span><div class="grow"><h2>Connected</h2>
              <p>Is this the right camera? ${result.width}×${result.height} video from <code>${esc(result.address)}</code></p></div></div>
            <img class="wiz-snap" src="${result.snapshot}" alt="Snapshot from the camera">
            <div class="row"><button class="btn" type="button" data-back>Back</button><span class="grow"></span>
              <button class="btn primary" type="button" data-save>${I.plus}Add ${esc(f.name || "camera")}</button></div></div>`;
        } else {
          html += `<div class="card stack">
            <div class="card-head"><span class="ico-tile red">${I.x}</span><div class="grow"><h2>${esc(result?.error || "Couldn't connect")}</h2>
              <p>${esc(result?.hint || "")}</p></div></div>
            ${result?.address ? `<p class="small muted" style="margin:0">Tried <code>${esc(result.address)}</code></p>` : ""}
            ${networkNote}
            <div class="row"><button class="btn" type="button" data-back>Change details</button><span class="grow"></span>
              <button class="btn primary" type="button" data-retry>Try again</button></div></div>`;
        }
      } else {
        html += `<div class="card stack">
          <div class="card-head"><span class="ico-tile green">${I.check}</span><div class="grow"><h2>${esc(result.cam.name)} is connected</h2>
            <p>Oversyte is watching it now. Next, draw where the shelves are so it knows what counts as reaching for a product.</p></div></div>
          <div class="row"><a class="btn" href="#/add-camera" data-again>${I.plus}Add another camera</a><span class="grow"></span>
            <button class="btn primary" type="button" data-zones>${I.zone}Mark shelves</button></div></div>`;
      }
      wiz.innerHTML = html;
      bind();
    }

    async function test() {
      read();
      step = 3; busy = true; result = null; paint();
      try { result = await api("/api/cameras/test", { method: "POST", body: body() }); }
      catch (e) {
        if (e instanceof AuthError) return;
        result = { ok: false, error: e.message, hint: "" };
        if (/address|brand|number/i.test(e.message)) { step = 2; busy = false; paint(); toast(e.message); return; }
      }
      busy = false; paint();
    }

    function bind() {
      $$("[data-brand]", wiz).forEach((b) => (b.onclick = () => { f.brand = b.dataset.brand; step = 2; paint(); $("[data-f=name]", wiz)?.focus(); }));
      $("[data-back]", wiz)?.addEventListener("click", () => { if (step === 2) read(); step -= 1; paint(); });
      $("[data-next]", wiz)?.addEventListener("click", test);
      $("[data-retry]", wiz)?.addEventListener("click", test);
      $$("input", wiz).forEach((el) => el.addEventListener("keydown", (e) => { if (e.key === "Enter") test(); }));
      $("[data-save]", wiz)?.addEventListener("click", async (e) => {
        e.currentTarget.disabled = true;
        try {
          const cam = await api("/api/cameras", { method: "POST", body: body() });
          result = { ...result, cam }; step = 4; paint();
          refreshBadge();
        } catch (err) { handleErr(err); e.currentTarget.disabled = false; }
      });
      $("[data-zones]", wiz)?.addEventListener("click", async () => {
        await refreshBadge();
        sessionStorage.setItem("oversyte-draw", result.cam.id);
        location.hash = `#/camera/${encodeURIComponent(result.cam.id)}`;
      });
      $("[data-again]", wiz)?.addEventListener("click", (e) => { e.preventDefault(); addCameraView(); });
    }

    paint();
  }

  async function zoneEditor(id, view, onDone) {
    const enc = encodeURIComponent(id);
    const wrap = $("#zin", view);
    const live = $("#live", view);
    const panel = $("#panel", view);
    const editBtn = $("#edit", view);
    editBtn.hidden = true;
    const zones = await api(`/api/cameras/${enc}/zones`);
    live.src = "";
    live.removeAttribute("data-live");
    live.src = `/api/cameras/${enc}/snapshot.jpg?t=${Date.now()}`;
    await new Promise((r) => { live.onload = r; live.onerror = r; });
    $("#wrap", view).scrollIntoView({ block: "start", behavior: "smooth" });
    zoneDrawer({
      wrap, media: live, panel, zones,
      onSave: async (z) => {
        await api(`/api/cameras/${enc}/zones`, { method: "PUT", body: z });
        toast("Shelves saved. Oversyte is watching them now.");
      },
      onExit: () => {
        live.setAttribute("data-live", "");
        live.src = liveURL(id);
        editBtn.hidden = false;
        onDone();
      },
    });
  }

  const ZONE_COLORS = { shelf: "#78c850", ignore: "#969696" };

  function paintZones(canvas, media, zones, pts = [], kind = "shelf") {
    const r = media.getBoundingClientRect();
    const dpr = window.devicePixelRatio || 1;
    canvas.width = r.width * dpr; canvas.height = r.height * dpr;
    const ctx = canvas.getContext("2d");
    ctx.scale(dpr, dpr);
    const W = r.width, H = r.height;
    const poly = (p, color, closed) => {
      if (!p.length) return;
      ctx.beginPath();
      p.forEach(([x, y], i) => (i ? ctx.lineTo(x * W, y * H) : ctx.moveTo(x * W, y * H)));
      if (closed) { ctx.closePath(); ctx.fillStyle = color + "40"; ctx.fill(); }
      ctx.strokeStyle = color; ctx.lineWidth = 2.5; ctx.stroke();
      p.forEach(([x, y], i) => { ctx.beginPath(); ctx.arc(x * W, y * H, i === 0 && !closed ? 7 : 4, 0, 7); ctx.fillStyle = color; ctx.fill(); });
    };
    for (const k of ["shelf", "ignore"]) (zones[k] || []).forEach((p) => poly(p, ZONE_COLORS[k], true));
    poly(pts, ZONE_COLORS[kind], false);
  }

  /**
   * Zoom + pan for a viewport whose child `inner` holds the media (and any canvases).
   * Wheel / pinch / buttons zoom around the pointer; drag pans. A click that ends a
   * drag is swallowed, so panning never toggles play or drops a zone corner.
   */
  function makeZoomable(viewport, inner, onChange) {
    let z = 1, tx = 0, ty = 0;
    const MAX = 8;
    const clamp = () => {
      const W = viewport.clientWidth, H = viewport.clientHeight;
      tx = Math.min(0, Math.max(W - W * z, tx));
      ty = Math.min(0, Math.max(H - H * z, ty));
    };
    const apply = () => {
      clamp();
      inner.style.transform = `translate(${tx}px, ${ty}px) scale(${z})`;
      viewport.classList.toggle("zoomed", z > 1.001);
      onChange?.(z);
      window.dispatchEvent(new Event("resize")); // redraw zone canvases at the new sharpness
    };
    const zoomAt = (factor, px, py) => {
      const nz = Math.min(MAX, Math.max(1, z * factor));
      const cx = (px - tx) / z, cy = (py - ty) / z; // content point under the pointer
      z = nz; tx = px - cx * z; ty = py - cy * z;
      apply();
    };
    const local = (e) => {
      const r = viewport.getBoundingClientRect();
      return [e.clientX - r.left, e.clientY - r.top];
    };

    viewport.addEventListener("wheel", (e) => {
      e.preventDefault();
      const [px, py] = local(e);
      const dy = Math.max(-120, Math.min(120, e.deltaY)); // one mouse-wheel notch ≈ 1.2× zoom
      zoomAt(Math.exp(-dy * (e.ctrlKey ? 0.01 : 0.0018)), px, py); // ctrlKey = touchpad pinch
    }, { passive: false });

    const pts = new Map();
    let drag = null, pinch = null, swallowClick = false;
    viewport.addEventListener("pointerdown", (e) => {
      if (e.target.closest(".zoom-ctl")) return;
      pts.set(e.pointerId, local(e));
      if (pts.size === 1) drag = { start: local(e), tx, ty, moved: false };
      if (pts.size === 2) {
        const [a, b] = [...pts.values()];
        pinch = { d: Math.hypot(a[0] - b[0], a[1] - b[1]), z };
        drag = null;
      }
    });
    viewport.addEventListener("pointermove", (e) => {
      if (!pts.has(e.pointerId)) return;
      pts.set(e.pointerId, local(e));
      if (pinch && pts.size === 2) {
        const [a, b] = [...pts.values()];
        const d = Math.hypot(a[0] - b[0], a[1] - b[1]);
        zoomAt((pinch.z * d) / pinch.d / z, (a[0] + b[0]) / 2, (a[1] + b[1]) / 2);
        swallowClick = true;
        return;
      }
      if (!drag) return;
      const [x, y] = local(e);
      if (!drag.moved && Math.hypot(x - drag.start[0], y - drag.start[1]) < 5) return;
      if (z <= 1.001) return; // nothing to pan at 100%
      drag.moved = swallowClick = true;
      tx = drag.tx + (x - drag.start[0]);
      ty = drag.ty + (y - drag.start[1]);
      apply();
    });
    const end = (e) => {
      pts.delete(e.pointerId);
      if (pts.size < 2) pinch = null;
      if (!pts.size) drag = null;
    };
    viewport.addEventListener("pointerup", end);
    viewport.addEventListener("pointercancel", end);
    viewport.addEventListener("click", (e) => {
      if (swallowClick) { e.stopPropagation(); e.preventDefault(); swallowClick = false; }
    }, true);

    const center = () => [viewport.clientWidth / 2, viewport.clientHeight / 2];
    return {
      by: (f) => zoomAt(f, ...center()),
      reset: () => { z = 1; tx = ty = 0; apply(); },
    };
  }

  /** Lets the user draw shelf/ignore polygons over an <img> or paused <video>. */
  function zoneDrawer({ wrap, media, panel, zones, onSave, onExit }) {
    zones = { shelf: [...(zones.shelf || [])], ignore: [...(zones.ignore || [])] };
    let kind = "shelf";
    let pts = [];
    const canvas = document.createElement("canvas");
    canvas.className = "draw";
    wrap.appendChild(canvas);

    panel.innerHTML = `<div class="card stack">
      <div class="row"><div class="seg" id="kind"><button data-k="shelf" class="active">Shelf</button><button data-k="ignore">Staff-only area</button></div></div>
      <p class="small muted" style="margin:0">Tap the corners of a shelf, then tap the first corner again to finish. Drag a corner to adjust it; zoom in with + for small shelves.
        Use <b>Staff-only area</b> for places like behind the counter, so staff aren't flagged.</p>
      <div class="row">
        <button class="btn small" id="close">Close shape</button>
        <button class="btn small ghost" id="undo">Undo</button>
        <button class="btn small ghost" id="poplast">Remove last shape</button>
        <button class="btn small ghost" id="clear">Clear all</button>
      </div>
      <div class="row"><button class="btn primary grow" id="save">Save zones</button><button class="btn" id="cancel">Cancel</button></div>
    </div>`;

    const draw = () => paintZones(canvas, media, zones, pts, kind);
    const finish = () => {
      if (pts.length < 3) { toast("A shape needs at least 3 corners"); return; }
      zones[kind].push(pts); pts = []; draw();
    };
    // Dragging a corner: grab within ~12 screen px of it. Stops the zoom layer from panning.
    let drag = null, moved = false, grabbedDone = false;
    const at = (e) => { const r = canvas.getBoundingClientRect(); return [r, (e.clientX - r.left) / r.width, (e.clientY - r.top) / r.height]; };
    const hit = (e) => {
      const [r, x, y] = at(e);
      const near = ([px, py]) => Math.hypot((px - x) * r.width, (py - y) * r.height) < 12;
      for (let i = 0; i < pts.length; i++) if (near(pts[i])) return { poly: pts, i, done: false };
      for (const k of ["shelf", "ignore"]) for (const poly of zones[k])
        for (let i = 0; i < poly.length; i++) if (near(poly[i])) return { poly, i, done: true };
      return null;
    };
    canvas.addEventListener("pointerdown", (e) => {
      const h = hit(e);
      grabbedDone = !!h?.done;
      if (!h) return;
      e.stopPropagation();
      drag = h; moved = false;
      canvas.setPointerCapture(e.pointerId);
    });
    canvas.addEventListener("pointermove", (e) => {
      if (!drag) { canvas.style.cursor = hit(e) ? "move" : ""; return; }
      e.stopPropagation();
      const [, x, y] = at(e);
      drag.poly[drag.i] = [+Math.min(1, Math.max(0, x)).toFixed(4), +Math.min(1, Math.max(0, y)).toFixed(4)];
      moved = true; draw();
    });
    const endDrag = (e) => { if (drag) { e.stopPropagation(); drag = null; } };
    canvas.addEventListener("pointerup", endDrag);
    canvas.addEventListener("pointercancel", endDrag);
    const onKey = (e) => {
      if (e.target.matches("input, textarea, select")) return;
      if (e.key === "Enter") { e.preventDefault(); finish(); }
      else if (e.key === "Backspace") { e.preventDefault(); pts.pop(); draw(); }
    };
    document.addEventListener("keydown", onKey);
    state.cleanup.push(() => document.removeEventListener("keydown", onKey));

    canvas.onclick = (e) => {
      if (moved || grabbedDone) { moved = grabbedDone = false; return; } // a drag, or a tap on a finished shape's corner
      const r = canvas.getBoundingClientRect();
      const x = (e.clientX - r.left) / r.width, y = (e.clientY - r.top) / r.height;
      if (pts.length >= 3) {
        const [fx, fy] = pts[0];
        if (Math.hypot((fx - x) * r.width, (fy - y) * r.height) < 18) { finish(); return; }
      }
      pts.push([+x.toFixed(4), +y.toFixed(4)]); draw();
    };
    $("#kind", panel).onclick = (e) => {
      const b = e.target.closest("button"); if (!b) return;
      if (pts.length) finish();
      kind = b.dataset.k;
      $$("#kind button", panel).forEach((x) => x.classList.toggle("active", x === b)); draw();
    };
    $("#close", panel).onclick = finish;
    $("#undo", panel).onclick = () => { pts.pop(); draw(); };
    $("#poplast", panel).onclick = () => { zones[kind].pop(); draw(); };
    $("#clear", panel).onclick = () => { if (confirm("Remove all zones?")) { zones = { shelf: [], ignore: [] }; pts = []; draw(); } };
    const exit = () => {
      window.removeEventListener("resize", draw);
      document.removeEventListener("keydown", onKey);
      canvas.remove();
      onExit();
    };
    $("#save", panel).onclick = async () => {
      if (pts.length >= 3) finish();
      try { await onSave(zones); exit(); } catch (e) { handleErr(e); }
    };
    $("#cancel", panel).onclick = exit;
    window.addEventListener("resize", draw);
    state.cleanup.push(() => window.removeEventListener("resize", draw));
    draw();
  }

  async function sendTest(cameraId, btn) {
    btn.disabled = true;
    const label = btn.innerHTML;
    btn.textContent = "Sending…";
    try {
      const ev = await api("/api/test-alert", { method: "POST", body: { camera_id: cameraId || null } });
      toast("Test alert added. Tap to view.", { onClick: () => (location.hash = `#/event/${ev.id}`) });
    } catch (e) { handleErr(e); }
    finally { btn.disabled = false; btn.innerHTML = label; }
  }

  // ---------- accuracy lab ----------
  const fmtT = (s) => {
    if (s == null || isNaN(s)) return "–";
    const m = Math.floor(s / 60), r = s - m * 60;
    return `${m}:${r.toFixed(1).padStart(4, "0")}`;
  };
  const fmtDur = (s) => (s == null ? "?" : s >= 3600 ? `${(s / 3600).toFixed(1)} h` : `${Math.round(s / 60) || "<1"} min`);

  const QUALITY = { good: "Good quality", fair: "Fair quality", poor: "Poor quality" };
  const myName = () => { try { return localStorage.getItem("oversyte-labeler") || ""; } catch (_) { return ""; } };

  async function labView() {
    const view = shell("lab", pageHead("Improve", "Accuracy lab",
      "Label real store footage, then measure exactly how many thefts Oversyte catches.")
      + `<div class="stack" id="lab"><div class="spinner"></div></div>`);
    const data = await api("/api/lab");
    const r = data.results;
    const s = r?.summary;
    const done = data.videos.filter((v) => v.done).length;
    const pctS = (x) => (x == null ? "–" : `${Math.round(x * 100)}%`);

    $("#lab", view).innerHTML = `
      ${s ? `<div class="card stack">
        <div class="card-head"><span class="ico-tile violet">${I.chart}</span><div class="grow"><h2>Latest accuracy score</h2>
          <p>${ago(r.run_at)} · alert threshold ${r.threshold}${r.setup ? ` · ${esc(r.setup)}` : ""}</p></div></div>
        <div class="stats">
          <div class="stat"><span class="ico-tile green">${I.check}</span><b>${pctS(s.catch_rate)}</b><span>Catch rate (${s.caught}/${s.events} thefts)</span></div>
          <div class="stat ${s.false_alarms ? "hot" : ""}"><span class="ico-tile red">${I.alert}</span><b>${s.false_alarms_per_hour ?? "–"}</b><span>False alarms per hour</span></div>
          <div class="stat"><span class="ico-tile">${I.eye}</span><b>${pctS(s.precision)}</b><span>Alerts that were real</span></div>
          <div class="stat"><span class="ico-tile amber">${ICON.cam}</span><b>${s.videos}</b><span>Videos · ${fmtDur(s.hours * 3600)}</span></div>
        </div>
        <details><summary class="small muted" style="cursor:pointer">What if the alert threshold changed?</summary>
          <table class="tbl"><tr><th>Threshold</th><th>Catch rate</th><th>False alarms</th><th>Real alerts</th></tr>
          ${r.sweep.map((x) => `<tr class="${Math.abs(x.threshold - r.threshold) < 1e-9 ? "cur" : ""}"><td>${x.threshold.toFixed(2)}</td><td>${pctS(x.catch_rate)}</td><td>${x.false_alarms}</td><td>${pctS(x.precision)}</td></tr>`).join("")}
          </table></details>
      </div>` : ""}
      <div class="card stack">
        <div class="card-head"><span class="ico-tile">${ICON.cam}</span><div class="grow"><h2>Test videos</h2>
          <p>${done} of ${data.videos.length} labeled</p></div>
          <label class="btn small primary">${I.upload}Upload<input type="file" id="up" accept="video/*" multiple hidden></label></div>
        <div id="upmsg" class="small muted" hidden></div>
        ${data.videos.length ? `<div class="list">${data.videos.map((v) => `
          <a class="item" href="#/lab/${encodeURIComponent(v.name)}" style="color:inherit">
            <div class="grow" style="min-width:0"><b style="word-break:break-all">${esc(v.name)}</b>
              <div class="small muted">${fmtDur(v.duration)} · ${v.events} theft${v.events === 1 ? "" : "s"} marked · ${v.zones ? `${v.zones} shelf zone${v.zones === 1 ? "" : "s"}` : "no shelf zones"}${v.angles > 1 ? ` · ${v.angles} camera angles` : ""}${v.labeled_by ? ` · by ${esc(v.labeled_by)}` : ""}
              ${v.result ? ` · <span style="color:var(--text)">caught ${v.result.caught}/${v.result.events}, ${v.result.false_alarms} false</span>` : ""}</div>
              ${v.quality ? `<div class="small" style="margin-top:3px"><span class="q ${v.quality.grade}">${QUALITY[v.quality.grade]}</span>
                <span class="muted">${esc(v.quality.issues.join(", "))}</span></div>` : ""}</div>
            <span class="pill ${v.done ? "false_alarm" : v.events || v.zones ? "test" : ""}">${v.done ? "Labeled" : v.events || v.zones ? "In progress" : "To do"}</span>
          </a>`).join("")}</div>`
        : `<p class="small muted" style="margin:0">No videos yet. Upload some, or copy them into:<br><code style="word-break:break-all">${esc(data.folder)}</code></p>`}
      </div>
      <div class="card stack">
        <div class="card-head"><span class="ico-tile green">${I.zap}</span><div class="grow"><h2>Get your score</h2></div></div>
        <p class="small muted" style="margin:0">Run these in the Oversyte folder (stop the dashboard first if your computer is slow).</p>
        <p class="small" style="margin:0"><b>1. Before labeling:</b> rate every video's quality. This takes about as long as the videos themselves, and makes step 2 instant.</p>
        <pre class="code">.venv\\Scripts\\python eval.py --check</pre>
        <p class="small" style="margin:0"><b>2. After labeling:</b> get the score.</p>
        <pre class="code">.venv\\Scripts\\python eval.py</pre>
      </div>`;

    $("#up", view).onchange = async (e) => {
      const files = [...e.target.files];
      const msg = $("#upmsg", view);
      msg.hidden = false;
      for (const [i, f] of files.entries()) {
        await new Promise((res, rej) => {
          const fd = new FormData();
          fd.append("file", f);
          const x = new XMLHttpRequest();
          x.open("POST", "/api/lab/upload");
          x.upload.onprogress = (p) => (msg.textContent = `Uploading ${i + 1}/${files.length}: ${f.name} ${Math.round((p.loaded / p.total) * 100)}%`);
          x.onload = () => (x.status < 300 ? res() : rej(new Error(JSON.parse(x.responseText || "{}").detail || "Upload failed")));
          x.onerror = () => rej(new Error("Upload failed"));
          x.send(fd);
        }).catch(handleErr);
      }
      labView();
    };
  }

  async function labelView(name) {
    const enc = encodeURIComponent(name);
    const view = shell("lab", `<div class="spinner"></div>`);
    const [{ labels, result, quality: q }, meta] = await Promise.all([api(`/api/lab/${enc}/labels`), api("/api/lab")]);
    const TYPES = meta.types;
    const typeKeys = Object.keys(TYPES);
    let lb = labels;

    view.innerHTML = `
      <a class="back" href="#/lab">${ICON.back}Accuracy lab</a>
      <div class="stack">
        <h2 style="word-break:break-all">${esc(name)}</h2>
        ${q ? `<div class="small"><span class="q ${q.grade}">${QUALITY[q.grade]}</span>
          <span class="muted">${esc(q.resolution)}${q.fps ? ` · ${q.fps} fps` : ""}${q.person_px ? ` · people ~${q.person_px}px` : ""}${q.hands_visible != null ? ` · hands visible ${Math.round(q.hands_visible * 100)}%` : ""}${q.issues.length ? ` · ${esc(q.issues.join(", "))}` : ""}</span></div>` : ""}
        <div class="live-wrap zoomable" id="vwrap">
          <div class="zoom-inner" id="zin"><video id="vid" preload="auto" playsinline></video><canvas class="overlay" id="zov"></canvas></div>
          <div class="vmsg" id="vmsg"><div class="spinner"></div><span>Loading video…</span></div>
          <div class="zoom-ctl" id="zctl">
            <button data-z="out" title="Zoom out (−)">−</button><span id="zlevel">100%</span><button data-z="in" title="Zoom in (+)">+</button>
            <button data-z="reset" id="zreset" title="Reset zoom (0)" hidden>Reset</button>
          </div>
        </div>
        <div class="small muted" style="margin-top:-6px">Zoom: mouse wheel, pinch, or <span class="kbd">+</span><span class="kbd">−</span>. Drag to move around. <span class="kbd">0</span> resets.</div>
        <div class="timeline" id="tl"><div class="played" id="played"></div><div class="head" id="head"></div></div>
        <div class="row controls">
          <button class="btn small" data-j="-2" title="Back 2s (←)">−2s</button>
          <button class="btn small" data-j="-0.2" title="Back a little (Shift+←)">−⅕</button>
          <button class="btn small primary" id="play" title="Play / pause (Space)">Play</button>
          <button class="btn small" data-j="0.2" title="Forward a little (Shift+→)">+⅕</button>
          <button class="btn small" data-j="2" title="Forward 2s (→)">+2s</button>
          <span class="mono" id="now">0:00.0</span>
          <span class="grow"></span>
          <div class="seg" id="speed">${[0.5, 1, 2, 4].map((s) => `<button data-s="${s}" class="${s === 1 ? "active" : ""}">${s}×</button>`).join("")}</div>
        </div>

        <div class="card stack">
          <div><h2>Mark a theft</h2>
          <p class="small muted" style="margin:4px 0 0">Pause on the moment the item <b>disappears</b> into the pocket, bag or clothes (for grab-and-run: when they walk out the door), then tap the type. Keys <span class="kbd">1</span>–<span class="kbd">${typeKeys.length}</span> work too.</p></div>
          <div class="row" id="marks">${typeKeys.map((k, i) => `<button class="btn small" data-type="${k}"><span class="kbd">${i + 1}</span>${esc(TYPES[k])}</button>`).join("")}</div>
          <div class="list" id="evlist"></div>
        </div>

        <div class="card stack" id="zcard">
          <div class="card-head"><span class="ico-tile violet">${I.zone}</span><div class="grow"><h2>Camera angles &amp; shelf zones</h2>
            <p>Outline the shelves for each camera view. If the video switches to a different camera, add a new angle where the switch happens. Each angle gets its own zones.</p></div></div>
          <div class="list" id="scenes"></div>
          <div class="row" id="scene-actions">
            <button class="btn small" id="addscene">${ICON.cam}New angle starts here</button>
            <button class="btn small ghost" id="findcuts">${I.zap}Find angle changes automatically</button>
          </div>
          <div id="zpanel"></div>
        </div>

        ${result ? `<div class="card stack"><div><h2>What Oversyte did last scoring run</h2>
          <p class="small muted" style="margin:4px 0 0">Caught ${result.caught} of ${result.events}, ${result.false_alarms} false alarm${result.false_alarms === 1 ? "" : "s"}. Tap a row to jump there. Re-run <code>eval.py</code> after changing labels or zones.</p></div>
          <div class="list">${result.detections.map((d) => `<button class="item seek" data-t="${d.ts}">
            <span class="pill ${d.matched ? "false_alarm" : "new"}">${d.matched ? "Correct" : "False alarm"}</span>
            <span class="grow" style="text-align:left">${esc(d.reason)}</span><span class="mono">${fmtT(d.ts)}</span></button>`).join("")}
            ${result.missed.map((m) => `<button class="item seek" data-t="${m.t}"><span class="pill theft">Missed</span>
            <span class="grow" style="text-align:left">${esc(TYPES[m.type] || m.type)}</span><span class="mono">${fmtT(m.t)}</span></button>`).join("")}
            ${!result.detections.length && !result.missed.length ? `<p class="small muted" style="margin:0">No alerts and nothing missed.</p>` : ""}</div>
        </div>` : ""}

        <label class="field"><span>Notes (camera angle, lighting, anything unusual)</span>
          <textarea id="notes">${esc(lb.notes)}</textarea></label>
        <label class="field"><span>Labeled by</span>
          <input type="text" id="who" maxlength="60" placeholder="Your name" value="${esc(lb.labeled_by || myName())}"></label>
        <label class="card row" style="cursor:pointer"><input type="checkbox" id="done" ${lb.done ? "checked" : ""} style="width:22px;height:22px">
          <div class="grow"><b>Finished labeling this video</b><div class="small muted">I watched all of it and marked every theft. Only finished videos are scored. An unmarked moment counts as "no theft."</div></div></label>
        <div class="small muted" id="saved">&nbsp;</div>
      </div>`;

    const vid = $("#vid", view), tl = $("#tl", view), zov = $("#zov", view);
    let saveT;
    const save = () => {
      clearTimeout(saveT);
      $("#saved", view).textContent = "Saving…";
      if (!lb.labeled_by) lb.labeled_by = $("#who", view).value.trim();  // whoever edits first owns it
      saveT = setTimeout(async () => {
        try {
          lb = await api(`/api/lab/${enc}/labels`, { method: "PUT", body: lb });
          $("#saved", view).textContent = "All changes saved";
        } catch (e) { handleErr(e); }
      }, 400);
    };

    // ----- camera angles (scenes): each has its own zones, active from its start time -----
    const sceneAt = (t) => {
      let i = 0;
      lb.scenes.forEach((s, j) => { if (s.start <= t + 0.01) i = j; });
      return i;
    };
    let shownScene = -1;
    const drawOverlay = () => { shownScene = sceneAt(vid.currentTime); paintZones(zov, vid, lb.scenes[shownScene]); };
    const zoneText = (s) => {
      const n = s.shelf.length, m = s.ignore.length;
      return n || m ? `${n} shelf zone${n === 1 ? "" : "s"}${m ? `, ${m} ignore` : ""}` : `<span style="color:var(--warn)">no zones yet</span>`;
    };
    const renderScenes = () => {
      const cur = sceneAt(vid.currentTime);
      const withZones = lb.scenes.map((s, i) => [s, i]).filter(([s]) => s.shelf.length || s.ignore.length);
      $("#scenes", view).innerHTML = lb.scenes.map((s, i) => `
        <div class="item ${i === cur ? "cur" : ""}">
          <span class="ico-tile ${i === cur ? "" : "violet"}" style="width:34px;height:34px;font-weight:800;font-size:13px">${i + 1}</span>
          <div class="grow"><b>Angle ${i + 1}</b>${i === cur ? ` <span class="pill" style="margin-left:6px">On screen</span>` : ""}
            <div class="small muted">from <button class="linkbtn mono seek" data-t="${s.start + 1.5}" style="padding:0">${fmtT(s.start)}</button> · ${zoneText(s)}</div></div>
          ${!s.shelf.length && !s.ignore.length && withZones.length ? `<select data-copy="${i}" style="width:auto;padding:6px 8px;font-size:13px">
            <option value="">Same view as…</option>${withZones.map(([, j]) => `<option value="${j}">Angle ${j + 1}</option>`).join("")}</select>` : ""}
          <button class="btn small" data-draw="${i}">${I.zone}Draw zones</button>
          ${i > 0 ? `<button class="linkbtn danger small" data-rmscene="${i}" title="Remove this angle">${I.trash}</button>` : ""}
        </div>`).join("");
    };
    const addScene = (t, quiet) => {
      if (lb.scenes.some((s) => Math.abs(s.start - t) < 0.5)) { if (!quiet) toast("An angle already starts here"); return false; }
      lb.scenes.push({ start: +t.toFixed(2), shelf: [], ignore: [] });
      lb.scenes.sort((a, b) => a.start - b.start);
      return true;
    };
    const afterScenesChanged = () => { renderScenes(); renderTimeline(); drawOverlay(); save(); };

    const renderTimeline = () => {
      $$(".tick", tl).forEach((t) => t.remove());
      const D = vid.duration;
      if (!D) return;
      const add = (t, cls, title) => tl.insertAdjacentHTML("beforeend",
        `<div class="tick ${cls}" style="left:${(t / D) * 100}%" title="${esc(title)}"></div>`);
      lb.scenes.slice(1).forEach((s, i) => add(s.start, "cut", `Angle ${i + 2} starts ${fmtT(s.start)}`));
      (result?.detections || []).forEach((d) => add(d.ts, d.matched ? "hit" : "fa", `${d.matched ? "Correct alert" : "False alarm"} ${fmtT(d.ts)}`));
      lb.events.forEach((e) => add(e.t, "label", `${TYPES[e.type]} ${fmtT(e.t)}`));
    };
    const renderEvents = () => {
      $("#evlist", view).innerHTML = lb.events.length ? lb.events.map((e, i) => `
        <div class="item"><button class="linkbtn mono seek" data-t="${e.t}" style="color:var(--text)">${fmtT(e.t)}</button>
          <select data-i="${i}" class="grow" style="padding:6px 8px">${typeKeys.map((k) => `<option value="${k}" ${k === e.type ? "selected" : ""}>${esc(TYPES[k])}</option>`).join("")}</select>
          <button class="linkbtn danger small" data-del="${i}">Remove</button></div>`).join("")
        : `<p class="small muted" style="margin:0">No thefts marked. If this video has none, that's fine: tick "Finished labeling" below and it will test for false alarms.</p>`;
      renderTimeline();
    };
    const mark = (type) => {
      const t = +vid.currentTime.toFixed(2);
      if (lb.events.some((e) => Math.abs(e.t - t) < 0.5)) { toast("Already marked here"); return; }
      lb.events.push({ t, type });
      lb.events.sort((a, b) => a.t - b.t);
      renderEvents(); save();
      toast(`Marked ${TYPES[type]} at ${fmtT(t)}`);
    };
    const seek = (t) => { vid.currentTime = Math.max(0, Math.min(t, vid.duration || t)); };

    vid.addEventListener("loadedmetadata", () => { renderTimeline(); drawOverlay(); renderScenes(); });
    vid.addEventListener("timeupdate", () => {
      if (sceneAt(vid.currentTime) !== shownScene) { drawOverlay(); renderScenes(); }
      $("#now", view).textContent = fmtT(vid.currentTime);
      const f = vid.duration ? (vid.currentTime / vid.duration) * 100 : 0;
      $("#played", view).style.width = f + "%";
      $("#head", view).style.left = f + "%";
    });
    vid.addEventListener("play", () => ($("#play", view).textContent = "Pause"));
    vid.addEventListener("pause", () => ($("#play", view).textContent = "Play"));
    vid.addEventListener("click", () => (vid.paused ? vid.play() : vid.pause()));
    $("#play", view).onclick = () => (vid.paused ? vid.play() : vid.pause());
    $$("[data-j]", view).forEach((b) => (b.onclick = () => { vid.pause(); seek(vid.currentTime + +b.dataset.j); }));
    $("#speed", view).onclick = (e) => {
      const b = e.target.closest("button"); if (!b) return;
      vid.playbackRate = +b.dataset.s;
      $$("#speed button", view).forEach((x) => x.classList.toggle("active", x === b));
    };
    const scrub = (e) => {
      const r = tl.getBoundingClientRect();
      if (vid.duration) seek(((e.clientX - r.left) / r.width) * vid.duration);
    };
    tl.onpointerdown = (e) => { tl.setPointerCapture(e.pointerId); scrub(e); tl.onpointermove = scrub; };
    tl.onpointerup = () => (tl.onpointermove = null);
    $("#marks", view).onclick = (e) => { const b = e.target.closest("[data-type]"); if (b) mark(b.dataset.type); };
    view.addEventListener("click", (e) => {
      const s = e.target.closest(".seek");
      if (s) { vid.pause(); seek(+s.dataset.t - 1.5); window.scrollTo({ top: 0, behavior: "smooth" }); }
      const d = e.target.closest("[data-del]");
      if (d) { lb.events.splice(+d.dataset.del, 1); renderEvents(); save(); }
    });
    $("#evlist", view).onchange = (e) => {
      if (e.target.matches("select")) { lb.events[+e.target.dataset.i].type = e.target.value; renderTimeline(); save(); }
    };
    $("#notes", view).onchange = (e) => { lb.notes = e.target.value; save(); };
    $("#done", view).onchange = (e) => {
      lb.done = e.target.checked;
      if (!$("#who", view).value.trim()) { toast("Add your name in “Labeled by” too"); $("#who", view).focus(); }
      save();
    };
    $("#who", view).onchange = (e) => {
      lb.labeled_by = e.target.value.trim();
      try { localStorage.setItem("oversyte-labeler", lb.labeled_by); } catch (_) {}
      save();
    };
    const drawScene = async (i) => {
      vid.pause();
      // show a frame from this angle before drawing on it
      if (sceneAt(vid.currentTime) !== i) {
        const s = lb.scenes[i], next = lb.scenes[i + 1]?.start ?? vid.duration;
        await new Promise((r) => { vid.addEventListener("seeked", r, { once: true }); seek(Math.min(s.start + 0.5, (s.start + next) / 2)); });
      }
      zov.hidden = true;
      $("#scenes", view).hidden = $("#scene-actions", view).hidden = true;
      $("#vwrap", view).scrollIntoView({ block: "start", behavior: "smooth" });
      zoneDrawer({
        wrap: $("#zin", view), media: vid, panel: $("#zpanel", view), zones: lb.scenes[i],
        onSave: async (z) => {
          lb.scenes[i] = { ...lb.scenes[i], shelf: z.shelf, ignore: z.ignore };
          save(); toast(`Zones saved for angle ${i + 1}`);
        },
        onExit: () => {
          $("#zpanel", view).innerHTML = "";
          zov.hidden = false;
          $("#scenes", view).hidden = $("#scene-actions", view).hidden = false;
          drawOverlay(); renderScenes();
        },
      });
    };
    $("#scenes", view).addEventListener("click", (e) => {
      const d = e.target.closest("[data-draw]");
      if (d) drawScene(+d.dataset.draw);
      const r = e.target.closest("[data-rmscene]");
      if (r && confirm(`Remove angle ${+r.dataset.rmscene + 1} and its zones?`)) {
        lb.scenes.splice(+r.dataset.rmscene, 1);
        afterScenesChanged();
      }
    });
    $("#scenes", view).addEventListener("change", (e) => {
      const c = e.target.closest("[data-copy]");
      if (!c || c.value === "") return;
      const src = lb.scenes[+c.value], dst = +c.dataset.copy;
      lb.scenes[dst] = { ...lb.scenes[dst], shelf: structuredClone(src.shelf), ignore: structuredClone(src.ignore) };
      afterScenesChanged();
      toast(`Angle ${dst + 1} now uses the zones from angle ${+c.value + 1}`);
    });
    $("#addscene", view).onclick = () => {
      vid.pause();
      if (addScene(vid.currentTime)) {
        afterScenesChanged();
        toast(`New angle at ${fmtT(vid.currentTime)}. Now draw its zones.`);
      }
    };
    $("#findcuts", view).onclick = async (e) => {
      const btn = e.currentTarget, html = btn.innerHTML;
      btn.disabled = true;
      btn.textContent = "Looking for angle changes…";
      try {
        const { cuts } = await api(`/api/lab/${enc}/cuts`);
        const added = cuts.filter((t) => addScene(t, true)).length;
        if (added) afterScenesChanged();
        toast(!cuts.length ? "No angle changes found: this video uses one camera view"
          : added ? `Found ${added} angle change${added === 1 ? "" : "s"}. Draw zones for each new angle.`
          : "All angle changes were already marked");
      } catch (err) { handleErr(err); }
      finally { btn.disabled = false; btn.innerHTML = html; }
    };

    const onKey = (e) => {
      if (e.target.matches("input, textarea, select")) return;
      if (e.key === " ") { e.preventDefault(); vid.paused ? vid.play() : vid.pause(); }
      else if (e.key === "ArrowLeft" || e.key === "ArrowRight") {
        e.preventDefault(); vid.pause();
        seek(vid.currentTime + (e.key === "ArrowLeft" ? -1 : 1) * (e.shiftKey ? 0.2 : 2));
      } else if (/^[1-9]$/.test(e.key) && typeKeys[+e.key - 1]) mark(typeKeys[+e.key - 1]);
      else if (e.key === "+" || e.key === "=") zoom.by(1.5);
      else if (e.key === "-" || e.key === "_") zoom.by(1 / 1.5);
      else if (e.key === "0") zoom.reset();
    };
    const zoom = makeZoomable($("#vwrap", view), $("#zin", view), (z) => {
      $("#zlevel", view).textContent = `${Math.round(z * 100)}%`;
      $("#zreset", view).hidden = z <= 1.001;
    });
    $("#zctl", view).onclick = (e) => {
      const b = e.target.closest("button"); if (!b) return;
      e.stopPropagation();
      ({ in: () => zoom.by(1.5), out: () => zoom.by(1 / 1.5), reset: () => zoom.reset() })[b.dataset.z]();
    };
    document.addEventListener("keydown", onKey);
    window.addEventListener("resize", drawOverlay);
    state.cleanup.push(() => { document.removeEventListener("keydown", onKey); window.removeEventListener("resize", drawOverlay); vid.pause(); });
    renderEvents();
    renderScenes();

    // Recorder exports are often H.265 etc.; the server makes a browser copy the first time.
    let alive = true;
    state.cleanup.push(() => (alive = false));
    const vmsg = $("#vmsg", view);
    for (let first = true; alive; first = false) {
      const p = await api(`/api/lab/${enc}/playable`);
      if (p.ready) { vid.src = `/api/lab/${enc}/video`; vmsg.remove(); break; }
      if (p.error) { vmsg.innerHTML = `<span>${esc(p.error)}</span>`; break; }
      if (first) $("span", vmsg).textContent = "Converting this video so your browser can play it (first time only)…";
      await new Promise((r) => setTimeout(r, 2000));
    }
  }

  // ---------- settings ----------
  async function settingsView() {
    const view = shell("settings", pageHead("", "Settings", "Your team and your account.") + `<div id="s"></div>`);
    const s = $("#s", view);
    const users = DEMO ? [] : await api("/api/users");
    const meId = state.me.user?.id;

    s.innerHTML = `
      <div class="cols">
        <div class="card stack">
          <div class="card-head"><span class="ico-tile green">${I.download}</span><div class="grow"><h2>Evidence</h2>
            <p>Download every clip you've reviewed, for police reports or insurance.</p></div></div>
          ${DEMO ? `<p class="small muted">Available in the installed product.</p>` : `<a class="btn" href="/api/export.zip">${I.download}Download clips (.zip)</a>`}
        </div>
        <div class="card stack">
          <div class="card-head"><span class="ico-tile violet">${I.store}</span><div class="grow"><h2>Account</h2>
            <p>${esc(state.me.user?.name || "")}${state.me.user?.email ? ` · ${esc(state.me.user.email)}` : ""} · ${isOwner() ? "Owner" : "Staff"} of ${esc(state.me.store_name)}</p></div></div>
          ${DEMO || !isOwner() ? "" : `<form class="row" id="storeform"><label class="field grow" style="margin:0"><span>Store name</span>
            <input type="text" name="store" value="${esc(state.me.store_name)}" minlength="2" maxlength="60" required></label>
            <button class="btn small" type="submit" style="align-self:flex-end">Save</button></form>`}
          ${DEMO || !state.me.user?.id ? "" : `<details class="adv"><summary>Change password</summary>
            <form class="stack" id="pwform" style="margin-top:12px">
              <label class="field"><span>Current password</span><input type="password" name="current" required autocomplete="current-password"></label>
              <label class="field"><span>New password (at least 8 characters)</span><input type="password" name="password" required minlength="8" autocomplete="new-password"></label>
              <button class="btn primary" type="submit">Change password</button></form></details>`}
          <button class="btn" id="logout">${I.logout}Sign out</button>
        </div>
        ${state.me.lab ? `<div class="card stack">
          <div class="card-head"><span class="ico-tile violet">${I.chart}</span><div class="grow"><h2>Oversyte team tools</h2>
            <p>Only Oversyte staff see this. Off: the dashboard looks exactly like a customer's. On: Accuracy lab, the AI's view of each camera, timings and scores.</p></div></div>
          <label class="check"><input type="checkbox" id="teamtools" ${teamToolsOn() ? "checked" : ""}> Show team tools on this browser</label>
        </div>` : ""}
        ${DEMO ? "" : `<div class="card stack">
          <div class="card-head"><span class="ico-tile violet">${I.lock}</span><div class="grow"><h2>Team</h2>
            <p>People who can sign in to ${esc(state.me.store_name)}. Staff can watch cameras and review alerts; owners can also manage the team and remove cameras.</p></div></div>
          ${users.length ? `<div class="list">${users.map((u) => `<div class="item"><div class="grow"><b>${esc(u.name)}</b>
            <div class="small muted">${esc(u.email)} · ${u.role === "staff" ? "Staff" : "Owner"}${u.id === meId ? " · you" : ""}</div></div>
            ${!isOwner() || u.id === meId ? "" : `<button class="linkbtn small" data-reset="${u.id}">Reset password</button>
              <button class="linkbtn danger small" data-user="${u.id}">Remove</button>`}</div>`).join("")}</div>` : ""}
          ${isOwner() ? `<details class="adv" id="adduser"><summary>Add a team member</summary>
            <form class="stack" id="userform" style="margin-top:12px">
              <label class="field"><span>Name</span><input type="text" name="name" required maxlength="60"></label>
              <label class="field"><span>Email</span><input type="text" name="email" required inputmode="email" autocomplete="off"></label>
              <label class="field"><span>Temporary password (at least 8 characters)</span><input type="password" name="password" required minlength="8" autocomplete="new-password"></label>
              <label class="field"><span>Role</span><select name="role"><option value="staff">Staff: watch cameras and review alerts</option><option value="owner">Owner: also manage the team and cameras</option></select></label>
              <button class="btn primary" type="submit">${I.plus}Add team member</button>
              <p class="small muted" style="margin:0">Give them the email and temporary password; they sign in at ${esc(location.host)} and can change it in Settings.</p>
            </form></details>` : ""}
        </div>`}
      </div>`;


    $("#userform", s)?.addEventListener("submit", async (e) => {
      e.preventDefault();
      const fd = e.target.elements, btn = $("button[type=submit]", e.target);
      btn.disabled = true;
      try {
        const u = await api("/api/users", { method: "POST",
          body: { name: fd.name.value.trim(), email: fd.email.value.trim(), password: fd.password.value, role: fd.role.value } });
        toast(`${u.name} can now sign in`); settingsView();
      } catch (err) { handleErr(err); btn.disabled = false; }
    });
    $$("[data-user]", s).forEach((b) => (b.onclick = async () => {
      const u = users.find((x) => x.id === +b.dataset.user);
      if (!confirm(`Remove ${u.name}'s account? They won't be able to sign in any more.`)) return;
      try { await api(`/api/users/${u.id}`, { method: "DELETE" }); toast(`${u.name} removed`); settingsView(); }
      catch (err) { handleErr(err); }
    }));
    $("#storeform", s)?.addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        const r = await api("/api/store", { method: "PATCH", body: { name: e.target.elements.store.value.trim() } });
        state.me.store_name = r.store_name; toast("Store name saved"); settingsView();
      } catch (err) { handleErr(err); }
    });
    $("#pwform", s)?.addEventListener("submit", async (e) => {
      e.preventDefault();
      const fd = e.target.elements;
      try {
        await api("/api/me/password", { method: "POST", body: { current: fd.current.value, password: fd.password.value } });
        toast("Password changed"); e.target.reset();
      } catch (err) { handleErr(err); }
    });
    $$("[data-reset]", s).forEach((b) => (b.onclick = async () => {
      const u = users.find((x) => x.id === +b.dataset.reset);
      const pw = prompt(`New temporary password for ${u.name} (at least 8 characters):`);
      if (!pw) return;
      try { await api(`/api/users/${u.id}/password`, { method: "PUT", body: { password: pw } }); toast(`Password reset for ${u.name}`); }
      catch (err) { handleErr(err); }
    }));
    $("#teamtools", s)?.addEventListener("change", (e) => {
      try { localStorage.setItem("oversyte-team-tools", e.target.checked ? "1" : "0"); } catch (_) {}
      toast(e.target.checked ? "Team tools on" : "Customer view"); settingsView();
    });
    $("#logout", s).onclick = async () => { await api("/api/logout", { method: "POST" }); state.me.authed = false; renderLogin(); };
  }

  function startPolling() {
    if (startPolling._t) return;
    refreshBadge();
    startPolling._t = setInterval(refreshBadge, 6000);
  }

  // ---------- router ----------
  function handleErr(e) {
    if (e instanceof AuthError) return;
    console.error(e);
    toast(e.message || "Something went wrong");
  }

  async function route() {
    if (!state.me.authed) return renderLogin();
    cleanupView();
    const [h, qs] = (location.hash.replace(/^#/, "") || "/").split("?");
    const [, page, arg] = h.split("/");
    const query = new URLSearchParams(qs || "");
    try {
      if (!page) await overviewView();
      else if (page === "incidents") await incidentsView(query.get("open"));
      else if (page === "event") await incidentsView(decodeURIComponent(arg));  // links from older alerts
      else if (page === "live") await liveView();
      else if (page === "reports") await reportsView();
      else if (page === "add-camera" && DEMO) location.hash = "#/";
      else if (page === "add-camera") await addCameraView();
      else if (page === "cameras") await camerasView();
      else if (page === "camera") await cameraView(decodeURIComponent(arg));
      else if (page === "settings") await settingsView();
      else if (page === "lab" && !team()) location.hash = "#/";
      else if (page === "lab") await (arg ? labelView(decodeURIComponent(arg)) : labView());
      else location.hash = "#/";
    } catch (e) { handleErr(e); }
  }

  window.addEventListener("hashchange", route);

  if ("serviceWorker" in navigator && !DEMO) {
    navigator.serviceWorker.register("/sw.js").catch((e) => console.warn("SW failed", e));
    navigator.serviceWorker.addEventListener("message", (e) => {
      if (e.data?.type === "open" && e.data.url) location.href = e.data.url;
    });
  }

  (async () => {
    try { state.me = await (await fetch("/api/me", { credentials: "same-origin" })).json(); } catch (_) {}
    if (state.me.authed) startPolling();
    route();
  })();
})();
