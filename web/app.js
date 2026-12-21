// Smart elevator GUI (design 5.8, 7.3, D13). Plain JavaScript, no library, no network access
// other than the local Python server that served this page (D27).
//
// How it works:
//  - every 200 ms the page asks GET /api/state for a snapshot of the simulation (D13: 5 per second);
//  - the panels (decision, sensors, metrics, log) are refreshed from each snapshot;
//  - the cars are redrawn at every animation frame, interpolating between the last two snapshots,
//    so they glide smoothly instead of jumping 5 times per second.
"use strict";

const POLL_MS = 200;
const CAR_COLORS = ["#38bdf8", "#f472b6", "#a3e635", "#fbbf24", "#c084fc", "#2dd4bf", "#fb923c", "#f87171"];
const METHOD_COLORS = { cost: "#38bdf8", round_robin: "#fbbf24", nearest: "#f472b6" };
const METHOD_NOTES = {
  cost: "Cost = total time the new passenger adds for everybody in that car (waiting + riding), in seconds. Lowest cost wins.",
  round_robin: "Round robin: the next allowed car after the last one used, whatever its cost (costs shown for comparison).",
  nearest: "Nearest: the car whose next reachable floor is closest to the caller (distance in floors). Costs shown for comparison.",
};
const DOOR_OPENING = { closed: 0, opening: 0.5, open: 1, closing: 0.5 };
const GEOMETRY = { top: 26, labelW: 40, waitW: 270, shaftW: 84, gap: 14, bottom: 8 };
// The SVG namespace is read from the <svg> element of the page, so no URL is written in this file.
const SVG_NS = document.getElementById("building-svg").namespaceURI;

// Everything the page remembers between two polls.
const ui = {
  previous: null, // snapshot before the last one (interpolation start)
  current: null, // last snapshot received
  currentAt: 0, // performance.now() when `current` arrived
  layoutKey: "", // building + cars the drawing was built for
  drawing: null, // SVG elements updated at each frame
  doorShown: {}, // door opening fraction currently drawn, per car (eased toward the target)
  lastDecisionId: null,
  lastLogKey: "",
  seenMethod: null,
  seenScenario: null,
};

// ---------- small helpers ----------

const $ = (id) => document.getElementById(id);

function esc(value) {
  // Request IDs come from files: never insert them in HTML without escaping.
  return String(value).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
}

function fmt(value, digits = 1) {
  return value === null || value === undefined ? "-" : Number(value).toFixed(digits);
}

function carColor(index) {
  return CAR_COLORS[index % CAR_COLORS.length];
}

function svg(tag, attrs, parent) {
  const el = document.createElementNS(SVG_NS, tag);
  for (const [key, value] of Object.entries(attrs)) el.setAttribute(key, value);
  if (parent) parent.appendChild(el);
  return el;
}

async function getJson(path) {
  const response = await fetch(path, { cache: "no-store" });
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
  return data;
}

async function postJson(path, body) {
  const response = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
  return data;
}

// ---------- polling ----------

async function poll() {
  try {
    const state = await getJson("/api/state");
    // A restart sends the clock back to 0: do not interpolate across it.
    const restarted = ui.current && state.time_s < ui.current.time_s;
    ui.previous = restarted ? state : ui.current || state;
    ui.current = state;
    ui.currentAt = performance.now();
    renderPanels(state);
  } catch (error) {
    showBanner("bad", `Lost contact with the simulator (${error.message}). Is "python -m elevator serve" still running?`);
  } finally {
    setTimeout(poll, POLL_MS);
  }
}

function renderPanels(state) {
  ensureLayout(state);
  renderHeader(state);
  renderControls(state);
  renderStopsAndWaiting(state);
  renderDecision(state);
  renderSensors(state);
  renderMetrics(state);
  renderLog(state);
}

// ---------- header and banner ----------

