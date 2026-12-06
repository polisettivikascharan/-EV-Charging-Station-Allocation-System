"use strict";

/* ------------------------------------------------------------------ helpers */
const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const clamp = (n, lo, hi) => Math.max(lo, Math.min(hi, n));

const ICONS = {
  bolt: '<path d="M13 3 5 14h6l-1 7 8-11h-6z"/>',
  home: '<path d="M3 11.5 12 4l9 7.5V20a1 1 0 0 1-1 1h-5v-6H9v6H4a1 1 0 0 1-1-1z"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
  gear: '<circle cx="12" cy="12" r="3"/><path d="M12 2v3M12 19v3M2 12h3M19 12h3M4.9 4.9 7 7M17 17l2.1 2.1M19.1 4.9 17 7M7 17l-2.1 2.1"/>',
  list: '<path d="M8 6h13M8 12h13M8 18h13M3.5 6h.01M3.5 12h.01M3.5 18h.01"/>',
  info: '<circle cx="12" cy="12" r="9"/><path d="M12 11v5M12 8h.01"/>',
  pump: '<rect x="4" y="3" width="11" height="18" rx="2"/><path d="M4 21h11M7 8h5M17 8l3 3v6a2 2 0 0 0 2 2M12 11l-2 3h3l-2 3"/>',
  users: '<circle cx="9" cy="8" r="3.2"/><path d="M3 20v-1a5 5 0 0 1 5-5h2a5 5 0 0 1 5 5v1M16 4.6a3.2 3.2 0 0 1 0 6.1M21 20v-1a5 5 0 0 0-3.4-4.7"/>',
  check: '<circle cx="12" cy="12" r="9"/><path d="m8 12.5 3 3 5-6"/>',
  car: '<path d="M3 16v-3.5L5.5 7h13L21 12.5V16M3 16h18v3h-3v-2.5H6V19H3zM7 12h10"/>',
  refresh: '<path d="M20 12a8 8 0 1 1-2.3-5.7M20 4v5h-5"/>',
  play: '<path d="M7 4.5v15l12-7.5z"/>',
  x: '<path d="M6 6l12 12M18 6 6 18"/>',
  download: '<path d="M12 4v11M7 11l5 5 5-5M5 20h14"/>',
  search: '<circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/>',
  gate: '<rect x="3" y="9" width="7" height="8" rx="1.5"/><path d="M10 12h10v2H10M20 11v4"/>',
};
const ico = (name) => `<i data-i="${name}"><svg viewBox="0 0 24 24" aria-hidden="true">${ICONS[name] || ""}</svg></i>`;
$$("i[data-i]").forEach((el) => { el.innerHTML = `<svg viewBox="0 0 24 24" aria-hidden="true">${ICONS[el.dataset.i] || ""}</svg>`; });

