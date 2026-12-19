"use strict";

const SVG = "http://www.w3.org/2000/svg";
const REFRESH_MS = 60000;
const API = String(window.BLUECONNECT_API_BASE || "").replace(/\/+$/, "");
const auth = window.blueconnectAuth;

// decimals: how a value is shown everywhere (tile, chart label, tooltip, table).
const METRICS = {
  ph: { label: "pH", unit: "", decimals: 1, minSpan: 0.4 },
  orp_mv: { label: "ORP", unit: "mV", decimals: 0, minSpan: 100 },
  temperature_c: { label: "Water temperature", series: "Water", unit: "\u00b0C", decimals: 0, minSpan: 4 },
  battery_percent: { label: "Sensor battery", unit: "%", decimals: 0, domain: [0, 100], step: 25 },
};
const AIR = { series: "Outside air", unit: "\u00b0C", decimals: 0 };

const ICONS = {
  good: "M8 1.5a6.5 6.5 0 1 0 0 13 6.5 6.5 0 0 0 0-13Zm3.1 4.9-3.7 4.2a.75.75 0 0 1-1.1 0L4.9 9.1a.75.75 0 1 1 1.1-1l.85.9 3.15-3.6a.75.75 0 1 1 1.1 1Z",
  warning: "M8.9 2.1a1.05 1.05 0 0 0-1.8 0L1.4 12a1.05 1.05 0 0 0 .9 1.6h11.4a1.05 1.05 0 0 0 .9-1.6L8.9 2.1ZM8 5.6c.4 0 .75.35.75.75v2.9a.75.75 0 0 1-1.5 0v-2.9c0-.4.35-.75.75-.75Zm0 6.6a.9.9 0 1 1 0-1.8.9.9 0 0 1 0 1.8Z",
  high: "M8 1.5a6.5 6.5 0 1 0 0 13 6.5 6.5 0 0 0 0-13Zm3 6.4a.75.75 0 0 1-1.05 0L8.75 6.7v4.05a.75.75 0 0 1-1.5 0V6.7L6.05 7.9A.75.75 0 0 1 5 6.85l2.47-2.47a.75.75 0 0 1 1.06 0L11 6.85a.75.75 0 0 1 0 1.05Z",
  low: "M8 1.5a6.5 6.5 0 1 0 0 13 6.5 6.5 0 0 0 0-13Zm3 7.65L8.53 11.62a.75.75 0 0 1-1.06 0L5 9.15A.75.75 0 0 1 6.05 8.1l1.2 1.2V5.25a.75.75 0 0 1 1.5 0V9.3l1.2-1.2A.75.75 0 0 1 11 9.15Z",
};

const state = {
  hours: Number(localStorage.getItem("blueconnect.hours")) || 6,
  summary: null,
  readings: [],
  weather: [],          // outside air temperature, [{t, v}], oldest first
  weatherLocation: null,
};

const $ = (selector, root = document) => root.querySelector(selector);

function svg(name, attrs = {}, text) {
  const node = document.createElementNS(SVG, name);
  for (const [key, value] of Object.entries(attrs)) node.setAttribute(key, value);
  if (text !== undefined) node.textContent = text;
  return node;
}