function renderHeader(state) {
  $("building-name").textContent = state.building.name;
  $("clock").textContent = `${fmt(state.time_s, 1)} s${state.playing ? "" : " (paused)"}`;
  $("method-label").textContent = state.method;
  $("scenario-label").textContent = state.scenario ? `requests: ${state.scenario}` : "";

  const labels = { pc: "PC (local)", esp: "ESP32", pc_fallback: "PC fallback" };
  const mode = $("mode");
  mode.textContent = labels[state.mode] || state.mode;
  mode.className = `mode mode-${state.mode}`;
  const esp = state.esp;
  const waiting = state.waiting_for_esp ? "waiting for the ESP... " : "";
  $("esp-stats").textContent = esp
    ? `${waiting}${esp.answers} answers, ${esp.mismatches} mismatches, RTT ${fmt(esp.rtt_ms_mean, 0)} ms (max ${fmt(esp.rtt_ms_max, 0)})`
    : waiting;

  if (state.error) {
    showBanner("bad", state.error);
  } else if (state.mode === "pc_fallback") {
    showBanner("warn", `PC fallback: the ESP stopped answering (${state.fallback_reason || "no reason given"}). The PC copy of the algorithm continues the run.`);
  } else {
    showBanner(null, "");
  }
}

function showBanner(kind, text) {
  const banner = $("banner");
  banner.textContent = text;
  banner.className = kind ? `banner ${kind}` : "banner hidden";
}

// ---------- building drawing ----------

// y coordinate (top of the row) of a floor number, possibly fractional (moving car).
function floorY(floor, building, rowH) {
  const maxFloor = building.floors[building.floors.length - 1];
  return GEOMETRY.top + (maxFloor - floor) * rowH;
}

function shaftX(index) {
  return GEOMETRY.labelW + GEOMETRY.waitW + index * (GEOMETRY.shaftW + GEOMETRY.gap);
}

function rowHeight(building) {
  const span = building.floors[building.floors.length - 1] - building.floors[0] + 1;
  return Math.max(18, Math.min(30, 600 / span));
}

// Build the static part of the drawing (floors, shafts) once per building; keep the moving parts.
function ensureLayout(state) {
  const key = JSON.stringify([state.building, state.cars.map((c) => [c.id, c.floors])]);
  if (key === ui.layoutKey) return;
  ui.layoutKey = key;
  ui.doorShown = {};

  const { building, cars } = state;
  const rowH = rowHeight(building);
  const minFloor = building.floors[0];
  const maxFloor = building.floors[building.floors.length - 1];
  const width = shaftX(cars.length) + 4;
  const height = floorY(minFloor - 1, building, rowH) + GEOMETRY.bottom;
  const root = $("building-svg");
  root.replaceChildren();
  root.setAttribute("width", width);
  root.setAttribute("height", height);
  root.setAttribute("viewBox", `0 0 ${width} ${height}`);

  for (let floor = maxFloor; floor >= minFloor; floor--) {
    const y = floorY(floor, building, rowH);
    if (floor === building.lobby) {
      svg("rect", { x: GEOMETRY.labelW, y, width: GEOMETRY.waitW - 6, height: rowH, class: "lobby-band" }, root);
    }
    svg("line", { x1: 0, x2: width, y1: y + rowH, y2: y + rowH, class: "floor-line" }, root);
    const label = svg("text", { x: GEOMETRY.labelW - 8, y: y + rowH / 2 + 4, "text-anchor": "end", class: "floor-label" }, root);
    label.textContent = floor === building.lobby ? `L ${floor}` : floor;
  }
  const waitTitle = svg("text", { x: GEOMETRY.labelW + 2, y: 16, class: "floor-label" }, root);
  waitTitle.textContent = "Waiting passengers";

  const drawing = { rowH, cars: [], stops: null, chips: null };
  cars.forEach((car, index) => {
    const x = shaftX(index);
    const served = new Set(car.floors);
    for (let floor = maxFloor; floor >= minFloor; floor--) {
      const cls = served.has(floor) ? "cell-served" : "cell-unserved";
      svg("rect", { x, y: floorY(floor, building, rowH) + 1, width: GEOMETRY.shaftW, height: rowH - 1, class: cls }, root);
    }
    const title = svg("text", { x: x + GEOMETRY.shaftW / 2, y: 16, "text-anchor": "middle", class: "shaft-title" }, root);
    title.textContent = car.id;
    title.style.fill = carColor(index); // inline style: beats the generic text colour of style.css
  });
  drawing.stops = svg("g", {}, root);
  drawing.chips = svg("g", {}, root);
  cars.forEach((car, index) => drawing.cars.push(buildCar(root, index, rowH)));
  ui.drawing = drawing;
}