async function api(path, { method = "GET", body } = {}) {
  const res = await fetch(path, { method, headers: body ? { "Content-Type": "application/json" } : undefined, body: body ? JSON.stringify(body) : undefined, cache: "no-store" });
  let data = {};
  try { data = await res.json(); } catch { /* non-JSON error body */ }
  if (!res.ok) { const err = new Error(data.error || `Request failed (${res.status})`); err.status = res.status; err.fields = data.fields || {}; throw err; }
  return data;
}
function toast(message, kind = "ok") {
  const el = document.createElement("div");
  el.className = `toast ${kind === "ok" ? "" : kind}`;
  el.textContent = message;
  $("#toasts").append(el);
  setTimeout(() => el.remove(), kind === "error" ? 6000 : 4000);
}
const pad = (n) => String(n).padStart(2, "0");
function fmtDur(sec) { sec = Math.max(0, Math.round(sec)); const h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60), s = sec % 60; return h ? `${h}:${pad(m)}:${pad(s)}` : `${pad(m)}:${pad(s)}`; }
const fmtClock = (ts) => new Date(ts * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
const fmtStamp = (ts) => new Date(ts * 1000).toLocaleString([], { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit", second: "2-digit" });
const MODELS = { "Tata Nexon EV": 40.5, "MG ZS EV": 50.3, "Hyundai Kona Electric": 39.2, "Mahindra XUV400": 39.4, "BYD Atto 3": 60.5, "Tata Tiago EV": 24, "Kia EV6": 77.4, "Tesla Model 3": 60 };

/* ------------------------------------------------------------------ state + polling */
let state = null, prev = null, clockOffset = 0, lastCompleted = null, drawerId = null;
const currentView = () => { const h = location.hash.slice(1); return VIEWS.includes(h) ? h : "dashboard"; };

async function refresh(force = false) {
  const toggle = $("#autoRefresh");
  if (!force && !toggle.checked) { $("#liveLabel").textContent = "Paused"; return; }
  try {
    const next = await api("/api/state");
    prev = state; state = next;
    clockOffset = state.now - Date.now() / 1000;
    $(".livetoggle").classList.remove("bad");
    $("#liveLabel").textContent = toggle.checked ? "Live" : "Paused";
    render();
    if (state.stats.completed_sessions !== lastCompleted) {
      lastCompleted = state.stats.completed_sessions;
      if (currentView() === "history") loadHistory();
    }
  } catch {
    $(".livetoggle").classList.add("bad");
    $("#liveLabel").textContent = "Offline";
  }
}

/* ------------------------------------------------------------------ rendering */
function render() {
  const s = state.stats;
  const set = (k, v) => { const el = $(`[data-stat="${k}"]`); if (el.textContent !== String(v)) { el.textContent = v; if (prev) { el.parentElement.parentElement.classList.remove("bump"); void el.offsetWidth; el.parentElement.parentElement.classList.add("bump"); } } };
  set("total", s.total_chargers); set("charging", s.charging); set("waiting", s.waiting); set("done", s.completed_sessions);

  const dots = $("#permitDots");
  if (dots.children.length !== s.total_chargers) dots.innerHTML = "<i></i>".repeat(s.total_chargers);
  [...dots.children].forEach((d, i) => d.classList.toggle("used", i < s.permits_in_use));
  $("#permitText").textContent = `${s.permits_free} of ${s.total_chargers} permits free`;

  renderBays(); renderQueue(); renderLog(); renderRequests(); renderFlow(); renderDrawer(); tickTimes();
  const check = $("#aboutCheck");
  check.className = `check ${s.consistent ? "ok" : "bad"}`;
  check.textContent = s.consistent ? `Consistent: ${s.permits_in_use} of ${s.total_chargers} permits held, matching the chargers in use.` : `Inconsistent: ${s.problems.join("; ")}`;
}

const CLS = { AVAILABLE: "available", CHARGING: "charging", COMPLETED: "completed" };
const LABEL = { AVAILABLE: "Available", CHARGING: "Charging", COMPLETED: "Completed", RELEASED: "Releasing" };

function renderBays() {
  const host = $("#bays");
  const ids = state.chargers.map((c) => c.id).join(",");
  if (host.dataset.ids !== ids) {
    host.dataset.ids = ids;
    host.innerHTML = state.chargers.map((c) => `
      <article class="bay available" data-id="${c.id}" tabindex="0" role="button" aria-label="Charger ${c.id}, open details">
        <div class="bay-head">Charger ${c.id}</div>
        <div class="bay-body"><span class="pill" data-f="pill">Available</span><div class="veh" data-f="veh"></div><div class="prog" data-f="prog"></div></div>
        <div class="bay-foot" data-f="foot"></div>
      </article>`).join("");
  }
  for (const c of state.chargers) {
    const el = $(`.bay[data-id="${c.id}"]`, host), cls = CLS[c.status] || "available", sig = `${c.status}|${c.vehicle_id || ""}`;
    el.className = `bay ${cls}`;
    const pill = $('[data-f="pill"]', el);
    pill.className = `pill ${cls}`; pill.textContent = LABEL[c.status] || c.status;
    if (el.dataset.sig !== sig) {
      el.dataset.sig = sig;
      $('[data-f="veh"]', el).innerHTML = c.status === "AVAILABLE" ? `${ico("pump")}Ready` : `${ico("car")}${esc(c.vehicle_id)}`;
      $('[data-f="prog"]', el).innerHTML = c.status === "AVAILABLE" ? "" : `Progress: <span data-f="pct">0%</span><div class="bar"><span data-f="fill"></span></div>`;
      $('[data-f="foot"]', el).innerHTML = c.status === "CHARGING" ? `<button class="btn outline small" type="button" data-complete="${c.id}">Mark Completed</button>`
        : c.status === "COMPLETED" ? `<p data-f="rel"></p>` : "";
    }
    if (c.status !== "AVAILABLE") {
      $('[data-f="pct"]', el).textContent = `${Math.round(c.progress)}%`;
      $('[data-f="fill"]', el).style.width = `${c.progress}%`;
      const rel = $('[data-f="rel"]', el);
      if (rel) rel.textContent = `Releasing in ${Math.max(0, Math.ceil(c.release_delay - (state.now - c.completed_at)))} s`;
    }
  }
}

function renderQueue() {
  const q = state.queue;
  $("#queueCount").textContent = q.length;
  const list = $("#queueList"), sig = q.map((r) => r.vehicle_id).join(",");
  if (list.dataset.sig !== sig) {
    list.dataset.sig = sig;
    list.innerHTML = q.length ? q.map((r) => `
      <li><span class="no">${r.position}</span><b>${esc(r.vehicle_id)}</b><span class="w">${ico("clock")}Waiting</span>
        <button class="x" type="button" data-cancel="${esc(r.vehicle_id)}" aria-label="Remove ${esc(r.vehicle_id)} from the queue">${ico("x")}</button>
        <span class="sub">${esc(r.model)}, waiting <span data-since="${r.requested_at}"></span></span></li>`).join("")
      : `<li class="empty" style="display:block;background:none">No vehicles are waiting.</li>`;
  }
}

function renderLog() {
  $("#logList").innerHTML = state.events.length ? state.events.map((e) => `<li>${esc(e.message)}<time>${fmtClock(e.t)}</time></li>`).join("") : "<li>No activity yet.</li>";
}

function renderRequests() {
  const q = state.queue, active = state.chargers.filter((c) => c.status !== "AVAILABLE");
  $("#reqQueueCount").textContent = q.length; $("#reqActiveCount").textContent = active.length;
  const qb = $("#reqQueueBody"), ab = $("#reqActiveBody");
  const qs = q.map((r) => r.vehicle_id).join(","), as = active.map((c) => `${c.id}${c.status}${c.vehicle_id}`).join(",");
  if (qb.dataset.sig !== qs) {
    qb.dataset.sig = qs;
    qb.innerHTML = q.length ? q.map((r) => `<tr><td><b>${r.position}</b></td><td><b>${esc(r.vehicle_id)}</b></td><td>${esc(r.model)}</td><td>${Math.round(r.current_pct)}% to ${Math.round(r.target_pct)}% of ${esc(r.battery_kwh)} kWh</td><td>${fmtClock(r.requested_at)}</td><td data-since="${r.requested_at}"></td><td><button class="btn small danger" data-cancel="${esc(r.vehicle_id)}">Remove</button></td></tr>`).join("")
      : `<tr><td colspan="7" class="table-empty">No vehicles are waiting.</td></tr>`;
  }
  if (ab.dataset.sig !== as) {
    ab.dataset.sig = as;
    ab.innerHTML = active.length ? active.map((c) => `<tr><td><b>Charger ${c.id}</b></td><td><b>${esc(c.vehicle_id)}</b></td><td>${esc(c.model)}</td><td data-prog="${c.id}"></td><td>${fmtClock(c.started_at)}</td><td><span class="chip ${CLS[c.status]}">${LABEL[c.status]}</span></td><td>${c.status === "CHARGING" ? `<button class="btn small outline" data-complete="${c.id}">Mark Completed</button>` : ""}</td></tr>`).join("")
      : `<tr><td colspan="7" class="table-empty">No active sessions. Add a request to start charging.</td></tr>`;
  }
  for (const c of active) { const t = $(`[data-prog="${c.id}"]`); if (t) t.textContent = `${Math.round(c.progress)}%`; }
}

function tickTimes() { $$("[data-since]").forEach((el) => { el.textContent = fmtDur(state.now - Number(el.dataset.since)); }); }

/* ---- live workflow (About page) */
function lit(id, ms = 1400) { const el = $(id); el.classList.add("lit"); setTimeout(() => el.classList.remove("lit"), ms); }
function renderFlow() {
  const s = state.stats, held = state.chargers.filter((c) => c.status === "COMPLETED").length;
  const t = (k, v) => { $(`[data-flow="${k}"]`).textContent = v; };
  t("arrivals", `${s.arrivals} arrivals so far`); t("permits", `${s.permits_free} of ${s.total_chargers} permits free`);
  t("charging", `${s.charging} charging now`); t("waiting", `${s.waiting} waiting`);
  t("available", `(${s.available})`); t("lcCharging", `(${s.charging})`); t("lcCompleted", `(${held})`); t("lcReleased", `(${s.completed_sessions})`);
  const rel = state.events.find((e) => e.message.includes("released by"));
  t("release", rel ? rel.message.replace(/ \(free permits.*$/, "") : "No releases yet");
  if (!prev) return;
  const p = prev.stats;
  if (s.arrivals > p.arrivals) { lit("#nodeReq"); setTimeout(() => lit("#nodeSem"), 250); setTimeout(() => lit(s.waiting > p.waiting ? "#nodeNo" : "#nodeYes"), 600); }
  else if (s.charging > p.charging) setTimeout(() => lit("#nodeYes"), 300);
  if (s.completed_sessions > p.completed_sessions) { lit("#nodeLife"); setTimeout(() => lit("#nodeRel"), 450); }
}

/* ---- charger detail drawer */
const drawer = $("#drawer"), scrim = $("#scrim");
function openDrawer(id) { drawerId = id; drawer.dataset.sig = ""; drawer.classList.add("open"); drawer.setAttribute("aria-hidden", "false"); scrim.hidden = false; renderDrawer(); $("#drawerClose").focus(); }
function closeDrawer() { drawerId = null; drawer.classList.remove("open"); drawer.setAttribute("aria-hidden", "true"); scrim.hidden = true; }
function renderDrawer() {
  if (drawerId == null) return;
  const c = state.chargers.find((x) => x.id === drawerId); if (!c) return closeDrawer();
  $("#drawerTitle").textContent = `Charger ${c.id}`;
  const body = $("#drawerBody"), sig = `${c.status}|${c.vehicle_id || ""}`;
  if (drawer.dataset.sig !== sig) {
    drawer.dataset.sig = sig;
    body.innerHTML = c.status === "AVAILABLE"
      ? `<p class="empty">This charger is free. The next vehicle in the queue, or a new request, will be assigned automatically.</p><p class="muted">Power: ${esc(c.power_kw)} kW</p>`
      : `<div class="ring ${CLS[c.status]}"><svg viewBox="0 0 150 150" aria-hidden="true"><circle class="t" cx="75" cy="75" r="60"/><circle class="f" cx="75" cy="75" r="60" stroke-dasharray="377" stroke-dashoffset="377" data-d="ring"/></svg><b data-d="pct"></b></div>
         <div><span class="pill ${CLS[c.status]}">${LABEL[c.status]}</span> <b style="margin-left:8px">${esc(c.vehicle_id)}</b> <span class="muted">${esc(c.model)}</span></div>
         <dl class="kv"><div><dt>Battery now</dt><dd data-d="batt"></dd></div><div><dt>Target</dt><dd>${Math.round(c.target_pct)}%</dd></div>
         <div><dt>Capacity</dt><dd>${esc(c.battery_kwh)} kWh</dd></div><div><dt>Power</dt><dd>${esc(c.power_kw)} kW</dd></div>
         <div><dt>Charging time</dt><dd data-d="elapsed"></dd></div><div><dt data-d="leftLabel">Time left</dt><dd data-d="left"></dd></div>
         <div><dt>Energy delivered</dt><dd data-d="energy"></dd></div><div><dt>Started</dt><dd>${fmtClock(c.started_at)}</dd></div></dl>
         ${c.status === "CHARGING" ? `<button class="btn green" type="button" data-complete="${c.id}">Mark Completed</button>` : ""}`;
  }
  if (c.status !== "AVAILABLE") {
    const d = (k) => $(`[data-d="${k}"]`, body);
    d("ring").style.strokeDashoffset = 377 * (1 - c.progress / 100);
    d("pct").textContent = `${Math.round(c.progress)}%`;
    d("batt").textContent = `${Math.round(c.battery_pct)}%`;
    d("elapsed").textContent = fmtDur(c.elapsed_s);
    d("energy").textContent = `${(c.battery_kwh * (c.battery_pct - c.start_pct) / 100).toFixed(1)} kWh`;
    if (c.status === "CHARGING") d("left").textContent = fmtDur(c.duration_s - c.elapsed_s);
    else { d("leftLabel").textContent = "Result"; d("left").textContent = c.final_status || "Completed"; }
  }
}
$("#drawerClose").addEventListener("click", closeDrawer);
scrim.addEventListener("click", closeDrawer);

/* ------------------------------------------------------------------ routing */
const VIEWS = ["dashboard", "requests", "history", "about", "settings"];
function route() {
  const view = currentView();
  VIEWS.forEach((v) => { $(`#view-${v}`).hidden = v !== view; });
  $$("[data-nav]").forEach((a) => (a.dataset.nav === view ? a.setAttribute("aria-current", "page") : a.removeAttribute("aria-current")));
  if (view === "history") loadHistory();
  if (view === "settings" && state) fillSettings();
  window.scrollTo(0, 0);
}

/* ------------------------------------------------------------------ actions */
async function complete(id, button) {
  if (button) button.disabled = true;
  try { toast((await api(`/api/chargers/${id}/complete`, { method: "POST" })).message); } catch (err) { toast(err.message, "error"); }
  refresh(true);
}
document.addEventListener("click", async (e) => {
  const goto = e.target.closest("[data-goto]");
  if (goto) {
    if (goto.dataset.goto === "history") { location.hash = "history"; return; }
    const panel = $(`#${goto.dataset.goto === "bays" ? "baysPanel" : goto.dataset.goto}`);
    panel.scrollIntoView({ behavior: "smooth", block: "center" }); panel.classList.remove("flash"); void panel.offsetWidth; panel.classList.add("flash"); return;
  }
  const btn = e.target.closest("button");
  if (btn) {
    if (btn.dataset.complete) return complete(btn.dataset.complete, btn);
    if (btn.dataset.cancel) {
      try { toast((await api(`/api/queue/${encodeURIComponent(btn.dataset.cancel)}/cancel`, { method: "POST" })).message, "info"); } catch (err) { toast(err.message, "error"); }
      return refresh(true);
    }
    if (btn.dataset.action === "add" || btn.id === "sideAdd") return openDialog();
  }
  const bay = e.target.closest(".bay");
  if (bay) openDrawer(Number(bay.dataset.id));
});
$("#bays").addEventListener("keydown", (e) => { const bay = e.target.closest(".bay"); if (bay && (e.key === "Enter" || e.key === " ") && e.target === bay) { e.preventDefault(); openDrawer(Number(bay.dataset.id)); } });

$("#btnRefresh").addEventListener("click", async () => { await refresh(true); toast("Status refreshed from the server."); });
$("#autoRefresh").addEventListener("change", () => { $("#liveLabel").textContent = $("#autoRefresh").checked ? "Live" : "Paused"; if ($("#autoRefresh").checked) refresh(); });

$("#btnSimulate").addEventListener("click", async (e) => {
  const btn = e.currentTarget; btn.disabled = true;
  try {
    const r = await api("/api/simulate", { method: "POST", body: { count: 8 } });
    const chips = r.results.map((x, i) => `<span class="chip ${x.status}" style="animation-delay:${i * 70}ms">${esc(x.vehicle_id)}: ${x.status === "charging" ? `Charger ${x.charger_id}` : x.status === "waiting" ? `Queue #${x.position}` : "Rejected"}</span>`).join("");
    const banner = $("#simBanner");
    banner.innerHTML = `<div class="banner-top"><span><b>Simulation complete.</b> ${r.total_requests} requests arrived together: ${r.charging} charging, ${r.waiting} waiting${r.rejected ? `, ${r.rejected} rejected` : ""}. ${r.free_chargers_before} charger${r.free_chargers_before === 1 ? " was" : "s were"} free beforehand.</span><button class="btn ghost small" type="button" id="bannerClose">Dismiss</button></div><div class="chips">${chips}</div>`;
    banner.hidden = false; $("#bannerClose").onclick = () => { banner.hidden = true; };
    toast(`Simulation: ${r.charging} charging, ${r.waiting} waiting.`);
  } catch (err) { toast(err.message, "error"); }
  btn.disabled = false; refresh(true);
});

/* ---- add request dialog */
$("#modelList").innerHTML = Object.keys(MODELS).map((m) => `<option value="${esc(m)}">`).join("");
const dlg = $("#requestDialog"), form = $("#requestForm");
const F = (n) => $(`[name=${n}]`, form);
function showErrors(root, fields) {
  $$("[data-err]", root).forEach((el) => { el.textContent = fields[el.dataset.err] || ""; });
  $$("input", root).forEach((i) => { const bad = Boolean(fields[i.name]); i.classList.toggle("invalid", bad); i.setAttribute("aria-invalid", bad); });
  const first = $$("input", root).find((i) => fields[i.name]); if (first) first.focus();
}
function updatePreview() {
  const kwh = parseFloat(F("battery_kwh").value), cur = +F("current_pct").value, tgt = +F("target_pct").value;
  $("#curOut").textContent = cur; $("#tgtOut").textContent = tgt;
  const pv = $("#preview");
  if (!kwh || kwh <= 0) { pv.textContent = "Enter the battery capacity to see an estimate."; return; }
  if (tgt <= cur) { pv.textContent = "Requested charge must be higher than the current level."; return; }
  const energy = kwh * (tgt - cur) / 100, power = state?.settings.power_kw || 50, speed = state?.settings.speed || 60;
  const mins = energy / power * 60;
  pv.textContent = `Needs ${energy.toFixed(1)} kWh: about ${Math.round(mins)} min at ${power} kW (about ${fmtDur(mins * 60 / speed)} in demo time).`;
}
function openDialog() { showErrors(form, {}); updatePreview(); dlg.showModal(); F("vehicle_id").focus(); }
$$("[data-close]", dlg).forEach((b) => b.addEventListener("click", () => dlg.close()));
dlg.addEventListener("click", (e) => { if (e.target === dlg) dlg.close(); });
F("model").addEventListener("input", (e) => { const kwh = MODELS[e.target.value]; if (kwh) { F("battery_kwh").value = kwh; updatePreview(); } });
F("current_pct").addEventListener("input", () => { if (+F("target_pct").value <= +F("current_pct").value) F("target_pct").value = Math.min(100, +F("current_pct").value + 1); updatePreview(); });
["battery_kwh", "target_pct"].forEach((n) => F(n).addEventListener("input", updatePreview));
form.addEventListener("submit", async (e) => {
  e.preventDefault();
  const btn = $("#submitRequest"); btn.disabled = true;
  try {
    const r = await api("/api/requests", { method: "POST", body: Object.fromEntries(new FormData(form)) });
    dlg.close(); form.reset(); toast(r.message, r.status === "charging" ? "ok" : "info"); refresh(true);
  } catch (err) {
    showErrors(form, err.fields || {});
    if (!Object.keys(err.fields || {}).length || err.status === 409) toast(err.message, "error");
  }
  btn.disabled = false;
});

/* ---- workflow page helpers */
$("#flowAdd").addEventListener("click", async () => {
  const names = Object.keys(MODELS), model = names[Math.floor(Math.random() * names.length)];
  try {
    const r = await api("/api/requests", { method: "POST", body: { vehicle_id: `TEST-${Math.floor(Math.random() * 9000 + 1000)}`, model, battery_kwh: MODELS[model], current_pct: 15 + Math.floor(Math.random() * 30), target_pct: 90 } });
    toast(r.message, r.status === "charging" ? "ok" : "info");
  } catch (err) { toast(err.message, "error"); }
  refresh(true);
});
$("#flowComplete").addEventListener("click", () => {
  const busy = state.chargers.filter((c) => c.status === "CHARGING").sort((a, b) => a.started_at - b.started_at)[0];
  if (!busy) return toast("No charger is charging right now.", "info");
  complete(busy.id);
});

/* ---- history */
let historyTimer = null, chargerOptionsFor = 0, historyRows = [], sortKey = "completed_at", sortDir = "desc";
async function loadHistory() {
  if (state && chargerOptionsFor !== state.stats.total_chargers) {
    chargerOptionsFor = state.stats.total_chargers;
    const sel = $("#hCharger"), keep = sel.value;
    sel.innerHTML = `<option value="">All chargers</option>` + state.chargers.map((c) => `<option value="${c.id}">Charger ${c.id}</option>`).join(""); sel.value = keep;
  }
  const params = new URLSearchParams({ q: $("#hSearch").value, status: $("#hStatus").value, charger: $("#hCharger").value });
  try {
    const data = await api(`/api/history?${params}`);
    historyRows = data.sessions; historyRows.filtered = Boolean(params.get("q") || params.get("status") || params.get("charger"));
    historyRows.energy = data.total_energy_kwh; drawHistory();
  } catch (err) { toast(err.message, "error"); }
}
function drawHistory() {
  const rows = [...historyRows].sort((a, b) => { const x = a[sortKey], y = b[sortKey]; return (x > y ? 1 : x < y ? -1 : 0) * (sortDir === "asc" ? 1 : -1); });
  $("#historyBody").innerHTML = rows.length ? rows.map((r) => `<tr><td><b>${esc(r.vehicle_id)}</b><div class="muted">${esc(r.model)}</div></td><td>Charger ${r.charger_id}</td><td>${fmtStamp(r.started_at)}</td><td>${fmtStamp(r.completed_at)}</td><td>${fmtDur(r.duration_s)}</td><td>${r.energy_kwh.toFixed(1)} kWh</td><td><span class="chip ${r.status === "Completed" ? "completed" : "waiting"}">${esc(r.status)}</span></td></tr>`).join("")
    : `<tr><td colspan="7" class="table-empty">${historyRows.filtered ? "No sessions match these filters. Clear the search or choose another status." : "No finished sessions yet. Completed charging sessions appear here."}</td></tr>`;
  $("#historyFoot").textContent = `${rows.length} session${rows.length === 1 ? "" : "s"}, ${(historyRows.energy || 0).toFixed(1)} kWh delivered`;
  $$("#historyTable th button").forEach((b) => { if (b.dataset.sort === sortKey) b.dataset.dir = sortDir; else delete b.dataset.dir; });
}
$("#historyTable thead").addEventListener("click", (e) => { const b = e.target.closest("[data-sort]"); if (!b) return; sortDir = sortKey === b.dataset.sort && sortDir === "desc" ? "asc" : "desc"; sortKey = b.dataset.sort; drawHistory(); });
$("#hSearch").addEventListener("input", () => { clearTimeout(historyTimer); historyTimer = setTimeout(loadHistory, 200); });
$("#hStatus").addEventListener("change", loadHistory); $("#hCharger").addEventListener("change", loadHistory);
$("#btnExport").addEventListener("click", () => {
  if (!historyRows.length) return toast("Nothing to export yet.", "info");
  const cell = (v) => `"${String(v).replace(/"/g, '""')}"`;
  const lines = [["Vehicle ID", "Model", "Charger", "Start", "Completion", "Duration (s)", "Energy (kWh)", "Status"].map(cell).join(",")]
    .concat(historyRows.map((r) => [r.vehicle_id, r.model, r.charger_id, new Date(r.started_at * 1000).toISOString(), new Date(r.completed_at * 1000).toISOString(), r.duration_s, r.energy_kwh, r.status].map(cell).join(",")));
  const a = Object.assign(document.createElement("a"), { href: URL.createObjectURL(new Blob([lines.join("\n")], { type: "text/csv" })), download: "charging-history.csv" });
  a.click(); URL.revokeObjectURL(a.href); toast("History exported as CSV.");
});

/* ---- settings */
const sForm = $("#settingsForm");
function fillSettings() { for (const [k, v] of Object.entries(state.settings)) { const i = $(`[name=${k}]`, sForm); if (i) i.value = v; } showErrors(sForm, {}); }
sForm.addEventListener("submit", async (e) => {
  e.preventDefault();
  try { await api("/api/settings", { method: "POST", body: Object.fromEntries(new FormData(sForm)) }); toast("Settings saved."); showErrors(sForm, {}); refresh(true); }
  catch (err) { showErrors(sForm, err.fields || {}); toast(err.message, "error"); }
});
$("#btnReset").addEventListener("click", async () => {
  if (!confirm("Clear all active sessions and the waiting queue?")) return;
  try { toast((await api("/api/reset", { method: "POST", body: {} })).message, "info"); } catch (err) { toast(err.message, "error"); }
  refresh(true);
});
$("#btnClearHistory").addEventListener("click", async () => {
  if (!confirm("Clear all sessions, the queue and the saved charging history? This cannot be undone.")) return;
  try { toast((await api("/api/reset", { method: "POST", body: { clear_history: true } })).message, "info"); } catch (err) { toast(err.message, "error"); }
  refresh(true);
});

/* ---- keyboard shortcuts */
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && drawerId != null && !dlg.open) return closeDrawer();
  if (e.ctrlKey || e.metaKey || e.altKey || dlg.open || /^(INPUT|TEXTAREA|SELECT)$/.test(e.target.tagName)) return;
  const k = e.key.toLowerCase();
  if (k === "n") { e.preventDefault(); openDialog(); }
  else if (k === "s" && currentView() === "dashboard") $("#btnSimulate").click();
  else if (k === "r") $("#btnRefresh").click();
});

/* ------------------------------------------------------------------ boot */
window.addEventListener("hashchange", route);
refresh(true).then(route);
setInterval(refresh, 1000);
