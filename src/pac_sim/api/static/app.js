const $ = (id) => document.getElementById(id);
let devices = [];
let timeline = [];
let scenarioList = [];

async function api(method, path, body) {
  const opt = { method, headers: { "Content-Type": "application/json" } };
  if (body !== undefined) opt.body = JSON.stringify(body);
  const res = await fetch(path, opt);
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.detail || JSON.stringify(data) || res.statusText);
  return data;
}

function fmtTime(ts) {
  const d = new Date(ts * 1000);
  return d.toLocaleTimeString([], { hour12: false }) + "." + String(d.getMilliseconds()).padStart(3, "0");
}

function escapeHtml(s) {
  return String(s).replace(/[&<>]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;" })[c]);
}

function addEvent(ev) {
  if (ev.type === "reset") {
    timeline = [];
    $("log").innerHTML = "";
    scheduleSeq(true);
    scheduleRefresh(true);
    return;
  }
  timeline.push(ev);
  if (timeline.length > 600) timeline.shift();
  const log = $("log");
  const atBottom = log.scrollHeight - log.scrollTop - log.clientHeight < 40;
  const div = document.createElement("div");
  div.className = "ev " + ev.type;
  div.innerHTML = `<span class="t">${fmtTime(ev.timestamp)}</span> ${escapeHtml(ev.summary)}`;
  log.appendChild(div);
  if (atBottom) log.scrollTop = log.scrollHeight;
  scheduleSeq(true);
  const structural = ev.type === "device.created" || ev.type === "device.deleted";
  scheduleRefresh(structural);
}

// Guard against out-of-order responses: several device fetches can be in flight
// at once (event-driven + after actions), and a slow earlier one must not
// clobber a newer one — e.g. a mid-reset snapshot overwriting the cleared list.
let _refreshSeq = 0;
async function doRefresh(withSelectors) {
  const seq = ++_refreshSeq;
  const data = await api("GET", "/api/devices");
  if (seq !== _refreshSeq) return; // superseded by a newer refresh
  devices = data;
  renderCards();
  if (withSelectors) renderSelectors();
  scheduleSeq(false);
}

// Immediate refresh (after a user action).
async function refresh() { await doRefresh(true); }

// Debounced refresh driven by the event stream, so signal values on the cards
// stay live as state changes — coalesced so a burst is one fetch.
let _refreshTimer = null, _refreshSelectors = false;
function scheduleRefresh(structural) {
  if (structural) _refreshSelectors = true;
  if (_refreshTimer) return;
  _refreshTimer = setTimeout(() => {
    _refreshTimer = null;
    const withSel = _refreshSelectors; _refreshSelectors = false;
    doRefresh(withSel).catch(() => {});
  }, 120);
}

function gooseDevices() { return devices.filter((d) => d.kind === "goose"); }
function modbusDevices() { return devices.filter((d) => d.kind === "modbus"); }

function fillSelect(sel, list) {
  const chosen = new Set(Array.from(sel.selectedOptions).map((o) => o.value));
  sel.innerHTML = list.map((d) => `<option value="${d.id}" ${chosen.has(d.id) ? "selected" : ""}>${d.name}</option>`).join("");
}
function renderSelectors() {
  fillSelect($("g-subs"), gooseDevices());
  fillSelect($("w-goose"), gooseDevices());
  fillSelect($("w-modbus"), modbusDevices());
}

function renderCards() {
  const box = $("cards");
  // Preserve what the user is mid-editing: the focused field's value + caret,
  // plus the Modbus command inputs and read results (scratch, not server state).
  const active = document.activeElement;
  const activeId = active && active.id && box.contains(active) ? active.id : null;
  const selStart = activeId && "selectionStart" in active ? active.selectionStart : null;
  const selEnd = activeId && "selectionEnd" in active ? active.selectionEnd : null;
  const activeVal = activeId ? active.value : null;
  const keep = {};
  box.querySelectorAll("input, select").forEach((el) => { if (el.id && !el.id.startsWith("sig-")) keep[el.id] = el.value; });
  box.querySelectorAll("[id^='mr-']").forEach((el) => { keep[el.id] = el.textContent; });

  box.innerHTML = devices.map(cardHtml).join("") || '<div class="meta">No devices yet — create one above.</div>';

  for (const id in keep) { const el = $(id); if (!el) continue; if (el.tagName === "DIV") el.textContent = keep[id]; else el.value = keep[id]; }
  if (activeId) {
    const el = $(activeId);
    if (el) {
      if (activeId.startsWith("sig-")) el.value = activeVal; // don't overwrite the field being typed in
      el.focus();
      if (selStart != null && el.setSelectionRange) { try { el.setSelectionRange(selStart, selEnd); } catch (e) { /* non-text input */ } }
    }
  }
}

function cardHtml(d) {
  const head = `<div class="top"><span class="dot ${d.online ? "online" : ""}"></span>
    <span class="name">${escapeHtml(d.name)}</span><span class="badge">${d.kind}</span></div>`;
  const life = `<div class="row">
    <button onclick="act('${d.id}','start')" ${d.online ? "disabled" : ""}>Start</button>
    <button onclick="act('${d.id}','stop')" ${d.online ? "" : "disabled"}>Stop</button>
    <button class="danger" onclick="del('${d.id}')">Delete</button></div>`;
  let body = "";
  if (d.kind === "goose") body = gooseBody(d);
  else if (d.kind === "modbus") body = modbusBody(d);
  else body = gatewayBody(d);
  return `<div class="card">${head}${body}${life}</div>`;
}

function signalInput(d, s) {
  const id = `sig-${d.id}-${s.name}`;
  if (s.kind === "bool") {
    return `<select id="${id}"><option value="true" ${s.value ? "selected" : ""}>true</option>` +
      `<option value="false" ${s.value ? "" : "selected"}>false</option></select>`;
  }
  return `<input type="number" step="${s.kind === "int" ? "1" : "any"}" id="${id}" value="${s.value}" />`;
}

function gooseBody(d) {
  const sigs = d.signals.map((s) => `
    <div class="sig"><span class="n">${escapeHtml(s.name)}</span>
      ${signalInput(d, s)}
      <button onclick="setSignal('${d.id}','${s.name}')">Set</button>
      <span class="meta">${s.kind}</span></div>`).join("");
  const subs = (d.subscriptions || []).map((id) => nameOf(id)).join(", ") || "—";
  const recv = Object.entries(d.last_received || {}).map(([k, v]) => `${escapeHtml(k)}: [${v}]`).join("<br/>") || "—";
  return `<div class="meta">appid <code>0x${d.appid.toString(16)}</code> · gocb <code>${escapeHtml(d.gocb_ref)}</code></div>
    ${sigs}
    <div class="meta">subscribes: ${escapeHtml(subs)}</div>
    <div class="meta">received:<br/>${recv}</div>
    <div class="row">
      <button class="primary" onclick="act('${d.id}','goose/PUBLISH')">Publish</button>
      <button class="danger" title="Inject a FORGED GOOSE frame carrying the values in the fields above, WITHOUT changing this device's real signals — an impersonation (spoofing) attack." onclick="spoofGoose('${d.id}')">Spoof ⚠</button>
      <button class="danger" title="Inject one forged frame with a maxed-out stNum. Subscribers advance their stNum high-water mark to the ceiling and then discard this device's genuine frames as stale — a protection lockout (Poisoned GOOSE DoS)." onclick="poisonGoose('${d.id}')">Poison ⚠</button>
    </div>`;
}

function modbusBody(d) {
  return `<div class="meta">serving <code>${d.host}:${d.port}</code></div>
    <div class="row">
      <select id="mt-${d.id}">
        <option value="coils">coils</option>
        <option value="discrete_inputs">discrete_inputs</option>
        <option value="holding_registers">holding_registers</option>
        <option value="input_registers">input_registers</option>
      </select>
      <input type="number" id="ma-${d.id}" value="0" title="address" />
      <input type="number" id="mv-${d.id}" value="1" title="value" />
      <button onclick="mbWrite('${d.id}')">Write</button>
      <button onclick="mbRead('${d.id}')">Read</button>
    </div>
    <div class="meta" id="mr-${d.id}"></div>`;
}

function gatewayBody(d) {
  const maps = d.mappings.map((m) => `${m.direction} ${m.signal} → ${m.table}[${m.address}]`).join("<br/>") || "—";
  const scan = d.polls_modbus ? `scanning Modbus every ${d.poll_interval_ms} ms` : "no Modbus→GOOSE polling";
  return `<div class="meta">${escapeHtml(nameOf(d.goose_id))} ↔ ${escapeHtml(nameOf(d.modbus_id))}</div>
    <div class="meta">${maps}</div>
    <div class="meta">${scan}</div>
    <div class="row"><button onclick="act('${d.id}','gateway/PUMP')">Force scan now</button></div>`;
}

function nameOf(id) { const d = devices.find((x) => x.id === id); return d ? d.name : id; }

async function guard(fn, errId) {
  try { if (errId) $(errId).textContent = ""; await fn(); await refresh(); }
  catch (e) { if (errId) $(errId).textContent = e.message; else alert(e.message); }
}

async function act(id, what) {
  if (what === "goose/PUBLISH") return guard(() => api("POST", `/api/devices/goose/${id}/publish`));
  if (what === "gateway/PUMP") return guard(() => api("POST", `/api/devices/gateway/${id}/pump`));
  return guard(() => api("POST", `/api/devices/${id}/${what}`));
}
async function del(id) { return guard(() => api("DELETE", `/api/devices/${id}`)); }

function signalKind(id, name) {
  const d = devices.find((x) => x.id === id);
  const s = d && d.signals ? d.signals.find((x) => x.name === name) : null;
  return s ? s.kind : "float";
}
async function setSignal(id, name) {
  const raw = $(`sig-${id}-${name}`).value;
  const kind = signalKind(id, name);
  let value;
  if (kind === "bool") {
    value = raw === "true";
  } else {
    value = kind === "int" ? Math.trunc(Number(raw)) : Number(raw);
    if (!Number.isFinite(value)) { alert(`${name}: enter a ${kind}`); return; }
  }
  return guard(() => api("POST", `/api/devices/goose/${id}/signal`, { name, value }));
}

// Attack: forge a GOOSE frame impersonating this device, using the values currently in the
// card's signal fields as the payload — WITHOUT calling Set, so the device's real signals are
// left untouched. That gap (real device says false, subscribers get true) is the whole point.
async function spoofGoose(id) {
  const d = devices.find((x) => x.id === id);
  if (!d) return;
  const overrides = {};
  for (const s of d.signals || []) {
    const raw = $(`sig-${id}-${s.name}`).value;
    if (s.kind === "bool") { overrides[s.name] = raw === "true"; continue; }
    const v = s.kind === "int" ? Math.trunc(Number(raw)) : Number(raw);
    if (!Number.isFinite(v)) { alert(`${s.name}: enter a ${s.kind}`); return; }
    overrides[s.name] = v;
  }
  return guard(() => api("POST", `/api/devices/goose/${id}/spoof`, { overrides }));
}

// Attack: inject one forged frame with a maxed-out stNum. It carries the current (benign) values,
// so nothing visibly changes — but subscribers advance their stNum high-water mark to the ceiling
// and then drop this device's genuine frames as stale (Poisoned GOOSE / protection lockout).
async function poisonGoose(id) {
  return guard(() => api("POST", `/api/devices/goose/${id}/poison`, {}));
}

async function mbWrite(id) {
  const table = $(`mt-${id}`).value, address = Number($(`ma-${id}`).value), value = Number($(`mv-${id}`).value);
  return guard(() => api("POST", `/api/devices/modbus/${id}/write`, { table, address, values: [value] }));
}
async function mbRead(id) {
  const table = $(`mt-${id}`).value, address = Number($(`ma-${id}`).value);
  try {
    const r = await api("GET", `/api/devices/modbus/${id}/read?table=${table}&address=${address}&count=1`);
    $(`mr-${id}`).textContent = `${table}[${address}] = ${r.values}`;
  } catch (e) { $(`mr-${id}`).textContent = e.message; }
}

async function createGoose() {
  const name = $("g-name").value.trim();
  const KINDS = ["bool", "int", "float"];
  let bad = null;
  const signals = $("g-signals").value.split(",").map((s) => s.trim()).filter(Boolean).map((s) => {
    const [n, rawKind] = s.split(":").map((x) => x.trim());
    const kind = rawKind || "bool";
    if (!KINDS.includes(kind)) bad = kind;
    return { name: n, kind, value: kind === "bool" ? false : 0 };
  });
  if (bad !== null) { $("g-err").textContent = `unknown type "${bad}" — use bool, int or float`; return; }
  const subscribes_to = Array.from($("g-subs").selectedOptions).map((o) => o.value);
  return guard(async () => { await api("POST", "/api/devices/goose", { name, signals, subscribes_to }); $("g-name").value = ""; $("g-signals").value = ""; }, "g-err");
}

async function createModbus() {
  const name = $("m-name").value.trim();
  const portRaw = $("m-port").value.trim();
  const port = portRaw ? Number(portRaw) : null;
  return guard(async () => { await api("POST", "/api/devices/modbus", { name, port }); $("m-name").value = ""; $("m-port").value = ""; }, "m-err");
}

async function createGateway() {
  const name = $("w-name").value.trim();
  const goose_id = $("w-goose").value, modbus_id = $("w-modbus").value;
  const mappings = $("w-maps").value.split("\n").map((l) => l.trim()).filter(Boolean).map((l) => {
    const [direction, signal, table, address] = l.split(/\s+/);
    return { direction, signal, table, address: Number(address) };
  });
  const poll_interval_ms = Number($("w-poll").value) || 1000;
  return guard(async () => { await api("POST", "/api/devices/gateway", { name, goose_id, modbus_id, mappings, poll_interval_ms }); $("w-name").value = ""; $("w-maps").value = ""; }, "w-err");
}

/* ---- Preset scenarios --------------------------------------------------- */
async function loadScenarios() {
  scenarioList = await api("GET", "/api/scenarios");
  $("scenario").innerHTML = scenarioList.map((s) => `<option value="${s.id}">${s.name}</option>`).join("");
  updateScenarioDesc();
}
function updateScenarioDesc() {
  const s = scenarioList.find((x) => x.id === $("scenario").value);
  $("scenario-desc").textContent = s ? s.description : "";
}
async function loadScenario() {
  const id = $("scenario").value;
  if (devices.length && !confirm("Replace the current devices with this preset?")) return;
  return guard(() => api("POST", `/api/scenarios/${id}`));
}
async function clearAll() {
  if (devices.length && !confirm("Delete all devices?")) return;
  return guard(() => api("POST", "/api/reset"));
}

/* ---- Live sequence diagram + device internal state ---------------------- */
const SEQ_TYPES = new Set([
  "goose.published", "goose.delivered", "goose.stale", "gateway.rx", "gateway.bridge",
  "gateway.scan", "gateway.pump", "modbus.read", "modbus.write", "signal.set",
  "device.started", "device.stopped", "error", "attack.injected",
]);
// Colours carry the *mark* (arrow / dot); every step also has a text label, so
// identity is never colour-alone.
const SEQ_COLOR = {
  "goose.published": "var(--pub)", "goose.delivered": "var(--accent)",
  "gateway.rx": "var(--warn)", "gateway.bridge": "var(--warn)",
  "gateway.scan": "var(--warn)", "gateway.pump": "var(--warn)",
  "modbus.read": "var(--ok)", "modbus.write": "var(--ok)",
  "signal.set": "var(--muted)", "device.started": "var(--ok)",
  "device.stopped": "var(--off)", "error": "var(--err)",
  "attack.injected": "var(--err)", "goose.stale": "var(--warn)",
};

function seqLabel(e) {
  const d = e.detail || {};
  switch (e.type) {
    case "attack.injected": return `⚠ SPOOF st${d.st_num} ${JSON.stringify(d.values)}`;
    case "goose.published": return `publish st${d.st_num} sq${d.sq_num}`;
    case "goose.delivered": return `${JSON.stringify(d.values)}${d.state_changed ? " ⚡" : ""}`;
    case "goose.stale": return `✖ IGNORED st${d.st_num} ≤ ${d.watermark}`;
    case "gateway.rx": return `GOOSE ${JSON.stringify(d.values)}`;
    case "gateway.bridge": return "write →MB";
    case "gateway.scan": return "read Modbus";
    case "gateway.pump": return "set →publish";
    case "modbus.read": return `read ${d.table}[${d.address}]=${JSON.stringify(d.values)}`;
    case "modbus.write": return `write ${d.table}[${d.address}]=${JSON.stringify(d.values)}`;
    case "signal.set": return e.summary.replace(/^[^.]*\./, "");
    case "device.started": return "▲ online";
    case "device.stopped": return "▼ offline";
    case "error": return e.summary;
    default: return e.type;
  }
}

// The GOOSE internal state, from whichever role is more recently active:
//  - as a publisher: its own stNum/sqNum;
//  - as a subscriber: what it last received and from whom.
// In both cases "stale" means no message within timeAllowedToLive (the GOOSE
// liveness state machine).
function gooseState(id) {
  let pub = null, rx = null;
  for (let i = timeline.length - 1; i >= 0 && (!pub || !rx); i--) {
    const e = timeline[i];
    if (!pub && e.type === "goose.published" && e.detail.device === id) pub = e;
    if (!rx && e.type === "goose.delivered" && e.detail.target === id) rx = e;
  }
  const chosen = !pub ? rx : !rx ? pub : pub.timestamp >= rx.timestamp ? pub : rx;
  if (!chosen) return { role: "idle", age: "", stale: false };
  const d = chosen.detail;
  const age = Date.now() / 1000 - chosen.timestamp;
  const tal = d.tal != null ? d.tal / 1000 : null;
  const stale = tal != null && age > tal;
  const role = chosen === pub ? `pub st${d.st_num} sq${d.sq_num}` : `rx ${nameOf(d.source)} st${d.st_num} sq${d.sq_num}`;
  return { role, age: `${age.toFixed(1)}s`, stale };
}

function arrowSvg(x1, x2, y, color, w) {
  const dir = x2 > x1 ? 1 : -1, tx = x2 - dir * 7;
  return `<line x1="${x1}" y1="${y}" x2="${tx}" y2="${y}" style="stroke:${color};stroke-width:${w}"/>`
    + `<polygon points="${x2},${y} ${tx},${y - 4} ${tx},${y + 4}" style="fill:${color}"/>`;
}

function renderSequence(scrollToBottom) {
  const box = $("seq");
  if (!devices.length) { box.innerHTML = '<div class="empty">No devices yet — create some to see their message exchanges.</div>'; return; }
  const GUT = 96, COL = 150, ROW = 34, PAD = 16;
  const idx = {}; devices.forEach((p, i) => (idx[p.id] = i));
  // Skip events that only reference devices which no longer exist (e.g. one
  // deleted mid-session), so they don't linger as stray rows under the columns.
  const refs = (e) => [e.detail.device, e.detail.source, e.detail.target].filter((v) => v != null);
  const live = (e) => { const r = refs(e); return !r.length || r.some((id) => idx[id] != null); };
  const evs = timeline.filter((e) => SEQ_TYPES.has(e.type) && live(e)).slice(-80);
  const width = GUT + devices.length * COL;
  const height = Math.max(ROW, evs.length * ROW) + PAD;

  let head = `<div id="seq-head" style="width:${width}px"><div class="seq-gutter"></div>`;
  for (const p of devices) {
    const dot = `<span class="dot ${p.online ? "online" : ""}"></span>`;
    let ps;
    if (p.kind === "goose") {
      const s = gooseState(p.id);
      const badge = s.stale ? '<span class="stale">stale</span>' : "";
      ps = `<div class="ps">${escapeHtml(s.role)}</div><div class="ps age">${s.age}${badge}</div>`;
    } else if (p.kind === "modbus") ps = `<div class="ps">${escapeHtml(p.host)}:${p.port}</div>`;
    else ps = `<div class="ps">${p.online ? `scan ${p.poll_interval_ms}ms` : "idle"}</div>`;
    head += `<div class="ptile"><div class="pn">${dot}<span class="nm">${escapeHtml(p.name)}</span></div><div class="pk">${p.kind}</div>${ps}</div>`;
  }
  head += "</div>";

  let s = `<svg id="seq-svg" width="${width}" height="${height}" viewBox="0 0 ${width} ${height}">`;
  devices.forEach((p, i) => {
    const x = GUT + i * COL + COL / 2;
    s += `<line class="lifeline ${p.online ? "on" : ""}" x1="${x}" y1="0" x2="${x}" y2="${height}"/>`;
  });
  let prev = null;
  evs.forEach((e, j) => {
    const y = j * ROW + ROW / 2 + 4;
    const dt = prev != null ? `+${((e.timestamp - prev) * 1000).toFixed(0)}ms` : "";
    prev = e.timestamp;
    s += `<text class="ts" x="6" y="${y}">${fmtTime(e.timestamp)}</text>`;
    if (dt) s += `<text class="dt" x="6" y="${y + 11}">${dt}</text>`;
    const color = SEQ_COLOR[e.type] || "var(--muted)";
    const from = e.detail.source, to = e.detail.target;
    const cross = from != null && to != null && idx[from] != null && idx[to] != null && from !== to;
    if (cross) {
      const x1 = GUT + idx[from] * COL + COL / 2, x2 = GUT + idx[to] * COL + COL / 2;
      s += arrowSvg(x1, x2, y - 4, color, e.detail.state_changed ? 3 : 2);
      s += `<text class="msg" text-anchor="middle" x="${(x1 + x2) / 2}" y="${y - 8}">${escapeHtml(seqLabel(e))}</text>`;
    } else {
      const dev = e.detail.device != null ? e.detail.device : from != null ? from : to;
      if (dev != null && idx[dev] != null) {
        const x = GUT + idx[dev] * COL + COL / 2;
        s += `<circle cx="${x}" cy="${y - 4}" r="4" style="fill:${color}"/>`;
        s += `<text class="msg self" x="${x + 10}" y="${y}">${escapeHtml(seqLabel(e))}</text>`;
      } else {
        s += `<text class="msg" x="${GUT}" y="${y}">${escapeHtml(e.summary)}</text>`;
      }
    }
  });
  s += "</svg>";

  const keepTop = box.scrollTop, keepLeft = box.scrollLeft;
  box.innerHTML = head + s;
  if (scrollToBottom) box.scrollTop = box.scrollHeight;
  else { box.scrollTop = keepTop; box.scrollLeft = keepLeft; }
}

let _seqDirty = false, _seqScroll = false;
function scheduleSeq(scroll) {
  if (scroll) _seqScroll = true;
  if (_seqDirty) return;
  _seqDirty = true;
  requestAnimationFrame(() => { _seqDirty = false; const sc = _seqScroll; _seqScroll = false; renderSequence(sc); });
}

function connect() {
  const proto = location.protocol === "https:" ? "wss" : "ws";
  const ws = new WebSocket(`${proto}://${location.host}/ws`);
  ws.onopen = () => { $("conn").textContent = "● live"; $("conn").className = "live"; };
  ws.onclose = () => { $("conn").textContent = "○ disconnected — retrying"; $("conn").className = ""; setTimeout(connect, 1500); };
  ws.onmessage = (m) => addEvent(JSON.parse(m.data));
}

loadScenarios();
refresh();
connect();
setInterval(() => scheduleSeq(false), 500); // keep the "age since publish" / staleness live