// One car: an interior (dark), two door panels, and the persons / capacity text.
function buildCar(root, index, rowH) {
  const width = GEOMETRY.shaftW - 14;
  const height = rowH - 4;
  const group = svg("g", {}, root);
  svg("rect", { x: 0, y: 0, width, height, rx: 3, fill: "#0b1222", stroke: carColor(index), "stroke-width": 2 }, group);
  const left = svg("rect", { x: 0, y: 0, width: width / 2, height, fill: carColor(index) }, group);
  const right = svg("rect", { x: width / 2, y: 0, width: width / 2, height, fill: carColor(index) }, group);
  const text = svg("text", { x: width / 2, y: height / 2 + 4, "text-anchor": "middle", class: "car-text" }, group);
  return { group, left, right, text, width, height };
}

// Called at every animation frame: positions and doors only.
function animate(now) {
  const { current, previous, drawing } = ui;
  if (current && drawing) {
    const t = Math.min(1, (now - ui.currentAt) / POLL_MS);
    current.cars.forEach((car, index) => {
      const shape = drawing.cars[index];
      if (!shape) return;
      const before = previous && previous.cars[index] ? previous.cars[index].position : car.position;
      const position = before + (car.position - before) * t;
      const x = shaftX(index) + 7;
      const y = floorY(position, current.building, drawing.rowH) + 2;
      shape.group.setAttribute("transform", `translate(${x.toFixed(1)}, ${y.toFixed(1)})`);

      // Doors ease toward their target opening so opening/closing is visible as a movement.
      const target = DOOR_OPENING[car.doors] ?? 0;
      const shown = ui.doorShown[car.id] ?? target;
      const opening = shown + (target - shown) * 0.15;
      ui.doorShown[car.id] = opening;
      const panel = (shape.width / 2) * (1 - 0.85 * opening);
      shape.left.setAttribute("width", panel.toFixed(1));
      shape.right.setAttribute("x", (shape.width - panel).toFixed(1));
      shape.right.setAttribute("width", panel.toFixed(1));
      shape.text.textContent = `${car.persons}/${car.capacity}`;
    });
  }
  requestAnimationFrame(animate);
}