function el(name, className, text) {
  const node = document.createElement(name);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function icon(kind, tone) {
  const node = svg("svg", { viewBox: "0 0 16 16", class: "icon " + tone, "aria-hidden": "true" });
  node.append(svg("path", { d: ICONS[kind], fill: "currentColor" }));
  return node;
}

function setStatus(node, kind, tone, text) {
  node.replaceChildren();
  if (!text) return;
  node.append(icon(kind, tone), document.createTextNode(text));
}

const fmt = (value, decimals) => (value == null ? "--" : Number(value).toFixed(decimals));
const withUnit = (value, spec) => fmt(value, spec.decimals) + (spec.unit ? " " + spec.unit : "");
const trim = (value) => String(Number(value));

const timeOnly = new Intl.DateTimeFormat([], { hour: "2-digit", minute: "2-digit", hourCycle: "h23" });
const dayOnly = new Intl.DateTimeFormat([], { day: "numeric", month: "short" });
const tableTime = new Intl.DateTimeFormat([], {
  day: "numeric", month: "short", hour: "2-digit", minute: "2-digit", hourCycle: "h23",
});
const fullTime = new Intl.DateTimeFormat([], {
  weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit", hourCycle: "h23",
});

function ago(minutes) {
  if (minutes < 1.5) return "just now";
  if (minutes < 90) return Math.round(minutes) + " min ago";
  const hours = minutes / 60;
  if (hours < 36) return (Math.round(hours * 10) / 10) + " h ago";
  return Math.round(hours / 24) + " days ago";
}

// A value is judged as it is displayed: 7.84 shows as 7.8, so it is inside a band that ends at 7.8.
function bandState(value, band, decimals) {
  if (!band || value == null) return null;
  const shown = Number(Number(value).toFixed(decimals));
  return shown < band.min ? "low" : shown > band.max ? "high" : "ok";
}

// Outside air temperature at a moment, interpolated between the hourly values.
function airAt(t) {
  const points = state.weather;
  if (!points.length) return null;
  const near = 45 * 60e3;
  const next = points.findIndex((p) => p.t >= t);
  if (next === -1) { const last = points[points.length - 1]; return t - last.t <= near ? last.v : null; }
  if (next === 0) return points[0].t - t <= near ? points[0].v : null;
  const a = points[next - 1], b = points[next];
  if (b.t - a.t > 2.5 * 3600e3) return null;
  return a.v + ((b.v - a.v) * (t - a.t)) / (b.t - a.t);
}

/* ---------- tiles and header ---------- */

function showNotice(text) {
  const notice = $("#notice");
  notice.replaceChildren();
  notice.hidden = !text;
  if (text) notice.append(icon("warning", "warning"), document.createTextNode(text));
}

function renderSummary() {
  const s = state.summary;
  const latest = s.latest;
  $("#pool-name").textContent = s.pool_name;
  document.title = s.pool_name;
  showNotice(null);
  document.querySelectorAll(".tile-action").forEach((button) => { button.hidden = !s.dosing; });
  // The button stands out when its dose is what the water needs: acid for a high pH, chlorine for a low ORP.
  $("#tile-ph .tile-action").classList.toggle("urgent", Boolean(latest) && s.status.ph === "high");
  $("#tile-orp_mv .tile-action").classList.toggle("urgent", Boolean(latest) && s.status.orp_mv === "low");
  renderDose();

  if (!latest) {
    $("#updated").textContent = "No readings yet";
    setStatus($("#overall"), "warning", "warning", "Waiting for the first reading");
    return;
  }

  const measured = new Date(latest.measured_at);
  $("#updated").textContent = "Last reading " + ago(s.age_minutes) + ", " + fullTime.format(measured);

  const problems = [];
  for (const key of ["ph", "orp_mv"]) {
    const spec = METRICS[key];
    const band = s.bands[key];
    const tile = $("#tile-" + key);
    $(".num", tile).textContent = fmt(latest[key], spec.decimals);
    const st = s.status[key];
    if (st === "ok") setStatus($(".tile-status", tile), "good", "good", "In range");
    else {
      setStatus($(".tile-status", tile), st, "critical", st === "high" ? "Too high" : "Too low");
      problems.push(spec.label + " " + st);
    }
    $(".tile-note", tile).textContent = "Healthy " + trim(band.min) + " to " + trim(band.max);
  }

  $(".num", $("#tile-temperature_c")).textContent = fmt(latest.temperature_c, METRICS.temperature_c.decimals);
  const air = airAt(measured.getTime());
  $(".tile-note", $("#tile-temperature_c")).textContent = air == null ? "" : "Outside air " + withUnit(air, AIR);

  const battery = $("#tile-battery");
  $(".num", battery).textContent = latest.battery_percent == null ? "--" : latest.battery_percent;
  if (s.status.battery === "low") setStatus($(".tile-status", battery), "warning", "warning", "Low");
  else if (s.status.battery === "ok") setStatus($(".tile-status", battery), "good", "good", "OK");
  else setStatus($(".tile-status", battery));

  const overall = $("#overall");
  if (s.stale) setStatus(overall, "warning", "warning", "No recent reading");
  else if (problems.length) setStatus(overall, "warning", "critical", problems.join(", "));
  else setStatus(overall, "good", "good", "All in range");

  if (latest.simulated) showNotice("Simulated data. These readings do not come from a real sensor.");
  else if (s.stale) {
    showNotice("No reading since " + fullTime.format(measured) +
      ". The poller may be offline, or the sensor out of Bluetooth range.");
  }

  const device = s.devices.find((d) => d.device_id === s.device_id);
  const footer = ["Sensor " + s.device_id + (device ? ", " + device.readings + " readings stored" : "")];
  if (state.weather.length) footer.push("Outside air temperature from Open-Meteo.com");
  $("#footer").replaceChildren(...footer.map((line) => el("div", "", line)));
}

/* ---------- dosage guides ---------- */

let doseShown = null;  // "acid" or "chlorine" while the sheet is open
const wholeNumber = new Intl.NumberFormat([], { maximumFractionDigits: 0 });
const amount = (ml) => (ml < 1000 ? ml + " ml" : trim((ml / 1000).toFixed(2)) + " L");

function facts(rows) {
  const list = el("dl", "facts");
  for (const [name, value] of rows) {
    const row = el("div");
    row.append(el("dt", "", name), el("dd", "", value));
    list.append(row);
  }
  return list;
}

function flag(text) {
  const line = el("p", "dose-flag");
  line.append(icon("warning", "warning"), document.createTextNode(text));
  return line;
}

function acidGuide(s) {
  const acid = s.dosing.acid;
  const parts = [];
  if (acid.ml == null) {
    parts.push(el("p", "dose-amount", "No reading yet"));
  } else if (acid.ml > 0) {
    parts.push(
      el("p", "dose-amount", "Add about " + amount(acid.ml)),
      el("p", "dose-what", "of hydrochloric acid, to bring pH " + fmt(acid.from_ph, 1) + " down to " + fmt(acid.target_ph, 1) + "."));
  } else {
    parts.push(
      el("p", "dose-amount", "No acid needed"),
      el("p", "dose-what", "pH is " + fmt(acid.from_ph, 1) + ". The target is " + fmt(acid.target_ph, 1) + "."));
  }
  if (s.stale && acid.ml) parts.push(flag("This reading is " + ago(s.age_minutes).replace(" ago", "") + " old. The pH may have moved since."));
  const rows = [
    ["Pool", wholeNumber.format(s.dosing.pool_litres) + " L"],
    ["Rule of thumb", acid.ml_per_tenth_ph + " ml lowers pH by about 0.1"],
  ];
  if (s.latest) rows.push(["Reading", fullTime.format(new Date(s.latest.measured_at))]);
  parts.push(
    facts(rows),
    el("p", "dose-note", "This is a rule of thumb. How far acid moves the pH depends on the water's total alkalinity, " +
      "which the sensor does not measure, and the estimate runs high when the pH is well above the target."),
    el("p", "dose-note", "For a large dose, add half with the pump running and let the next readings show the effect " +
      "before adding the rest. Follow the safety directions on the acid's label."));
  return parts;
}

function chlorineGuide(s) {
  const chlorine = s.dosing.chlorine;
  const parts = [el("p", "dose-what", trim(chlorine.percent) + "% liquid chlorine to add to " +
    wholeNumber.format(s.dosing.pool_litres) + " L of water.")];
  const table = el("table", "dose-table");
  const head = el("tr");
  for (const title of ["To raise free chlorine by", "Add"]) {
    const cell = el("th", "", title);
    cell.scope = "col";
    head.append(cell);
  }
  const body = el("tbody");
  for (const step of chlorine.steps) {
    const row = el("tr");
    row.append(el("td", "", step.ppm + " ppm"), el("td", "", amount(step.ml)));
    body.append(row);
  }
  const thead = el("thead");
  thead.append(head);
  table.append(thead, body);
  parts.push(table);
  if (s.latest) {
    const st = s.status.orp_mv;
    parts.push(el("p", "dose-note", "ORP is " + withUnit(s.latest.orp_mv, METRICS.orp_mv) +
      (st === "ok" ? ", in range" : st === "low" ? ", too low" : ", too high") +
      ". ORP is not a chlorine level: it also moves with pH, stabiliser and temperature. " +
      "Measure free chlorine with a test kit to choose a row."));
  }
  parts.push(el("p", "dose-note", trim(chlorine.percent) + "% means " + trim((chlorine.percent * 10).toFixed(1)) +
    " g of available chlorine per litre, as the label gives it. Liquid chlorine weakens with age, so an old drum needs more."));
  return parts;
}

function renderDose() {
  const s = state.summary;
  if (!doseShown || !s || !s.dosing) return;
  $("#dose-title").textContent = doseShown === "acid" ? "Acid dose" : "Chlorine guide";
  $("#dose-body").replaceChildren(...(doseShown === "acid" ? acidGuide(s) : chlorineGuide(s)));
}

function openDose(kind) {
  doseShown = kind;
  renderDose();
  $("#dose").showModal();
}

/* ---------- charts ---------- */

// wholeNumbers: skip 2.5-style steps, so a chart of whole degrees is not ticked at 27.5.
function niceStep(span, target, wholeNumbers) {
  const raw = span / target;
  const magnitude = Math.pow(10, Math.floor(Math.log10(raw)));
  const fraction = raw / magnitude;
  const half = wholeNumbers && magnitude <= 1 ? 5 : 2.5;
  const nice = fraction <= 1 ? 1 : fraction <= 2 ? 2 : fraction <= half ? half : fraction <= 5 ? 5 : 10;
  return Math.max(nice * magnitude, wholeNumbers ? 1 : 0);
}

function stepDecimals(step) {
  for (let d = 0; d < 4; d++) if (Math.abs(step * Math.pow(10, d) - Math.round(step * Math.pow(10, d))) < 1e-9) return d;
  return 4;
}

function timeTicks(t0, t1, maxLabels) {
  const hour = 3600e3;
  const spanHours = (t1 - t0) / hour;
  const build = (stepHours) => {
    const ticks = [];
    const cursor = new Date(t0);
    cursor.setMinutes(0, 0, 0);
    if (stepHours >= 24) cursor.setHours(0);
    let index = 0;
    while (cursor.getTime() <= t1 && ticks.length < 400) {
      const t = cursor.getTime();
      const aligned = stepHours >= 24 ? index % (stepHours / 24) === 0 : cursor.getHours() % stepHours === 0;
      if (t >= t0 && aligned) ticks.push(t);
      if (stepHours >= 24) { cursor.setDate(cursor.getDate() + 1); index += 1; } else cursor.setHours(cursor.getHours() + 1);
    }
    return ticks;
  };
  const candidates = spanHours <= 48 ? [1, 2, 3, 4, 6, 8, 12, 24] : [24, 48, 168, 336];
  for (const step of candidates) {
    const ticks = build(step);
    if (ticks.length <= maxLabels) return { ticks, daily: step >= 24 };
  }
  return { ticks: [], daily: true };
}

function tickLabel(t, daily) {
  const date = new Date(t);
  if (daily || (date.getHours() === 0 && date.getMinutes() === 0)) return dayOnly.format(date);
  return timeOnly.format(date);
}

// Split a series where values are missing, so a line is never drawn across a gap.
function segments(points, maxGap) {
  const out = [];
  let current = [];
  points.forEach((p, i) => {
    if (i && p.t - points[i - 1].t > maxGap) { out.push(current); current = []; }
    current.push(p);
  });
  if (current.length) out.push(current);
  return out;
}

function renderLegend(card, entries) {
  const legend = $("[data-role=legend]", card);
  if (!legend) return;
  legend.hidden = entries.length < 2;
  legend.replaceChildren(...entries.map(([cls, name]) => {
    const item = el("span", "legend-item");
    item.append(el("span", "swatch " + cls), document.createTextNode(name));
    return item;
  }));
}

function drawChart(card) {
  const key = card.dataset.metric;
  const spec = METRICS[key];
  const host = $(".plot", card);
  const band = state.summary.bands[key] || null;
  const t1 = Date.parse(state.summary.server_time);
  const t0 = t1 - state.hours * 3600e3;
  const points = state.readings
    .filter((r) => r[key] != null)
    .map((r) => ({ t: Date.parse(r.measured_at), v: r[key] }));
  const air = key === "temperature_c" ? state.weather.filter((p) => p.t >= t0 && p.t <= t1) : [];

  $("[data-role=subtitle]", card).textContent = band
    ? "Healthy " + trim(band.min) + " to " + trim(band.max) + (spec.unit ? " " + spec.unit : "")
    : spec.unit;
  renderLegend(card, air.length
    ? [["s1", spec.series], ["s2", AIR.series + (state.weatherLocation ? ", " + state.weatherLocation : "")]]
    : []);

  const width = Math.max(260, host.clientWidth);
  const height = 196;
  const m = { l: 40, r: 56, t: 16, b: 26 };
  const plotW = width - m.l - m.r;
  const plotH = height - m.t - m.b;

  let y0, y1, step;
  if (spec.domain) {
    [y0, y1] = spec.domain;
    step = spec.step;
  } else {
    const values = points.map((p) => p.v).concat(air.map((p) => p.v));
    let lo = Math.min(...values, band ? band.min : Infinity);
    let hi = Math.max(...values, band ? band.max : -Infinity);
    if (!isFinite(lo) || !isFinite(hi)) { lo = 0; hi = spec.minSpan; }
    if (hi - lo < spec.minSpan) { const mid = (hi + lo) / 2; lo = mid - spec.minSpan / 2; hi = mid + spec.minSpan / 2; }
    const pad = (hi - lo) * 0.12;
    step = niceStep(hi - lo + 2 * pad, 4, spec.decimals === 0);
    y0 = Math.floor((lo - pad) / step + 1e-9) * step;
    y1 = Math.ceil((hi + pad) / step - 1e-9) * step;
  }
  const decimals = stepDecimals(step);

  const x = (t) => m.l + ((t - t0) / (t1 - t0)) * plotW;
  const y = (v) => m.t + (1 - (v - y0) / (y1 - y0)) * plotH;
  const path = (run) => run.map((p, i) => (i ? "L" : "M") + x(p.t).toFixed(1) + " " + y(p.v).toFixed(1)).join("");

  const latest = points.length ? points[points.length - 1] : null;
  const latestAir = air.length ? air[air.length - 1] : null;
  const root = svg("svg", { viewBox: "0 0 " + width + " " + height, height, role: "img" });
  root.setAttribute("aria-label", spec.label + " over the last " + rangeLabel() +
    (latest ? ". Latest " + withUnit(latest.v, spec) : ". No readings") +
    (latestAir ? ". Outside air " + withUnit(latestAir.v, AIR) : ""));

  for (let v = y0; v <= y1 + step / 2; v += step) {
    root.append(svg("line", { class: "grid", x1: m.l, x2: m.l + plotW, y1: y(v), y2: y(v) }));
    root.append(svg("text", { class: "tick-y", x: m.l - 8, y: y(v), dy: "0.32em", "text-anchor": "end" }, v.toFixed(decimals)));
  }
  root.append(svg("line", { class: "axis", x1: m.l, x2: m.l + plotW, y1: m.t + plotH, y2: m.t + plotH }));

  const { ticks, daily } = timeTicks(t0, t1, Math.max(2, Math.floor(plotW / 52)));
  for (const t of ticks) {
    root.append(svg("line", { class: "axis", x1: x(t), x2: x(t), y1: m.t + plotH, y2: m.t + plotH + 4 }));
    root.append(svg("text", { x: x(t), y: m.t + plotH + 17, "text-anchor": "middle" }, tickLabel(t, daily)));
  }

  if (band) {
    root.append(svg("rect", { class: "band", x: m.l, width: plotW, y: y(band.max), height: y(band.min) - y(band.max) }));
    for (const [name, value] of [["Max", band.max], ["Min", band.min]]) {
      root.append(svg("line", { class: "limit", x1: m.l, x2: m.l + plotW, y1: y(value), y2: y(value) }));
      root.append(svg("text", { x: m.l + plotW + 6, y: y(value), dy: "0.32em" }, name + " " + trim(value)));
    }
  }

  if (!points.length && !air.length) {
    root.append(svg("text", { class: "empty", x: m.l + plotW / 2, y: m.t + plotH / 2, "text-anchor": "middle" },
      "No readings in the last " + rangeLabel()));
    host.replaceChildren(root);
    host.onkeydown = null;
    return;
  }

  // Outside air first, so the water line sits on top of it.
  for (const run of segments(air, 2.5 * 3600e3)) {
    if (run.length > 1) root.append(svg("path", { class: "line s2", d: path(run) }));
  }

  const gaps = points.slice(1).map((p, i) => p.t - points[i].t).sort((a, b) => a - b);
  const typical = gaps.length ? gaps[Math.floor(gaps.length / 2)] : 1800e3;
  for (const run of segments(points, Math.max(typical * 2.6, 20 * 60e3))) {
    if (run.length > 1) root.append(svg("path", { class: "line", d: path(run) }));
    else if (run[0] !== latest) root.append(svg("circle", { class: "dot", cx: x(run[0].t), cy: y(run[0].v), r: 4 }));
  }

  // End dots and value labels. With two lines, the higher one is labelled above and the lower one below.
  const endLabel = (point, text, above, cls) => {
    root.append(svg("circle", { class: "dot" + cls, cx: x(point.t), cy: y(point.v), r: 4.5 }));
    const wanted = y(point.v) + (above ? -10 : 20);
    root.append(svg("text", {
      class: "end-label", "text-anchor": "end",
      x: Math.min(x(point.t) + 4, m.l + plotW),
      y: Math.max(m.t + 10, Math.min(m.t + plotH - 5, wanted)),
    }, text));
  };
  if (latest && latestAir) {
    const waterOnTop = latest.v >= latestAir.v;
    endLabel(latestAir, fmt(latestAir.v, AIR.decimals), !waterOnTop, " s2");
    endLabel(latest, fmt(latest.v, spec.decimals), waterOnTop, "");
  } else if (latest) {
    endLabel(latest, fmt(latest.v, spec.decimals), y(latest.v) - m.t > 22, "");
  } else {
    endLabel(latestAir, fmt(latestAir.v, AIR.decimals), y(latestAir.v) - m.t > 22, " s2");
  }

  // Hover and keyboard: snap to the pool readings, or to the hourly air values when there are none.
  const stops = points.length ? points : air;
  const crosshair = svg("line", { class: "crosshair focus", y1: m.t, y2: m.t + plotH, visibility: "hidden" });
  const focus = svg("circle", { class: "dot focus" + (points.length ? "" : " s2"), r: 5.5, visibility: "hidden" });
  const focusAir = svg("circle", { class: "dot s2 focus", r: 5, visibility: "hidden" });
  const hit = svg("rect", { class: "hit", x: m.l, y: 0, width: plotW + 12, height, fill: "transparent" });
  root.append(crosshair, focusAir, focus, hit);
  host.replaceChildren(root);

  let selected = -1;
  const rowsFor = (p) => {
    if (!points.length) return [{ cls: "s2", text: withUnit(p.v, AIR), name: AIR.series }];
    const rows = [{ cls: "", text: withUnit(p.v, spec), name: air.length ? spec.series : spec.label }];
    const airValue = air.length ? airAt(p.t) : null;
    if (airValue != null) rows.push({ cls: "s2", text: withUnit(airValue, AIR), name: AIR.series, value: airValue });
    return rows;
  };
  const show = (index) => {
    selected = Math.max(0, Math.min(stops.length - 1, index));
    const p = stops[selected];
    const rows = rowsFor(p);
    const box = root.getBoundingClientRect();
    const scale = box.width / width;
    crosshair.setAttribute("x1", x(p.t)); crosshair.setAttribute("x2", x(p.t));
    focus.setAttribute("cx", x(p.t)); focus.setAttribute("cy", y(p.v));
    crosshair.setAttribute("visibility", "visible"); focus.setAttribute("visibility", "visible");
    const second = rows.find((row) => row.value != null);
    focusAir.setAttribute("visibility", second ? "visible" : "hidden");
    if (second) { focusAir.setAttribute("cx", x(p.t)); focusAir.setAttribute("cy", y(second.value)); }
    const note = points.length ? bandState(p.v, band, spec.decimals) : null;
    showTooltip(box.left + x(p.t) * scale, box.top + y(p.v) * scale, rows, p.t, note);
    return rows;
  };
  const hide = () => {
    selected = -1;
    for (const node of [crosshair, focus, focusAir]) node.setAttribute("visibility", "hidden");
    $("#tooltip").hidden = true;
  };
  const nearest = (event) => {
    const box = root.getBoundingClientRect();
    const px = ((event.clientX - box.left) / box.width) * width;
    let best = 0;
    stops.forEach((p, i) => { if (Math.abs(x(p.t) - px) < Math.abs(x(stops[best].t) - px)) best = i; });
    return best;
  };
  hit.addEventListener("pointermove", (event) => show(nearest(event)));
  hit.addEventListener("pointerdown", (event) => show(nearest(event)));
  hit.addEventListener("pointerleave", (event) => { if (event.pointerType === "mouse") hide(); });
  host.onblur = hide;
  host.onkeydown = (event) => {
    const moves = { ArrowLeft: -1, ArrowRight: 1 };
    let rows;
    if (event.key in moves) rows = show(selected < 0 ? stops.length - 1 : selected + moves[event.key]);
    else if (event.key === "Home") rows = show(0);
    else if (event.key === "End") rows = show(stops.length - 1);
    else if (event.key === "Escape") { hide(); return; }
    else return;
    event.preventDefault();
    $("#live").textContent = fullTime.format(new Date(stops[selected].t)) + ", " +
      rows.map((row) => row.name + " " + row.text).join(", ");
  };
}

function showTooltip(px, py, rows, time, bandNote) {
  const tip = $("#tooltip");
  tip.replaceChildren(...rows.map((row, index) => {
    const line = el("div", "value" + (index ? " second" : ""));
    line.append(el("span", "key " + row.cls), document.createTextNode(row.text), el("span", "name", row.name));
    return line;
  }));
  tip.append(el("div", "", fullTime.format(new Date(time))));
  if (bandNote) {
    tip.append(el("div", "", bandNote === "ok" ? "In range"
      : bandNote === "high" ? "Above the healthy range" : "Below the healthy range"));
  }
  tip.hidden = false;
  const box = tip.getBoundingClientRect();
  let left = px + 12;
  if (left + box.width > window.innerWidth - 8) left = px - box.width - 12;
  let top = py - box.height - 12;
  if (top < 8) top = py + 14;
  tip.style.left = Math.max(8, left) + "px";
  tip.style.top = top + "px";
}

function rangeLabel() {
  return state.hours < 48 ? state.hours + " hours" : Math.round(state.hours / 24) + " days";
}

/* ---------- table ---------- */

function renderTable() {
  const body = $("#table-body");
  const bands = state.summary.bands;
  const showAir = state.weather.length > 0;
  document.querySelectorAll("th.air-col").forEach((cell) => { cell.hidden = !showAir; });
  const rows = [];
  for (const r of [...state.readings].reverse()) {
    const row = document.createElement("tr");
    const cells = [
      [tableTime.format(new Date(r.measured_at)), null],
      [fmt(r.ph, METRICS.ph.decimals), bandState(r.ph, bands.ph, METRICS.ph.decimals)],
      [fmt(r.orp_mv, METRICS.orp_mv.decimals), bandState(r.orp_mv, bands.orp_mv, METRICS.orp_mv.decimals)],
      [fmt(r.temperature_c, METRICS.temperature_c.decimals), null],
    ];
    if (showAir) cells.push([fmt(airAt(Date.parse(r.measured_at)), AIR.decimals), null]);
    cells.push([r.battery_percent == null ? "--" : String(r.battery_percent), null]);
    for (const [text, st] of cells) {
      const cell = el("td", "", text);
      if (st && st !== "ok") cell.append(el("span", "flag", st));
      row.append(cell);
    }
    rows.push(row);
  }
  if (!rows.length) {
    const row = document.createElement("tr");
    const cell = el("td", "", "No readings in the last " + rangeLabel());
    cell.colSpan = showAir ? 6 : 5;
    row.append(cell);
    rows.push(row);
  }
  body.replaceChildren(...rows);
}

/* ---------- loading ---------- */

function httpError(status) {
  const error = new Error("HTTP " + status);
  error.status = status;
  return error;
}

// With sign-in on, every request carries the access token. If the API refuses it, the token is
// renewed once and the request repeated; a second refusal means the person must sign in again.
async function getJson(path, renewed) {
  const headers = {};
  if (auth.enabled) {
    const token = await auth.token(renewed);
    if (!token) throw httpError(401);
    headers.Authorization = "Bearer " + token;
  }
  const response = await fetch(API + path, { cache: "no-store", headers });
  if (response.status === 401 && auth.enabled && !renewed) return getJson(path, true);
  if (!response.ok) throw httpError(response.status);
  return response.json();
}

function renderCharts() {
  $("#tooltip").hidden = true;  // its chart is about to be redrawn
  document.querySelectorAll("#charts .card").forEach(drawChart);
}

async function load(showLoading) {
  const charts = $("#charts");
  if (showLoading) charts.classList.add("loading");
  try {
    const [summary, history, weather] = await Promise.all([
      getJson("/api/summary"),
      getJson("/api/readings?hours=" + state.hours),
      getJson("/api/weather?hours=" + state.hours).catch(() => null),  // the overlay is optional
    ]);
    state.summary = summary;
    state.readings = history.readings;
    state.weather = ((weather && weather.points) || []).map((p) => ({ t: Date.parse(p.t), v: p.temperature_c }));
    state.weatherLocation = (weather && weather.location) || null;
    renderSummary();
    renderCharts();
    renderTable();
  } catch (error) {
    if (error.status === 401) {
      showSignedOut();
    } else {
      $("#updated").textContent = "Could not reach the server. Retrying.";
    }
  } finally {
    charts.classList.remove("loading");
  }
}

function selectRange(hours) {
  state.hours = hours;
  localStorage.setItem("blueconnect.hours", String(hours));
  document.querySelectorAll(".segmented button").forEach((button) => {
    button.setAttribute("aria-pressed", String(Number(button.dataset.hours) === hours));
  });
}

document.querySelectorAll(".segmented button").forEach((button) => {
  button.addEventListener("click", () => { selectRange(Number(button.dataset.hours)); load(true); });
});

$("#table-toggle").addEventListener("click", (event) => {
  const view = $("#table-view");
  view.hidden = !view.hidden;
  event.currentTarget.setAttribute("aria-expanded", String(!view.hidden));
  event.currentTarget.textContent = view.hidden ? "Show table" : "Hide table";
});

document.addEventListener("pointerdown", (event) => {
  if (!event.target.closest(".plot")) {
    $("#tooltip").hidden = true;
    document.querySelectorAll(".plot .focus").forEach((node) => node.setAttribute("visibility", "hidden"));
  }
});

let resizeTimer = null;
window.addEventListener("resize", () => {
  clearTimeout(resizeTimer);
  resizeTimer = setTimeout(() => { if (state.summary) renderCharts(); }, 120);
});

/* ---------- sign-in ---------- */

let signedIn = false;

function showSignedOut(problem) {
  signedIn = false;
  if ($("#dose").open) $("#dose").close();
  document.body.classList.add("signed-out");
  $("#signin").hidden = false;
  $("#signout").hidden = true;
  $("#updated").textContent = "Signed out";
  setStatus($("#overall"));
  showNotice(problem || null);
}

function showSignedIn() {
  signedIn = true;
  document.body.classList.remove("signed-out");
  $("#signin").hidden = true;
  $("#signout").hidden = !auth.enabled;
}

document.querySelectorAll(".tile-action").forEach((button) => {
  button.addEventListener("click", () => openDose(button.dataset.dose));
});
$("#dose-close").addEventListener("click", () => $("#dose").close());
$("#dose").addEventListener("close", () => { doseShown = null; });
// A click on the dimmed page around the sheet lands on the dialog itself, not on anything in it.
$("#dose").addEventListener("click", (event) => { if (event.target === event.currentTarget) event.currentTarget.close(); });

$("#signin-button").addEventListener("click", (event) => {
  event.currentTarget.disabled = true;
  auth.signIn();
});
$("#signout").addEventListener("click", (event) => {
  event.currentTarget.disabled = true;
  auth.signOut();
});

document.addEventListener("visibilitychange", () => { if (!document.hidden && signedIn) load(false); });
// A page restored from the back/forward cache keeps its old state; bring the buttons back to life.
window.addEventListener("pageshow", (event) => {
  if (!event.persisted) return;
  $("#signin-button").disabled = false;
  $("#signout").disabled = false;
});

selectRange([6, 24, 168, 720].includes(state.hours) ? state.hours : 6);
auth.start().then((result) => {
  if (!result.signedIn) return showSignedOut(result.problem);
  showSignedIn();
  load(true);
});
setInterval(() => { if (signedIn) load(false); }, REFRESH_MS);
