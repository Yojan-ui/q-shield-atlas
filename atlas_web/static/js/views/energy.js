// /energy (public): live solar microgrid controller. Every number comes from the ESP32 over Web Serial
// (hardware/esp32-meter), the Open-Meteo forecast (/api/energy/forecast) or a recorded session file. Without
// a device line for 5 s it says "Device offline" and offers the last recorded session, labelled as recorded.
import { h } from "../dom.js";
import { stat } from "../components/stat.js";
import { chip } from "../components/chip.js";
import { pageHead } from "../components/page.js";
import { mountScene, section, stage, viewCss } from "./common.js";
import { buildEnergy } from "../scenes/energy.js";

const WINDOW_S = 300, OFFLINE_MS = 5000, UPLOAD_MS = 30000, REPLAY_SPEED = 10;
const NOT_OPERATOR = "operator sign-in required";
// writes: the server will not take any more (auth, store full) / will refuse this same request again
const shut = (err) => (err.status === 507 ? err.code !== "write_failed" : [401, 403, 409, 413].includes(err.status));
const final = (err) => shut(err) || (err.status >= 400 && err.status < 500 && err.status !== 429);
const fmt = (x, d) => (x === null || x === undefined ? "–" : Number(x).toFixed(d));
const sid = (d) => d.toISOString().replace(/[-:]/g, "").replace(/\.\d+Z$/, "Z");
const hhmm = (iso) => new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
const css = (n) => getComputedStyle(document.documentElement).getPropertyValue(n).trim() || "#fff";
const NONE = { text: "no reading" };
const blank = (opts) => stat({ ...opts, cell: NONE });
const watts = (mW) => (mW === null ? null : mW / 1000);
const isReading = (o) => o && typeof o.ts === "number" && typeof o.critical === "boolean" && typeof o.flexible === "boolean";

function pctOf(v, curve) {
  if (v === null || v === undefined || !curve || !curve.length) return null;
  if (v <= curve[0][0]) return curve[0][1];
  for (let i = 1; i < curve.length; i++) if (v <= curve[i][0]) {
    const [v0, p0] = curve[i - 1], [v1, p1] = curve[i];
    return p0 + ((v - v0) / (v1 - v0)) * (p1 - p0);
  }
  return curve[curve.length - 1][1];
}

// size the canvas for the screen, clear it and draw its border
function frame(c) {
  const r = c.getBoundingClientRect(), d = devicePixelRatio || 1;
  c.width = Math.max(1, r.width * d); c.height = Math.max(1, r.height * d);
  const g = c.getContext("2d"), W = r.width, H = r.height;
  g.setTransform(d, 0, 0, d, 0, 0); g.clearRect(0, 0, W, H);
  g.strokeStyle = css("--hairline"); g.strokeRect(0.5, 0.5, W - 1, H - 1);
  return [g, W, H];
}
const ink = (g, px) => { g.fillStyle = css("--text-3"); g.font = `${px}px ${css("--font-mono")}`; };