// Planned stops (dots in the shafts) and waiting passengers (chips on their floor), once per poll.
function renderStopsAndWaiting(state) {
  const { drawing } = ui;
  const { building } = state;
  const rowH = drawing.rowH;
  drawing.stops.replaceChildren();
  state.cars.forEach((car, index) => {
    for (const floor of new Set(car.queue)) {
      const cy = floorY(floor, building, rowH) + rowH / 2;
      svg("circle", { cx: shaftX(index) + 4, cy, r: 3.5, class: "stop-dot", fill: carColor(index) }, drawing.stops);
    }
  });

  drawing.chips.replaceChildren();
  const carIndex = Object.fromEntries(state.cars.map((car, index) => [car.id, index]));
  const byFloor = new Map();
  for (const passenger of state.waiting) {
    if (!byFloor.has(passenger.src)) byFloor.set(passenger.src, []);
    byFloor.get(passenger.src).push(passenger);
  }
  const chipW = 50;
  const perRow = Math.floor((GEOMETRY.waitW - 8) / (chipW + 3));
  for (const [floor, passengers] of byFloor) {
    const y = floorY(floor, building, rowH) + 2;
    passengers.slice(0, perRow).forEach((passenger, i) => {
      const extra = passengers.length > perRow && i === perRow - 1;
      const x = GEOMETRY.labelW + 2 + i * (chipW + 3);
      const index = carIndex[passenger.elevator_id];
      const fill = index === undefined ? "#94a3b8" : carColor(index);
      const rect = svg("rect", { x, y, width: chipW, height: rowH - 4, rx: 6, fill }, drawing.chips);
      if (passenger.refused) rect.setAttribute("class", "chip-refused");
      const text = svg("text", { x: x + chipW / 2, y: y + (rowH - 4) / 2 + 3.5, "text-anchor": "middle", class: "chip-text" }, drawing.chips);
      text.textContent = extra ? `+${passengers.length - perRow + 1}` : `${passenger.id}→${passenger.dst}`;
      const tip = svg("title", {}, rect);
      tip.textContent = `${passenger.id}: ${passenger.src} → ${passenger.dst}, car ${passenger.elevator_id || "-"}, waiting since ${fmt(passenger.since_s, 1)} s`;
    });
  }
}

// ---------- decision panel ----------

function renderDecision(state) {
  const decision = state.last_decision;
  const key = decision ? `${decision.request_id}|${state.method}` : null;
  if (key === ui.lastDecisionId) return;
  ui.lastDecisionId = key;
  if (!decision) {
    $("decision-title").textContent = "No request yet.";
    $("decision-table").innerHTML = "";
    $("decision-note").textContent = METHOD_NOTES[state.method] || "";
    return;
  }
  const overflow = decision.overflow ? " (every car full: least bad car taken, the passenger may retry)" : "";
  $("decision-title").innerHTML =
    `Request <b>${esc(decision.request_id)}</b> assigned to <b>${esc(decision.elevator_id)}</b>${esc(overflow)}`;
  const costs = decision.cars.filter((c) => c.cost_s !== null).map((c) => c.cost_s);
  const maxCost = Math.max(1, ...costs);
  const rows = decision.cars.map((car) => {
    const chosen = car.elevator_id === decision.elevator_id;
    const status = !car.eligible ? "does not serve both floors" : !car.capacity_ok ? "would be over capacity" : "ok";
    const bar = car.cost_s === null ? "" : `<div class="cost-bar" style="width:${(100 * car.cost_s) / maxCost}%"></div>`;
    return `<tr class="${chosen ? "chosen" : ""}">
      <td>${chosen ? "✔ " : ""}${esc(car.elevator_id)}</td><td>${esc(status)}</td>
      <td class="num">${car.cost_s === null ? "-" : fmt(car.cost_s, 3)}</td>
      <td class="num">${car.distance === null || car.distance === undefined ? "-" : car.distance}</td>
      <td style="width:30%">${bar}</td></tr>`;
  });
  $("decision-table").innerHTML =
    `<tr><th>Car</th><th>Check</th><th class="num">Cost (s)</th><th class="num">Distance</th><th></th></tr>${rows.join("")}`;
  $("decision-note").textContent = METHOD_NOTES[state.method] || "";
}

// ---------- sensor panel (D9) ----------

function buildSensorCards(state) {
  const container = $("sensor-cards");
  container.replaceChildren();
  state.cars.forEach((car, index) => {
    const card = document.createElement("div");
    card.className = "card";
    card.style.borderLeftColor = carColor(index);
    card.innerHTML = `
      <h3><span>${esc(car.id)}</span><span class="door-badge" data-field="doors"></span></h3>
      <dl>
        <dt>Position</dt><dd data-field="position"></dd>
        <dt>Speed</dt><dd data-field="speed"></dd>
        <dt>Load</dt><dd><span data-field="load"></span><div class="load-bar"><div data-field="loadbar"></div></div></dd>
        <dt>Phase</dt><dd data-field="phase"></dd>
        <dt>Next stops</dt><dd data-field="queue"></dd>
        <dt>Riders to</dt><dd data-field="riders"></dd>
      </dl>
      <button type="button" class="btn-hold">Door blocked (+5 s)</button>`;
    card.querySelector(".btn-hold").addEventListener("click", () => holdDoor(car.id));
    container.appendChild(card);
  });
  container.dataset.layout = ui.layoutKey;
}

function renderSensors(state) {
  const container = $("sensor-cards");
  if (container.dataset.layout !== ui.layoutKey) buildSensorCards(state);
  state.cars.forEach((car, index) => {
    const card = container.children[index];
    const set = (field, text) => { card.querySelector(`[data-field="${field}"]`).textContent = text; };
    const arrow = car.direction > 0 ? "▲" : car.direction < 0 ? "▼" : "■";
    set("position", `floor ${fmt(car.position, 2)} ${arrow}`);
    set("speed", `${fmt(car.speed, 2)} floors/s`);
    set("load", `${fmt(car.load_kg, 0)} kg, ${car.persons} / ${car.capacity} persons`);
    set("phase", car.phase);
    set("queue", car.queue.length ? car.queue.join(" → ") : "none");
    set("riders", car.riders.length ? car.riders.map((r) => `${r.id}→${r.dst}`).join(", ") : "nobody");
    const doors = card.querySelector('[data-field="doors"]');
    doors.textContent = `doors ${car.doors}`;
    doors.className = `door-badge door-${car.doors}`;
    card.querySelector('[data-field="loadbar"]').style.width = `${(100 * car.persons) / car.capacity}%`;
  });
}

async function holdDoor(elevatorId) {
  try {
    const answer = await postJson("/api/hold_door", { elevator_id: elevatorId });
    $("hold-result").textContent = answer.message;
  } catch (error) {
    $("hold-result").textContent = `Door blocked refused: ${error.message}`;
  }
}

// ---------- metrics and log ----------

function renderMetrics(state) {
  const m = state.metrics;
  const items = [
    ["Delivered", m.delivered, ""],
    ["Waiting now", state.waiting.length, ""],
    ["Mean total", fmt(m.mean_total_s, 1), "s"],
    ["Mean wait", fmt(m.mean_wait_s, 1), "s"],
    ["Retries", m.retries, ""],
    ["Queue mismatches", state.queue_mismatches, ""],
  ];
  $("metrics").innerHTML = items
    .map(([label, value, unit]) => `<div class="metric"><div class="label">${label}</div><div class="value">${esc(value)} <span class="small muted">${unit}</span></div></div>`)
    .join("");
}

function renderLog(state) {
  const last = state.log[state.log.length - 1];
  const key = last ? `${state.log.length}|${last.request_id}|${last.event}|${last.time_s}` : "";
  if (key === ui.lastLogKey) return;
  ui.lastLogKey = key;
  const rows = state.log.slice().reverse().map((r) =>
    `<tr><td class="num">${fmt(r.time_s, 3)}</td><td>${esc(r.request_id)}</td><td class="ev-${esc(r.event)}">${esc(r.event)}</td>
     <td>${esc(r.elevator_id)}</td><td class="num">${r.floor}</td><td class="num">${r.src} → ${r.dst}</td></tr>`);
  $("log").innerHTML = `<tr><th class="num">time_s</th><th>request</th><th>event</th><th>car</th><th class="num">floor</th><th class="num">trip</th></tr>${rows.join("")}`;
}

// ---------- controls ----------

function renderControls(state) {
  $("play-pause").textContent = state.playing ? "Pause" : "Play";
  for (const button of $("speed").querySelectorAll("button")) {
    button.classList.toggle("active", Number(button.dataset.speed) === state.speed);
  }
  // Follow the server's method/scenario only when they change, so a choice being made is not overwritten.
  if (state.method !== ui.seenMethod) { ui.seenMethod = state.method; $("reset-method").value = state.method; }
  if (state.scenario !== ui.seenScenario) { ui.seenScenario = state.scenario; $("reset-scenario").value = state.scenario; }
  fillKeypad(state);
}