export async function mount(ctx) {
  await viewCss("energy");
  const S = {
    mode: "idle", port: null, reader: null, closed: null, readings: [], uploaded: 0, session: null, lastLineAt: 0,
    fc: null, plan: null, layer: null, replayTimer: 0, recorded: null, hasSerial: typeof navigator !== "undefined" && "serial" in navigator,
    noSign: "", noSave: "", saveErr: "",  // why writes are stopped or failing
  };
  if (!ctx.me || !["operator", "admin"].includes(ctx.me.role)) S.noSign = S.noSave = NOT_OPERATOR;  // never post what will be refused
  const src = (what) => ({ source: what, ts: S.mode === "replay" ? `recorded ${S.recorded}` : "live" });
  const cell = (value, digits, what) => ((value ?? null) === null ? NONE : { kind: "number", value, text: value.toFixed(digits), digits, source: src(what) });

  // ----- header + connection -----
  const connectBtn = h("button", { class: "btn primary", type: "button", text: "Connect device", disabled: !S.hasSerial, onclick: () => connect() });
  const csvBtn = h("button", { class: "btn", type: "button", text: "Download session CSV", disabled: true, onclick: () => downloadCsv() });
  const status = h("div", { class: "en-status", role: "status" });
  const banner = h("div", { class: "en-banner", hidden: true });
  ctx.root.append(h("div", { class: "grid" }, h("div", { class: "span-12" },
    pageHead(ctx, { route: "energy", title: "Solar microgrid", headline: "Measures solar and load in real time, reads the solar forecast, and decides which loads stay on so the critical load never goes dark.",
      actions: [connectBtn, csvBtn] }),
    S.hasSerial ? null : h("p", { class: "fine", text: "Web Serial is not available in this browser. Use Chrome or Edge on localhost (a secure context) to connect the ESP32." }),
    status, banner)));

  // ----- 3D stage + 2D fallback -----
  const fb = h("div", { class: "en-fb" });
  const labelsEl = h("div", { class: "en3-labels" });
  const stageEl = stage(ctx, { label: "Solar panel, battery, critical light and flexible fan, driven by the device readings.", fallback: fb });
  stageEl.append(labelsEl);

  // ----- live cards -----
  const sSolar = blank({ label: "solar", unit: "W · INA219 0x40" });
  const sBatt = blank({ label: "battery", unit: "V" });
  const sLoad = blank({ label: "load", unit: "W · INA219 0x41" });
  const loadRow = (name, what) => { const c = h("span"), r = h("span", { class: "fine" }); return { el: h("div", { class: "en-load" }, h("b", { text: name }), h("span", { class: "fine", text: what }), c, r), c, r }; };
  const lCrit = loadRow("CRITICAL", "LED · GPIO26"), lFlex = loadRow("FLEXIBLE", "fan · GPIO27");
  const live = h("canvas", { class: "en-chart" }), fcCanvas = h("canvas", { class: "en-chart fc" });
  const fcInfo = h("div", { class: "fine en-fcinfo" });
  const sHarv = blank({ label: "harvested", unit: "Wh (solar, integrated)" });
  const sUsed = blank({ label: "used", unit: "Wh (load, integrated)" });
  const sUp = blank({ label: "critical-load uptime", unit: "% of measured time" });
  const sShift = blank({ label: "flexible load shifted", unit: "min held off by plan" });
  const statsEl = h("div", { class: "stats en-stats" }, sHarv, sUsed, sUp, sShift);
  const shiftNote = h("p", { class: "fine" });
  const log = h("ol", { class: "en-log", "aria-live": "polite" });
  ctx.root.append(h("div", { class: "grid" },
    h("div", { class: "span-12" }, stageEl),
    section("Live", [h("div", { class: "stats en-cards" }, sSolar, sBatt, sLoad), h("div", { class: "en-loads" }, lCrit.el, lFlex.el),
      live, h("p", { class: "fine en-legend" }, h("span", { class: "k solar", text: "solar W" }), h("span", { class: "k load", text: "load W" }), " · last 5 minutes")]),
    section("Solar forecast", [fcCanvas, fcInfo]),
    section("Session", [statsEl, shiftNote]),
    section("Decision log", [h("p", { class: "fine", text: "Each load change and plan is signed with ML-DSA-65 into runs/energy/ledger.jsonl (separate from the workspace ledgers)." }), log])));

  // ----- rendering -----
  const writeNote = () => {
    if (S.mode === "replay") return "";
    if (S.noSave === NOT_OPERATOR) return ` · Decisions are not signed and this session is not saved until you sign in as an operator.${S.readings.length ? " Signing in leaves this page: download the CSV first to keep these readings." : ""}`;
    const unsaved = S.noSave || S.saveErr;
    return (S.noSign ? ` · Decisions are not signed: ${S.noSign}` : "") + (unsaved ? ` · Session not saved: ${unsaved}` : "");
  };
  const refused = (err) => {
    if (err.status !== 401 && err.code !== "forbidden") return err.message;
    return (S.noSign = S.noSave = NOT_OPERATOR);
  };

  const setStatus = () => {
    const m = S.mode;
    status.replaceChildren(
      m === "live" ? chip("ok", "Live · device connected") : m === "offline" ? chip("FAIL", "Device offline")
        : m === "replay" ? chip("recorded", `Recorded ${new Date(S.recorded).toLocaleString()} · replay ${REPLAY_SPEED}×`) : chip("idle", "No device connected"),
      h("span", { class: "fine", text: (S.readings.length ? ` ${S.readings.length} readings this session` : "") + writeNote() }));
    csvBtn.disabled = !S.readings.length;
  };

  const drawLive = () => {
    const [g, W, H] = frame(live), now = S.readings.length ? S.readings.at(-1)._t : 0;
    const pts = S.readings.filter((r) => now - r._t <= WINDOW_S * 1000);
    if (!pts.length) { ink(g, 14); g.fillText("no readings yet", 12, H / 2); return; }
    const vals = pts.flatMap((r) => [r.solarmW, r.loadmW]).filter((x) => x !== null).map((x) => x / 1000);
    const max = Math.max(0.1, ...vals) * 1.1;
    const line = (key, color) => {
      g.strokeStyle = color; g.lineWidth = 1.5; g.beginPath(); let on = false;
      for (const r of pts) {
        if (r[key] === null) { on = false; continue; }
        const x = W - ((now - r._t) / (WINDOW_S * 1000)) * W, y = H - (r[key] / 1000 / max) * (H - 8) - 4;
        on ? g.lineTo(x, y) : g.moveTo(x, y); on = true;
      }
      g.stroke();
    };
    line("solarmW", css("--pqc")); line("loadmW", css("--text"));
    ink(g, 12); g.fillText(`${max.toFixed(2)} W`, 6, 14); g.fillText("0", 6, H - 6);
  };

  const drawForecast = () => {
    const [g, W, H] = frame(fcCanvas), f = S.fc;
    const rows = f && f.hourly ? f.hourly : [];
    if (!rows.length) { ink(g, 14); g.fillText(f && f.message ? "forecast not configured" : f && f.error ? "forecast unavailable" : "loading forecast…", 12, H / 2); return; }
    const max = Math.max(50, ...rows.map((r) => r.shortwave_wm2 || 0)), bw = W / rows.length;
    rows.forEach((r, i) => {
      const v = r.shortwave_wm2, bh = v === null ? 0 : (v / max) * (H - 30);
      g.fillStyle = v === null ? css("--hairline") : css("--caution"); g.fillRect(i * bw + 3, H - 18 - bh, bw - 6, bh);
      ink(g, 11);
      if (i % 2 === 0) g.fillText(hhmm(r.time), i * bw + 3, H - 5);
    });
    g.fillText(`${Math.round(max)} W/m²`, 6, 13);
  };

  const fcText = () => {
    const f = S.fc, a = f && f.assumptions;
    if (!f) return fcInfo.replaceChildren("Loading forecast…");
    if (f.message) return fcInfo.replaceChildren(f.message);
    if (f.error) return fcInfo.replaceChildren(`${f.error} (tried ${f.attempted_at}). No plan is sent without a forecast.`);
    fcInfo.replaceChildren(
      h("span", { text: `Shortwave radiation, next ${f.hours_with_data} h: ${fmt(f.sum_wh_m2, 0)} Wh/m² summed. ` }),
      chip("assumption", `little sun = below ${a.little_sun_wh_per_m2} Wh/m²`),
      h("span", { text: ` · fetched ${new Date(f.fetched_at).toLocaleString()}${f.cached ? ` (cached ${f.cache_age_s} s)` : ""} · ` }),
      h("a", { href: f.source_url, "data-external": "", target: "_blank", rel: "noopener", text: f.source }),
      h("span", { text: S.plan ? ` · current plan: ${S.plan.replaceAll("_", " ")}` : "" }));
  };

  // session statistics from the readings (device ts deltas; gaps over 5 s are not integrated)
  const recompute = () => {
    let solarWh = 0, usedWh = 0, tot = 0, up = 0, planOff = 0, battOff = 0, sumOn = 0, nOn = 0, sumOff = 0, nOff = 0;
    for (let i = 1; i < S.readings.length; i++) {
      const a = S.readings[i - 1], b = S.readings[i], dt = (b.ts - a.ts) / 1000;
      if (!(dt > 0 && dt <= 5)) continue;
      if (a.solarmW !== null) solarWh += (a.solarmW / 1000) * dt / 3600;
      if (a.loadmW !== null) usedWh += (a.loadmW / 1000) * dt / 3600;
      tot += dt; if (a.critical) up += dt;
      if (!a.flexible) { if (/plan/i.test(a.reason)) planOff += dt; else battOff += dt; }
    }
    for (const r of S.readings) if (r.critical && r.loadmW !== null) { if (r.flexible) { sumOn += r.loadmW; nOn++; } else { sumOff += r.loadmW; nOff++; } }
    const sum = (v, d) => cell(v, d, "integrated from device readings");
    if (tot > 0) { sHarv.update(sum(solarWh, 3)); sUsed.update(sum(usedWh, 3)); sUp.update(sum((up / tot) * 100, 1)); sShift.update(sum(planOff / 60, 1)); }
    const flexW = nOn >= 10 && nOff >= 10 ? (sumOn / nOn - sumOff / nOff) / 1000 : null;
    shiftNote.textContent = tot > 0 ? `Flexible off by battery rule: ${(battOff / 60).toFixed(1)} min. `
      + (flexW !== null && flexW > 0 ? `Measured fan draw ≈ ${flexW.toFixed(2)} W (load with fan on minus fan off), so ≈ ${(flexW * planOff / 3600).toFixed(3)} Wh moved out of this window by the plan.`
        : "Fan draw not yet measured in both states (needs 10+ readings each), so no Wh is estimated for the shift.") : "";
  };

  const logLine = (text, extra = null, tone = "") => {
    const li = h("li", { class: tone }, h("span", { class: "num fine", text: new Date().toLocaleTimeString() }), h("span", { text }), extra);
    log.prepend(li);
    while (log.children.length > 200) log.lastChild.remove();
    return li;
  };

  const sign = async (body, text, recorded) => {
    if (recorded) { logLine(`${text} (recorded session, not re-signed)`, null, "rec"); return; }
    if (S.noSign) { logLine(text, h("span", { class: "fine", text: `not signed: ${S.noSign}` }), "err"); return; }
    const li = logLine(text, h("span", { class: "fine", text: "signing…" }));
    try {
      const r = await ctx.api.post("/api/energy/decision", body, { quiet: true });
      li.lastChild.textContent = `#${r.entry.index} · ${r.entry.alg} · sig ${r.sig_prefix}…`;
    } catch (err) {
      const why = refused(err);
      if (shut(err)) S.noSign ||= why;
      li.lastChild.textContent = `not signed: ${why}`; li.classList.add("err"); setStatus();
    }
  };

  const onReading = (r, recorded = false) => {
    const prev = S.readings.at(-1);
    r._t = recorded ? (S.readings.length ? prev._t + Math.max(0, r.ts - prev.ts) : 0) : Date.now();
    S.readings.push(r);
    const a = S.fc && S.fc.assumptions, pct = a ? pctOf(r.battV, a.battery_curve) : null;
    sSolar.update(cell(watts(r.solarmW), 2, "ESP32 · INA219 0x40 solarmW"));
    sBatt.update(cell(r.battV, 2, "ESP32 · INA219 0x41 bus + shunt V"));
    sBatt.querySelector(".unit").textContent = pct === null ? "V" : `V · ≈ ${Math.round(pct)} % (estimate, assumed Li-ion curve)`;
    sLoad.update(cell(watts(r.loadmW), 2, "ESP32 · INA219 0x41 loadmW"));
    lCrit.c.replaceChildren(chip(r.critical ? "ok" : "FAIL", r.critical ? "on" : "off")); lFlex.c.replaceChildren(chip(r.flexible ? "ok" : "idle", r.flexible ? "on" : "off"));
    lCrit.r.textContent = lFlex.r.textContent = `device: ${r.reason}`;
    fb.replaceChildren(h("p", { class: "fine", text: `Panel ${fmt(watts(r.solarmW), 2)} W → battery ${fmt(r.battV, 2)} V${pct === null ? "" : ` (≈ ${Math.round(pct)} %)`} → light ${r.critical ? "on" : "off"}, fan ${r.flexible ? "on" : "off"}.` }));
    if (S.layer) S.layer.set(r, pct);
    if (prev) for (const load of ["critical", "flexible"]) if (prev[load] !== r[load]) {
      const text = `${load.toUpperCase()} ${r[load] ? "on" : "off"}: ${r.reason}`;
      if (S.layer) S.layer.flash(load, `${load.toUpperCase()} ${r[load] ? "ON" : "OFF"} · ${r.reason}`);
      const { _t, ...reading } = r;
      sign({ kind: "load_change", load, on: r[load], reason: r.reason, reading }, text, recorded);
    }
    if (!recorded && S.readings.length === 1) evaluatePlan();
    recompute(); drawLive(); setStatus();
  };

  // ----- plan from the forecast -----
  const evaluatePlan = async () => {
    const f = S.fc, a = f && f.assumptions;
    if (S.mode !== "live" || !f || !f.configured || f.error || (f.sum_wh_m2 ?? null) === null) return;
    const want = f.sum_wh_m2 < a.little_sun_wh_per_m2 ? "hold_flexible_off" : "allow_flexible";
    if (want === S.plan || (want === "allow_flexible" && S.plan === null)) return;  // the device starts in "allow"
    S.plan = want;
    const reason = want === "hold_flexible_off"
      ? `Forecast: ${f.sum_wh_m2} Wh/m² over the next ${f.hours_with_data} h is below ${a.little_sun_wh_per_m2} Wh/m² (assumption): little sun ahead, hold flexible off to keep the battery for the critical load`
      : `Forecast: ${f.sum_wh_m2} Wh/m² over the next ${f.hours_with_data} h is at or above ${a.little_sun_wh_per_m2} Wh/m² (assumption): allow flexible`;
    await write({ plan: want });
    if (S.layer) S.layer.flash("flexible", want === "hold_flexible_off" ? "PLAN · hold flexible off" : "PLAN · allow flexible");
    const last = S.readings.at(-1), { _t, ...reading } = last || {};
    sign({ kind: "plan", plan: want, reason, reading: last ? reading : null,
      forecast: { fetched_at: f.fetched_at, source_url: f.source_url, sum_wh_m2: f.sum_wh_m2, threshold_wh_m2: a.little_sun_wh_per_m2, hours_with_data: f.hours_with_data } }, `Plan sent: ${want.replaceAll("_", " ")}. ${reason}`);
    fcText();
  };

  const loadForecast = async () => {
    try { S.fc = await ctx.api.get("/api/energy/forecast", { signal: ctx.signal }); }
    catch (err) { if (ctx.signal.aborted) return; S.fc = { error: err.message, attempted_at: new Date().toISOString() }; }
    drawForecast(); fcText(); evaluatePlan();
  };

  function downloadCsv() {
    const keys = ["rx", "ts", "solarV", "solarmA", "solarmW", "battV", "loadmA", "loadmW", "critical", "flexible", "reason"];
    const field = (v) => (/[",\r\n]/.test(v) ? `"${String(v).replaceAll('"', '""')}"` : v ?? "");
    const text = [keys, ...S.readings.map((r) => keys.map((k) => r[k]))].map((row) => row.map(field).join(",")).join("\n");
    const url = URL.createObjectURL(new Blob([text], { type: "text/csv" }));
    h("a", { href: url, download: `energy-${S.mode === "replay" ? "recorded" : S.session}.csv` }).click();
    URL.revokeObjectURL(url);
  }

  // ----- serial -----
  const write = async (obj) => {
    if (!S.port || !S.port.writable) return;
    const w = S.port.writable.getWriter();
    try { await w.write(new TextEncoder().encode(JSON.stringify(obj) + "\n")); } finally { w.releaseLock(); }
  };

  const onLine = (line) => {
    let o; try { o = JSON.parse(line); } catch { return; }
    S.lastLineAt = Date.now();
    if (S.mode !== "live") { S.mode = "live"; banner.hidden = true; setStatus(); }
    if (isReading(o)) onReading({ ...o, rx: new Date().toISOString() });
    else if (o.ack) logLine(`Device acknowledged plan: ${String(o.plan).replaceAll("_", " ")}`);
    else if (o.error) logLine(`Device: ${o.error}`, null, "err");
  };

  async function connect() {
    if (!S.hasSerial) return;
    let port;
    try { port = await navigator.serial.requestPort(); await port.open({ baudRate: 115200 }); }
    catch (err) { if (err.name !== "NotFoundError") logLine(`Could not open the serial port: ${err.message}`, null, "err"); return; }
    clearTimeout(S.replayTimer); reset();
    S.port = port; S.session = sid(new Date()); S.lastLineAt = Date.now(); S.mode = "live"; S.plan = null;
    connectBtn.disabled = true; connectBtn.textContent = "Connected";
    banner.hidden = true; setStatus();
    const dec = new TextDecoderStream();
    S.closed = port.readable.pipeTo(dec.writable).catch(() => {});
    S.reader = dec.readable.getReader();
    let buf = "";
    try {
      for (;;) {
        const { value, done } = await S.reader.read();
        if (done) break;
        buf += value;
        let i;
        while ((i = buf.indexOf("\n")) >= 0) { const l = buf.slice(0, i).trim(); buf = buf.slice(i + 1); if (l) onLine(l); }
        if (buf.length > 4096) buf = "";
      }
    } catch { /* unplugged */ }
    await disconnect();
  }

  async function disconnect() {
    const p = S.port; if (!p) return;
    S.port = null; upload();
    try { await S.reader.cancel(); } catch { /* already closed */ }
    try { await S.closed; await p.close(); } catch { /* already closed */ }
    connectBtn.disabled = !S.hasSerial; connectBtn.textContent = "Connect device";
  }

  const upload = () => {
    if (S.noSave || S.mode === "replay" || !S.session || S.uploaded >= S.readings.length) return;
    const rows = S.readings.slice(S.uploaded, S.uploaded + 2000).map(({ _t, ...r }) => r), upto = S.uploaded + rows.length;
    ctx.api.post("/api/energy/session", { session: S.session, readings: rows }, { quiet: true })
      .then(() => { S.uploaded = Math.max(S.uploaded, upto); S.saveErr = ""; })
      .catch((err) => { const why = refused(err); if (final(err)) S.noSave ||= why; else S.saveErr = why; })
      .finally(setStatus);
  };

  // ----- offline + replay -----
  const reset = () => {
    S.readings = []; S.uploaded = 0; S.saveErr = "";
    if (S.noSave !== NOT_OPERATOR) S.noSave = "";  // a new session gets one try (session_full is per session)
    for (const s of [sSolar, sBatt, sLoad, sHarv, sUsed, sUp, sShift]) s.update(NONE);
    shiftNote.textContent = ""; drawLive(); setStatus();
  };

  const showOffline = async () => {
    S.mode = "offline"; setStatus();
    banner.hidden = false;
    banner.replaceChildren(h("b", { text: "Device offline" }), h("span", { text: " · no serial line for 5 s." }));
    try {
      const s = await ctx.api.get("/api/energy/session", { signal: ctx.signal, quiet: true });
      if (S.mode !== "offline") return;
      if (!s.available || !s.readings.length) { banner.append(h("span", { class: "fine", text: " No recorded session to replay yet." })); return; }
      banner.append(h("button", { class: "btn", type: "button", text: `Replay recorded session (${new Date(s.recorded_at).toLocaleString()}, ${s.readings.length} readings)`,
        onclick: () => replay(s) }));
    } catch { /* nothing to offer */ }
  };

  function replay(s) {
    clearTimeout(S.replayTimer); reset();
    S.mode = "replay"; S.recorded = s.recorded_at; banner.hidden = false;
    banner.replaceChildren(h("b", { text: `Recorded ${new Date(s.recorded_at).toLocaleString()}` }), h("span", { text: ` · replaying ${s.file} at ${REPLAY_SPEED}× · not live` }));
    const rows = s.readings.filter(isReading);
    let i = 0;
    const step = () => {
      if (ctx.signal.aborted || S.mode !== "replay" || i >= rows.length) { if (i >= rows.length) banner.append(h("span", { class: "fine", text: " · replay finished" })); return; }
      onReading({ ...rows[i] }, true);
      const gap = i + 1 < rows.length ? Math.min(5000, Math.max(0, rows[i + 1].ts - rows[i].ts)) : 0;
      i++; S.replayTimer = setTimeout(step, gap / REPLAY_SPEED);
    };
    step();
  }

  // ----- timers + scene -----
  const startedAt = Date.now();
  const tick = setInterval(() => {
    const last = S.lastLineAt || startedAt;
    if ((S.mode === "live" || S.mode === "idle") && Date.now() - last > OFFLINE_MS) showOffline();
  }, 1000);
  const upTimer = setInterval(upload, UPLOAD_MS);
  const fcTimer = setInterval(loadForecast, 10 * 60 * 1000);
  const onResize = () => { drawLive(); drawForecast(); };
  addEventListener("resize", onResize);
  ctx.signal.addEventListener("abort", () => {
    clearInterval(tick); clearInterval(upTimer); clearInterval(fcTimer); clearTimeout(S.replayTimer); removeEventListener("resize", onResize); disconnect();
  }, { once: true });

  setStatus(); drawLive(); drawForecast(); fcText();
  await loadForecast();
  const th = (S.fc && S.fc.assumptions && S.fc.assumptions.firmware_thresholds_v) || null;  // null: battery drawn neutral
  mountScene(ctx, "energy", { available: true }, ({ THREE, world, group }) => (S.layer = buildEnergy({ THREE, world, group }, { labelsEl, stageEl, thresholds: th }))).catch(() => {});
}