// Destination keypad: one button per floor. Floors no car can serve from the chosen floor are
// dimmed but still clickable, so the server's validation message (D25) can be shown.
function fillKeypad(state) {
  const select = $("request-src");
  const floors = state.building.floors;
  if (select.dataset.layout !== ui.layoutKey) {
    select.innerHTML = floors.map((f) => `<option value="${f}">${f}${f === state.building.lobby ? " (lobby)" : ""}</option>`).join("");
    select.value = String(state.building.lobby);
    select.dataset.layout = ui.layoutKey;
    $("keypad").innerHTML = floors.slice().reverse().map((f) => `<button type="button" data-floor="${f}">${f}</button>`).join("");
  }
  const src = Number(select.value);
  for (const button of $("keypad").children) {
    const dst = Number(button.dataset.floor);
    const servable = state.cars.some((c) => c.floors.includes(src) && c.floors.includes(dst));
    button.classList.toggle("same", dst === src || !servable);
  }
}

async function sendRequest(dst) {
  const src = Number($("request-src").value);
  $("request-error").textContent = "";
  try {
    const answer = await postJson("/api/request", { src, dst });
    $("request-result").textContent = `${answer.request_id}: floor ${src} → ${dst} accepted (see the decision).`;
  } catch (error) {
    $("request-result").textContent = "";
    $("request-error").textContent = error.message;
  }
}

async function loadOptions() {
  const options = await getJson("/api/options");
  $("reset-method").innerHTML = options.methods.map((m) => `<option value="${esc(m)}">${esc(m)}</option>`).join("");
  $("reset-scenario").innerHTML = options.scenarios.map((s) => `<option value="${esc(s.name)}">${esc(s.label)}</option>`).join("");
  $("reset-form").classList.toggle("hidden", !options.can_reset);
  ui.seenMethod = null; // apply the server's current choice at the next poll
  ui.seenScenario = null;
}

function wireControls() {
  $("play-pause").addEventListener("click", () => {
    const playing = ui.current && ui.current.playing;
    postJson("/api/control", { action: playing ? "pause" : "play" }).catch((e) => showBanner("bad", e.message));
  });
  $("speed").addEventListener("click", (event) => {
    const speed = Number(event.target.dataset.speed);
    if (speed) postJson("/api/control", { action: "speed", speed }).catch((e) => showBanner("bad", e.message));
  });
  $("reset-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    $("reset-error").textContent = "";
    try {
      await postJson("/api/reset", { method: $("reset-method").value, scenario: $("reset-scenario").value });
      ui.lastDecisionId = null;
    } catch (error) {
      $("reset-error").textContent = error.message;
    }
  });
  $("keypad").addEventListener("click", (event) => {
    const floor = event.target.dataset.floor;
    if (floor !== undefined) sendRequest(Number(floor));
  });
  $("request-src").addEventListener("change", () => ui.current && fillKeypad(ui.current));
  $("request-form").addEventListener("submit", (event) => event.preventDefault());
}

// ---------- results chart (D12 experiments), plain SVG ----------

async function loadResults() {
  try {
    drawChart(await getJson("/api/results"));
  } catch (error) {
    $("chart").innerHTML = `<p class="muted">No results yet (${esc(error.message)}). Run <code>python -m elevator compare --config configs/example.config.json</code>, then reload the page.</p>`;
  }
}

function niceStep(maxValue) {
  const raw = maxValue / 5;
  const power = 10 ** Math.floor(Math.log10(raw));
  return [1, 2, 5, 10].map((m) => m * power).find((s) => s >= raw);
}

function drawChart(summary) {
  const methods = summary.methods;
  const cells = summary.cells;
  const metric = summary.main_metric || "mean_total_s";
  $("chart-subtitle").textContent =
    `(${metric} per method, mean over ${summary.seeds.length} seeds; building ${summary.building})`;
  const W = 960, H = 320, left = 50, right = 10, top = 30, bottom = 50;
  const values = cells.flatMap((c) => methods.map((m) => c.means[m][metric]));
  const step = niceStep(Math.max(...values));
  const yMax = Math.ceil(Math.max(...values) / step) * step;
  const y = (v) => top + (H - top - bottom) * (1 - v / yMax);
  const groupW = (W - left - right) / cells.length;
  const barW = (groupW * 0.75) / methods.length;
  const parts = [`<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="Mean total time per method">`];

  for (let v = 0; v <= yMax; v += step) {
    parts.push(`<line class="grid" x1="${left}" x2="${W - right}" y1="${y(v)}" y2="${y(v)}"/>`);
    parts.push(`<text x="${left - 6}" y="${y(v) + 4}" text-anchor="end">${v}</text>`);
  }
  parts.push(`<text x="12" y="${top - 12}">seconds</text>`);
  cells.forEach((cell, i) => {
    const x0 = left + i * groupW + groupW * 0.125;
    methods.forEach((method, j) => {
      const value = cell.means[method][metric];
      const x = x0 + j * barW;
      parts.push(`<rect x="${x}" y="${y(value)}" width="${barW - 2}" height="${y(0) - y(value)}" fill="${METHOD_COLORS[method] || "#94a3b8"}">` +
        `<title>${esc(method)}, ${esc(cell.profile)} ${esc(cell.load)}: ${fmt(value, 1)} s</title></rect>`);
      parts.push(`<text x="${x + (barW - 2) / 2}" y="${y(value) - 3}" text-anchor="middle" font-size="9">${fmt(value, 0)}</text>`);
    });
    const cx = left + (i + 0.5) * groupW;
    parts.push(`<text x="${cx}" y="${H - bottom + 16}" text-anchor="middle">${esc(cell.profile)}</text>`);
    parts.push(`<text x="${cx}" y="${H - bottom + 30}" text-anchor="middle" class="muted">${esc(cell.load)} (${cell.requests} req.)</text>`);
  });
  parts.push(`<line class="axis" x1="${left}" x2="${W - right}" y1="${y(0)}" y2="${y(0)}"/>`);
  methods.forEach((method, j) => {
    const x = left + 90 + j * 130; // right of the "seconds" axis title
    parts.push(`<rect x="${x}" y="6" width="12" height="12" fill="${METHOD_COLORS[method] || "#94a3b8"}"/><text x="${x + 18}" y="16">${esc(method)}</text>`);
  });
  parts.push("</svg>");
  $("chart").innerHTML = parts.join("");
  drawComparisonTable(summary);
}

// Paired differences (other method - main method) with their 95 % interval (design 2.14).
function drawComparisonTable(summary) {
  const main = summary.main_method;
  const others = summary.methods.filter((m) => m !== main);
  const header = `<tr><th>Profile</th><th>Load</th>${others.map((m) => `<th>${esc(m)} − ${esc(main)} (s), ${Math.round(100 * summary.confidence)} % CI</th>`).join("")}</tr>`;
  const rows = summary.cells.map((cell) => {
    const tds = others.map((m) => {
      const c = cell.comparisons && cell.comparisons[m];
      return c ? `<td>${c.mean_diff_s >= 0 ? "+" : ""}${fmt(c.mean_diff_s, 1)} [${fmt(c.ci_low_s, 1)}, ${fmt(c.ci_high_s, 1)}] <span class="muted">${esc(c.verdict || "")}</span></td>` : "<td>-</td>";
    });
    return `<tr><td>${esc(cell.profile)}</td><td>${esc(cell.load)}</td>${tds.join("")}</tr>`;
  });
  $("chart-ci").innerHTML = header + rows.join("");
}

// ---------- start ----------

wireControls();
loadOptions().catch((error) => { $("reset-error").textContent = error.message; });
loadResults();
poll();
requestAnimationFrame(animate);
