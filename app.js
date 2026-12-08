"use strict";

const byId = id => document.getElementById(id);
const ui = {
  status: byId("status"), dashboard: byId("dashboard"),
  filter: byId("filter"), rows: byId("processes"),
};
const format = new Intl.NumberFormat("pl-PL", { maximumFractionDigits: 1 });
const sortButtons = [...document.querySelectorAll("[data-sort]")];
const windowButtons = [...document.querySelectorAll("[data-window]")];
let chartWindowSeconds = 120;
const charts = {
  cpu: { color: "#c58eff", percentage: true, samples: [] },
  igpu: { color: "#70efd5", percentage: true, samples: [] },
  ram: { color: "#70c4ff", percentage: true, samples: [] },
  download: { color: "#6dcaff", percentage: false, samples: [] },
  upload: { color: "#ffcb82", percentage: false, samples: [] },
};
let gpus = [];
const gpuSelect = byId("gpu-select");
const coreGrid = byId("cpu-electrons");
const coreDetail = byId("cpu-core-detail");
const igpuName = byId("igpu-name") ?? document.querySelector("#apu-load .apu-load-label");
const igpuTemperature = byId("igpu-temperature");
let coreTiles = [];
let coreTopology = "";
let selectedCore = null;
let generation = 0;
let pollTimer;
let processes = [];
const processRows = new Map();
let processTableVisible = !("IntersectionObserver" in window);
const visibleCharts = new Map();
let lastSample = null;
let sort = "cpu";
let ascending = false;

function setText(element, value) {
  if (element.textContent !== value) element.textContent = value;
}

function write(id, value) {
  setText(byId(id), value);
}

function status(message, state) {
  ui.status.textContent = message;
  ui.status.dataset.state = state;
  hardware.pause(state !== "live" || document.documentElement.dataset.viewMode === "fleet");
}

function bytes(value) {
  if (value == null) return "—";
  const units = ["B", "KiB", "MiB", "GiB", "TiB"];
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit++;
  }
  return format.format(value) + " " + units[unit];
}

const percent = value => value == null ? "—" : format.format(value) + "%";
const speed = value => value == null ? "—" : bytes(value) + "/s";
const clockFreq = value => value == null ? null : (value >= 1000 ? format.format(value / 1000) + " GHz" : format.format(value) + " MHz");
const watts = value => value == null ? null : format.format(value) + " W";
const volts = value => value == null ? null : new Intl.NumberFormat("pl-PL", { maximumFractionDigits: 3 }).format(value) + " V";

function renderProcesses() {
  if (!processTableVisible || ui.dashboard.hidden) return;
  const filter = ui.filter.value.trim().toLocaleLowerCase("pl");
  const rows = filter ? processes.filter(item =>
    (item.name || "").toLocaleLowerCase("pl").includes(filter) || String(item.pid).includes(filter)
  ) : [...processes];
  rows.sort((a, b) => {
    const left = a[sort];
    const right = b[sort];
    if (left == null || right == null) return (left == null) - (right == null);
    const order = sort === "name" ? left.localeCompare(right, "pl") : left - right;
    return (ascending ? order : -order) || a.pid - b.pid;
  });
  const matching = new Set(rows.map(item => item.pid));
  if (!rows.length) matching.add(null);
  for (const [pid, { row }] of processRows) {
    if (matching.has(pid)) continue;
    row.remove();
    processRows.delete(pid);
  }
  rows.forEach((item, index) => {
    let entry = processRows.get(item.pid);
    if (!entry) {
      const row = document.createElement("tr");
      const cells = [
        row.insertCell(), row.insertCell(), row.insertCell(),
        row.insertCell(), row.insertCell(), row.insertCell(), row.insertCell(),
      ];
      cells[1].textContent = String(item.pid);
      entry = { row, cells, values: [] };
      processRows.set(item.pid, entry);
    }
    const [name, cpu, ram, writeRate, gpu, vram] = entry.values;
    if (entry.values.length === 0 || name !== item.name) setText(entry.cells[0], item.name || "—");
    if (entry.values.length === 0 || cpu !== item.cpu) setText(entry.cells[2], percent(item.cpu));
    if (entry.values.length === 0 || ram !== item.ram) setText(entry.cells[3], bytes(item.ram));
    if (entry.values.length === 0 || writeRate !== item.write) setText(entry.cells[4], item.write > 0 ? speed(item.write) : "—");
    if (entry.values.length === 0 || gpu !== item.gpu) setText(entry.cells[5], item.gpu != null ? percent(item.gpu) : "—");
    if (entry.values.length === 0 || vram !== item.vram) setText(entry.cells[6], item.vram > 0 ? bytes(item.vram) : "—");
    entry.values = [item.name, item.cpu, item.ram, item.write, item.gpu, item.vram];
    const current = ui.rows.children[index];
    if (current !== entry.row) ui.rows.insertBefore(entry.row, current ?? null);
  });
  if (!rows.length && !processRows.has(null)) {
    const row = document.createElement("tr");
    const cell = row.insertCell();
    cell.colSpan = 7;
    cell.textContent = "Brak pasujących procesów.";
    ui.rows.append(row);
    processRows.set(null, { row });
  }
  write("process-count", format.format(rows.length) + " z " + format.format(processes.length));
}

const listContents = new Map();

function renderLines(id, items, fallback) {
  const signature = JSON.stringify(items);
  if (listContents.get(id) === signature) return;
  listContents.set(id, signature);
  const fragment = document.createDocumentFragment();
  for (const [label, value] of items) {
    const row = document.createElement("div");
    row.className = "detail-line";
    const name = document.createElement("strong");
    name.textContent = label;
    const details = document.createElement("p");
    details.className = "muted";
    details.textContent = value;
    row.append(name, details);
    fragment.append(row);
  }
  if (!items.length) {
    const message = document.createElement("p");
    message.className = "muted";
    message.textContent = fallback;
    fragment.append(message);
  }
  byId(id).replaceChildren(fragment);
}

function networkSpeed(value) {
  return value == null ? "—" : format.format(value * 8 / 1000000) + " Mb/s";
}

function smartSummary(smart) {
  if (!smart) return "";
  const parts = [];
  if (smart.health) parts.push("SMART: " + smart.health);
  if (Number.isFinite(smart.temperature)) parts.push(format.format(smart.temperature) + " °C");
  if (Number.isFinite(smart.wear)) parts.push("zużycie " + smart.wear + "%");
  return parts.join(" · ");
}

function renderDrives(drives) {
  const fragment = document.createDocumentFragment();
  const ordered = [...drives].sort((a, b) => a.name.localeCompare(b.name, "pl", { numeric: true }))
    .map(drive => ({ ...drive, label: drive.name.replace(/^PhysicalDrive(\d+)$/i, "Dysk $1") }));
  for (const drive of ordered) {
    const row = document.createElement("tr");
    const cell = row.insertCell();
    const name = document.createElement("span");
    name.className = "disk-name";
    name.textContent = drive.label;
    cell.append(name);
    if (drive.model) {
      const model = document.createElement("span");
      model.className = "muted";
      model.textContent = drive.model;
      cell.append(model);
    }
    const smartLine = smartSummary(drive.smart);
    if (smartLine) {
      const badge = document.createElement("span");
      const unhealthy = drive.smart?.health && !["healthy", "ok"].includes(drive.smart.health.toLowerCase());
      badge.className = unhealthy ? "disk-smart-badge warn" : "disk-smart-badge";
      badge.textContent = smartLine;
      cell.append(badge);
    }
    row.insertCell().textContent = speed(drive.rates?.[0]);
    row.insertCell().textContent = speed(drive.rates?.[1]);
    row.insertCell().textContent = bytes(drive.totals?.[0]);
    row.insertCell().textContent = bytes(drive.totals?.[1]);
    row.insertCell().textContent = drive.hourly_write == null ? "—"
      : bytes(drive.hourly_write) + "/h" + (drive.hourly_partial ? "*" : "");
    fragment.append(row);
  }
  if (!drives.length) {
    const row = document.createElement("tr");
    const cell = row.insertCell();
    cell.colSpan = 6;
    cell.textContent = "Brak danych o dyskach.";
    fragment.append(row);
  }
  byId("drives").replaceChildren(fragment);
  byId("disk-hour-note").hidden = !ordered.some(drive => drive.hourly_partial);
  storage.render(ordered, speed);

  const smartLines = ordered.filter(drive => drive.smart).map(drive => {
    const s = drive.smart;
    const details = [
      s.health ? "Stan: " + s.health : null,
      s.media_type || s.bus_type ? [s.media_type, s.bus_type].filter(Boolean).join(" / ") : null,
      s.size_bytes ? "Pojemność: " + bytes(s.size_bytes) : null,
      Number.isFinite(s.temperature) ? "Temp.: " + format.format(s.temperature) + " °C" : null,
      Number.isFinite(s.wear) ? "Zużycie SSD: " + s.wear + "%" : null,
      Number.isFinite(s.power_on_hours) ? "Czas pracy: " + format.format(s.power_on_hours) + " h" : null,
      s.read_errors || s.write_errors ? `Błędy R/W: ${s.read_errors ?? 0} / ${s.write_errors ?? 0}` : null,
    ].filter(Boolean).join(" · ");
    return [drive.model ? `${drive.label} · ${drive.model}` : drive.label, details || "Brak szczegółowych liczników SMART."];
  });
  renderLines("disk-smart-list", smartLines, "Brak danych SMART (na Windowsie część liczników wymaga uprawnień administratora).");
}

const rankingContents = new WeakMap();

function renderRanking(target, entries, formatValue, field = "value", limit = 3, empty = "Brak aktywnych procesów.") {
  const list = typeof target === "string" ? byId(target) : target;
  const leaders = [];
  let available = entries != null && field !== "write";
  for (const item of entries ?? []) {
    const value = item[field];
    if (value == null) continue;
    available = true;
    if (value <= 0) continue;
    let place = 0;
    while (place < leaders.length && (leaders[place][field] > value
      || (leaders[place][field] === value && leaders[place].pid <= item.pid))) place++;
    if (place >= limit) continue;
    leaders.splice(place, 0, item);
    if (leaders.length > limit) leaders.pop();
  }
  const rows = leaders.map(item => [item.name || "PID " + item.pid, item.pid, formatValue(item[field])]);
  const signature = JSON.stringify([available, rows]);
  if (rankingContents.get(list) === signature) return;
  rankingContents.set(list, signature);
  const fragment = document.createDocumentFragment();
  for (const [label, pid, formatted] of rows) {
    const row = document.createElement("p");
    row.className = "pair";
    const name = document.createElement("span");
    name.textContent = label;
    name.title = label + " · PID " + pid;
    const value = document.createElement("strong");
    value.textContent = formatted;
    row.append(name, value);
    fragment.append(row);
  }
  if (!leaders.length) {
    const message = document.createElement("p");
    message.className = "muted";
    message.textContent = available ? empty : "Brak dostępnych pomiarów.";
    fragment.append(message);
  }
  list.replaceChildren(fragment);
}

const diskProcessDetails = byId("disk-process-details");
const overallDiskProcesses = byId("disk-process-overall");
const diskProcessCards = new Map();
let diskProcessRankings;

function renderDiskRankings(totals, getList) {
  for (const period of ["session", "hour"]) {
    for (const direction of ["read", "write"]) {
      renderRanking(getList(`${period}-${direction}`), totals?.[period]?.[direction],
                    bytes, "value", 5, "Brak zarejestrowanych danych.");
    }
  }
}

function renderDiskProcessRankings() {
  if (!diskProcessDetails.open || !diskProcessRankings) return;
  const { drives, physical, overall } = diskProcessRankings;
  const container = byId("disk-process-cards");
  let traceNote = "Brak aktywnego pomiaru dla poszczególnych dysków. Dostępny jest osobny ranking łączny.";
  if (physical?.active) {
    traceNote = "Operacje przypisane przez system do dysku. Buforowany zapis może pojawić się pod nazwą procesu systemowego.";
  } else if (physical?.reason === "needs_admin") {
    traceNote = "Pomiar dla poszczególnych dysków wymaga uprawnień administratora — uruchom raz Instaluj.cmd (rejestruje automatyczny start bez UAC) albo użyj Uruchom-Admin.cmd. Poniżej dostępny jest ranking łączny.";
  } else if (physical?.reason === "missing_bpftrace") {
    traceNote = "Pomiar dla poszczególnych dysków na Linuksie wymaga pakietu bpftrace i uruchomienia z sudo. Poniżej dostępny jest ranking łączny.";
  }
  write("disk-trace-note", traceNote);
  const current = new Set(drives.map(drive => drive.name));
  for (const [name, card] of diskProcessCards) {
    if (!current.has(name)) {
      card.remove();
      diskProcessCards.delete(name);
    }
  }
  for (const [index, drive] of drives.entries()) {
    let card = diskProcessCards.get(drive.name);
    if (!card) {
      card = byId("disk-process-template").content.firstElementChild.cloneNode(true);
      card.open = index === 0;
      card.addEventListener("toggle", renderDiskProcessRankings);
      diskProcessCards.set(drive.name, card);
      container.append(card);
    }
    const label = drive.name.replace(/^PhysicalDrive(\d+)$/i, "Dysk $1");
    setText(card.querySelector("summary"), drive.model ? `${label} · ${drive.model}` : label);
    if (card.open) renderDiskRankings(physical?.drives?.[drive.name], key => card.querySelector(`[data-ranking="${key}"]`));
  }
  if (overallDiskProcesses.open) renderDiskRankings(overall, key => `disk-${key}`);
}

diskProcessDetails.addEventListener("toggle", renderDiskProcessRankings);
overallDiskProcesses.addEventListener("toggle", renderDiskProcessRankings);

function renderGpu() {
  const gpu = gpus[Number(gpuSelect.value)];
  const usage = gpu?.usage;
  const used = gpu?.used;
  const total = gpu?.total;
  const ratio = used != null && total > 0 ? Math.min(100, 100 * used / total) : null;
  const name = gpu?.name || "GPU / VRAM";
  write("gpu-name", name);
  byId("gpu-name").title = name;
  write("gpu-activity", gpu ? "GPU " + percent(usage) : "Brak telemetrii z kart NVIDIA");
  write("vram", percent(ratio));
  const memory = ratio == null ? "VRAM —" : bytes(used * 1048576) + " / " + bytes(total * 1048576);
  write("vram-info", gpu ? memory : "");
  write("gpu-temp", temperature(gpu?.temperature));
  const gpuTelemetry = byId("gpu-telemetry");
  const gpuExtra = gpu ? [
    clockFreq(gpu.clock_mhz),
    watts(gpu.power_w),
    gpu.fan_percent != null ? "Wentylator " + gpu.fan_percent + "%" : (gpu.fan_rpm != null ? gpu.fan_rpm + " RPM" : null),
  ].filter(Boolean).join(" · ") : "";
  gpuTelemetry.hidden = !gpuExtra;
  setText(gpuTelemetry, gpuExtra);
  hardware.gpu(usage, ratio);
  const pcie = byId("pcie-info");
  pcie.hidden = !gpu;
  if (gpu) {
    pcie.textContent = gpu.pcie_rx == null && gpu.pcie_tx == null
      ? "PCIe · animacja wg aktywności GPU"
      : "PCIe · CPU → GPU " + speed(gpu.pcie_rx) + " · GPU → CPU " + speed(gpu.pcie_tx);
    if ((gpu.pcie_rx == null) !== (gpu.pcie_tx == null)) {
      pcie.textContent += " · brakujący kierunek animowany wg aktywności GPU";
    }
  }
  pcieLinks.update(gpu);
}

function temperature(value) {
  return Number.isFinite(value) ? format.format(value) + " °C" : "—";
}

function makeCoreTile(index, threadCount) {
  const tile = document.createElement("button");
  tile.type = "button";
  tile.className = "cpu-die-core";
  tile.setAttribute("aria-pressed", "false");
  const lanes = Array.from({ length: Math.max(1, threadCount) }, (_, laneIndex) => {
    const namespace = "http://www.w3.org/2000/svg";
    const lane = document.createElementNS(namespace, "svg");
    const pulse = document.createElementNS(namespace, "path");
    lane.setAttribute("class", "cpu-die-thread");
    lane.setAttribute("viewBox", "0 0 100 24");
    lane.setAttribute("preserveAspectRatio", "none");
    lane.setAttribute("aria-hidden", "true");
    pulse.setAttribute("pathLength", "100");
    pulse.setAttribute("d", laneIndex % 2
      ? "M98 17 H73 L62 7 H39 L29 17 H2"
      : "M2 7 H27 L40 17 H61 L72 7 H98");
    pulse.style.setProperty("--thread-phase", -(index * .29 + laneIndex * .37) + "s");
    lane.append(pulse);
    tile.append(lane);
    return lane;
  });
  tile.addEventListener("click", () => selectCore(index));
  tile.addEventListener("focus", () => selectCore(index));
  return { tile, lanes };
}

function selectCore(index) {
  selectedCore = index;
  coreTiles.forEach(({ tile }, i) => tile.setAttribute("aria-pressed", String(i === index)));
  coreDetail.textContent = coreTiles[index].tile.title;
}

function renderCores(physical, logical, threadGroups) {
  const loads = physical ?? logical;
  const groups = physical ? threadGroups ?? [] : [];
  const kind = physical ? "Rdzeń" : "Wątek";
  const topology = JSON.stringify([kind, loads.length, groups]);
  if (topology !== coreTopology) {
    coreTopology = topology;
    selectedCore = null;
    coreDetail.textContent = "Wybierz blok na matrycy, aby zobaczyć jego obciążenie.";
    coreGrid.setAttribute("aria-label", physical ? "Matryca rdzeni procesora" : "Matryca wątków logicznych procesora");
    const columns = loads.length <= 8 ? Math.min(loads.length, 2) : Math.ceil(Math.sqrt(loads.length));
    coreGrid.style.setProperty("--die-columns", Math.max(columns, 1));
    coreGrid.classList.toggle("dense", loads.length > 8);
    coreTiles = loads.map((_, index) => makeCoreTile(index, groups[index]?.length ?? 0));
    coreGrid.replaceChildren(...coreTiles.map(({ tile }) => tile));
  }
  coreTiles.forEach(({ tile, lanes }, index) => {
    const load = loads[index];
    const threads = groups[index] ?? [];
    const label = kind + " " + (index + 1) + " · " + percent(load);
    tile.title = [label, ...threads.map(thread => "Wątek " + (thread + 1) + " " + percent(logical[thread]))].join(" · ");
    tile.setAttribute("aria-label", tile.title);
    tile.style.setProperty("--core-glow", Math.sqrt(load / 100));
    lanes.forEach((lane, i) => {
      const threadLoad = logical[threads[i]] ?? load;
      lane.classList.toggle("active", threadLoad > 0);
      lane.classList.toggle("busy", threadLoad >= 65);
      if (threadLoad > 0) hardware.pulseTiming(lane, 2.8 - Math.sqrt(threadLoad / 100) * 2.15, 28);
    });
  });
  if (selectedCore !== null) coreDetail.textContent = coreTiles[selectedCore].tile.title;
}

function updateGpus(next) {
  const selected = gpuSelect.value;
  if (next.length !== gpus.length || next.some((gpu, index) => gpu.name !== gpus[index].name)) {
    const options = next.map((gpu, index) => new Option(gpu.name, String(index)));
    gpuSelect.replaceChildren(...options);
    if (selected !== "" && Number(selected) < next.length) gpuSelect.value = selected;
  }
  gpus = next;
  byId("gpu-select-label").hidden = gpus.length < 2;
  renderGpu();
}

function updateApu(igpu, ram, hasDedicatedGpu) {
  const combined = Boolean(igpu) && !hasDedicatedGpu;
  byId("metrics").classList.toggle("apu-layout", combined);
  byId("metrics").classList.toggle("dgpu-layout", hasDedicatedGpu);
  byId("cpu-card").classList.toggle("apu-mode", combined);
  byId("gpu-card").hidden = !hasDedicatedGpu;
  for (const id of ["apu-cpu-label", "apu-load", "igpu-electrons", "igpu-chart", "igpu-ranking"]) {
    byId(id).hidden = !combined;
  }
  write("cpu-heading", combined ? "CPU + iGPU" : "Procesor");
  if (igpuName) {
    const name = igpu?.name?.trim() || "iGPU";
    setText(igpuName, name);
    if (igpuName.title !== name) igpuName.title = name;
  }
  if (igpuTemperature) {
    igpuTemperature.hidden = !combined;
    write("igpu-temp", temperature(igpu?.temperature));
  }
  write("igpu-usage", percent(igpu?.usage));
  hardware.igpu(igpu?.usage);

  const memoryLabel = byId("igpu-ram-info");
  memoryLabel.hidden = !combined;
  if (combined) {
    const shared = igpu.gtt_bytes != null ? "Pamięć GTT iGPU: " + bytes(igpu.gtt_bytes)
      : "RAM współdzielony z iGPU: " + bytes(igpu.shared_bytes);
    const reserved = igpu.dedicated_bytes == null ? "" : " · obszar zarezerwowany w użyciu: " + bytes(igpu.dedicated_bytes);
    memoryLabel.textContent = shared + reserved;
  }
  hardware.ram(ram.percent, combined && ram.total > 0 ? 100 * (igpu.shared_bytes ?? 0) / ram.total : 0);
  return combined;
}

function drawChart(metric, { samples, percentage, color }) {
  const canvas = byId(metric + "-chart");
  if (document.hidden || visibleCharts.get(canvas) === false) return;
  const { width, height } = canvas.getBoundingClientRect();
  if (!width || !height) return;
  const scale = window.devicePixelRatio || 1;
  const pixelWidth = Math.round(width * scale);
  const pixelHeight = Math.round(height * scale);
  if (canvas.width !== pixelWidth) canvas.width = pixelWidth;
  if (canvas.height !== pixelHeight) canvas.height = pixelHeight;
  const ctx = canvas.getContext("2d");
  if (!ctx) return;
  ctx.setTransform(scale, 0, 0, scale, 0, 0);
  ctx.clearRect(0, 0, width, height);
  ctx.strokeStyle = "#293647";
  ctx.lineWidth = 1;
  ctx.beginPath();
  for (const y of [2, height / 2, height - 2]) {
    ctx.moveTo(0, y);
    ctx.lineTo(width, y);
  }
  ctx.stroke();
  if (!samples.length) return;
  const end = samples.at(-1)[0];
  const spanMs = chartWindowSeconds * 1000;
  const maxGap = Math.max(5000, spanMs / 40);
  const max = percentage ? 100 : Math.max(1, ...samples.map(([, value]) => value ?? 0));
  const yFor = value => height - 2 - (height - 4) * value / max;
  ctx.beginPath();
  samples.forEach(([time, value], index) => {
    if (value == null) return;
    const x = width - 2 - (width - 4) * (end - time) / spanMs;
    const previous = samples[index - 1];
    if (previous?.[1] != null && time - previous[0] <= maxGap) ctx.lineTo(x, yFor(value));
    else ctx.moveTo(x, yFor(value));
  });
  ctx.strokeStyle = color;
  ctx.lineWidth = 2;
  ctx.stroke();
  const last = samples.at(-1)[1];
  if (last == null) return;
  ctx.fillStyle = color;
  ctx.beginPath();
  ctx.arc(width - 2, yFor(last), 2, 0, 2 * Math.PI);
  ctx.fill();
}

function drawCharts() {
  for (const [metric, settings] of Object.entries(charts)) drawChart(metric, settings);
}

if ("IntersectionObserver" in window) {
  const processCard = byId("process-card");
  const chartElements = new Map(Object.keys(charts).map(metric => [byId(metric + "-chart"), metric]));
  const hardwareElements = [...document.querySelectorAll(".hardware")];
  const visibleHardware = new Set();
  const overlays = [
    [byId("apu-links"), ["apu-hardware", "gpu-hardware", "ram-hardware", "storage-hardware"]],
    [byId("pcie-links"), ["apu-hardware", "gpu-hardware"]],
  ];
  const observer = new IntersectionObserver(entries => {
    for (const { target, isIntersecting } of entries) {
      if (target === processCard) {
        processTableVisible = isIntersecting;
        if (isIntersecting) renderProcesses();
      } else if (chartElements.has(target)) {
        visibleCharts.set(target, isIntersecting);
        const metric = chartElements.get(target);
        if (isIntersecting) drawChart(metric, charts[metric]);
      } else {
        target.classList.toggle("offscreen", !isIntersecting);
        if (isIntersecting) visibleHardware.add(target);
        else visibleHardware.delete(target);
      }
    }
    for (const [overlay, sources] of overlays) {
      overlay.classList.toggle("offscreen", !sources.some(id => visibleHardware.has(byId(id))));
    }
  });
  observer.observe(processCard);
  for (const canvas of chartElements.keys()) {
    visibleCharts.set(canvas, false);
    observer.observe(canvas);
  }
  for (const element of hardwareElements) observer.observe(element);
}

function clearCharts() {
  for (const chart of Object.values(charts)) chart.samples.length = 0;
}

let alertsSignature = "";
let alertConfigLoaded = false;

function renderSensors(sensors) {
  const cpuExtra = [
    clockFreq(sensors?.cpu?.clock_mhz),
    watts(sensors?.cpu?.power_w),
    volts(sensors?.cpu?.voltage_v),
  ].filter(Boolean).join(" · ");
  const cpuTelemetry = byId("cpu-telemetry");
  cpuTelemetry.hidden = !cpuExtra;
  setText(cpuTelemetry, cpuExtra);

  write("sensors-source", sensors?.source ? "Źródło: " + sensors.source : "Brak aktywnego źródła sensorów");
  renderLines("sensor-fans", (sensors?.fans ?? []).map(f => [f.name, format.format(f.rpm) + " RPM"]), "Brak odczytów wentylatorów.");
  renderLines("sensor-power", (sensors?.power ?? []).map(p => [p.name, format.format(p.value) + " W"]), "Brak odczytów poboru mocy.");
  renderLines("sensor-voltages", (sensors?.voltages ?? []).map(v => [v.name, volts(v.value)]), "Brak odczytów napięć.");
  renderLines("sensor-temps", (sensors?.temperatures ?? []).map(t => [t.name, temperature(t.value)]), "Brak dodatkowych temperatur.");
}

function populateAlertForm(config) {
  if (!config || alertConfigLoaded) return;
  alertConfigLoaded = true;
  byId("alert-cpu-warn").value = String(config.cpu_temp_warn ?? 85);
  byId("alert-cpu-crit").value = String(config.cpu_temp_crit ?? 95);
  byId("alert-gpu-warn").value = String(config.gpu_temp_warn ?? 85);
  byId("alert-gpu-crit").value = String(config.gpu_temp_crit ?? 95);
  byId("alert-ram-warn").value = String(config.ram_percent_warn ?? 90);
  byId("alert-vol-warn").value = String(config.volume_percent_warn ?? 90);
  byId("alert-disk-warn").value = String(config.disk_temp_warn ?? 60);
  byId("alert-disk-health").checked = config.disk_health !== false;
}

function renderAlerts(alerts, config, history) {
  populateAlertForm(config);
  const active = alerts ?? [];
  const banner = byId("alerts-banner");
  banner.hidden = active.length === 0;
  const sig = JSON.stringify(active.map(a => [a.id, a.level, a.title, a.detail]));
  if (sig !== alertsSignature) {
    alertsSignature = sig;
    write("alerts-count", active.length ? String(active.length) : "");
    const fragment = document.createDocumentFragment();
    for (const item of active) {
      const pill = document.createElement("div");
      pill.className = "alert-item " + (item.level === "critical" ? "critical" : "warning");
      const title = document.createElement("strong");
      title.textContent = item.title;
      const detail = document.createElement("span");
      detail.textContent = item.detail;
      pill.append(title, detail);
      fragment.append(pill);
    }
    byId("alerts-list").replaceChildren(fragment);
  }
  const histLines = (history ?? []).slice(0, 15).map(item => [
    item.title + " (" + (item.level === "critical" ? "krytyczny" : "ostrzeżenie") + ")",
    item.detail + (item.time ? " · " + new Date(item.time).toLocaleTimeString("pl-PL") : ""),
  ]);
  renderLines("alerts-history", histLines, "Brak zarejestrowanych alertów w tej sesji.");
}

async function loadHistory(windowSec) {
  chartWindowSeconds = windowSec;
  for (const btn of windowButtons) {
    const active = Number(btn.dataset.window) === windowSec;
    btn.classList.toggle("active", active);
    btn.setAttribute("aria-pressed", String(active));
  }
  try {
    const response = await fetch("/api/history?window=" + windowSec, {
      cache: "no-store",
      signal: AbortSignal.timeout(6000),
    });
    if (!response.ok) return;
    const payload = await response.json();
    if (chartWindowSeconds !== windowSec) return;
    clearCharts();
    for (const point of payload.samples ?? []) {
      charts.cpu.samples.push([point.t, point.cpu]);
      charts.igpu.samples.push([point.t, point.igpu]);
      charts.ram.samples.push([point.t, point.ram]);
      charts.download.samples.push([point.t, point.download]);
      charts.upload.samples.push([point.t, point.upload]);
    }
    if (payload.samples?.length) lastSample = payload.samples.at(-1).t;
    drawCharts();
  } catch {
    // Keep live samples if history fetch fails transiently.
  }
}

function render(data) {
  if (document.documentElement.dataset.viewMode !== "fleet") {
    ui.dashboard.hidden = false;
  }
  byId("subtitle").hidden = false;
  write("host", data.host);
  const hours = Math.floor(data.uptime / 3600);
  const minutes = Math.floor(data.uptime % 3600 / 60);
  write("subtitle", "Czas pracy: " + hours + " godz. " + minutes + " min");
  write("cpu", percent(data.cpu));
  write("cpu-model", data.cpu_model || "");
  byId("cpu-model").title = data.cpu_model || "";
  const physical = data.physical_cores;
  write("cpu-info", physical ? physical.length + " rdzeni / " + data.cores.length + " wątków"
    : data.cores.length + " wątków logicznych");
  write("cpu-temp", temperature(data.cpu_temperature));
  renderCores(physical, data.cores, data.core_threads);
  hardware.cpu(data.cpu);
  write("ram", percent(data.ram.percent));
  write("ram-info", bytes(data.ram.used) + " / " + bytes(data.ram.total));
  const combined = updateApu(data.igpu, data.ram, data.gpus.length > 0);
  if (data.gpus.length && data.cpu_model) {
    write("cpu-heading", data.cpu_model.replace(/^AMD\s+/i, "").replace(/\s+\d+-Core Processor$/i, ""));
    byId("cpu-heading").title = data.cpu_model;
    write("cpu-model", "Procesor");
  } else {
    byId("cpu-heading").title = "";
  }
  updateGpus(data.gpus);
  renderSensors(data.sensors);
  renderAlerts(data.alerts, data.alert_config, data.alert_history);

  const download = data.network?.[0];
  const upload = data.network?.[1];
  write("net-in", networkSpeed(download));
  write("net-out", networkSpeed(upload));
  write("interface", data.interface);
  renderLines("volumes", data.volumes.map(item => [
    item.name, bytes(item.used) + " zajęte / " + bytes(item.total),
  ]), "Brak danych o woluminach.");
  renderDrives(data.drives);
  diskProcessRankings = { drives: data.drives, physical: data.disk_process_io_by_drive, overall: data.process_disk_io };
  renderDiskProcessRankings();
  apuLinks.update(combined ? data.igpu : null, data.drives, data.cpu);
  const gpuUsageMap = data.gpu_processes?.gpu;
  const vramUsageMap = data.gpu_processes?.vram;
  processes = (gpuUsageMap || vramUsageMap)
    ? data.processes.map(item => ({
      ...item,
      gpu: gpuUsageMap ? (gpuUsageMap[item.pid] ?? null) : null,
      vram: vramUsageMap ? (vramUsageMap[item.pid] ?? null) : null,
    }))
    : data.processes;
  renderProcesses();
  renderRanking("top-cpu", processes, percent, "cpu");
  renderRanking("top-ram", processes, bytes, "ram");
  renderRanking("top-write", processes, speed, "write");
  const processNames = new Map(processes.map(({ pid, name }) => [pid, name]));
  if (combined) {
    const usage = data.igpu.processes;
    const entries = usage == null ? null : Object.entries(usage).map(([key, value]) => {
      const pid = Number(key);
      return { pid, name: processNames.get(pid), value };
    });
    renderRanking("top-igpu", entries, percent);
  }
  for (const [metric, display] of [["gpu", percent], ["vram", bytes]]) {
    const values = data.gpu_processes?.[metric];
    const entries = values == null ? null : Object.entries(values).map(([key, value]) => {
      const pid = Number(key);
      return { pid, name: processNames.get(pid), value };
    });
    renderRanking("top-" + metric, entries, display);
  }

  if (lastSample !== data.sampled_at) {
    if (lastSample !== null && data.sampled_at < lastSample) clearCharts();
    const values = { cpu: data.cpu, igpu: data.igpu?.usage, ram: data.ram.percent, download, upload };
    const spanMs = chartWindowSeconds * 1000;
    for (const [metric, value] of Object.entries(values)) {
      const history = charts[metric].samples;
      history.push([data.sampled_at, value]);
      while (data.sampled_at - history[0][0] > spanMs) history.shift();
    }
    lastSample = data.sampled_at;
    drawCharts();
  }
}

async function poll(current) {
  if (current !== generation || document.hidden || document.documentElement.dataset.viewMode === "fleet") return;
  try {
    const response = await fetch("/api/status", {
      cache: "no-store",
      signal: AbortSignal.timeout(6000),
    });
    if (current !== generation) return;
    if (response.status === 403) {
      status("Brak dostępu z tego adresu IP", "error");
      return;
    }
    if (response.status === 503) {
      status("Oczekiwanie na pomiary", "error");
    } else {
      if (!response.ok) throw new Error("HTTP " + response.status);
      const data = await response.json();
      if (current !== generation) return;
      render(data);
      status("Na żywo", "live");
    }
  } catch {
    if (current !== generation) return;
    status("Brak połączenia · ponawiam", "error");
  }
  if (current === generation && !document.hidden) {
    pollTimer = window.setTimeout(() => poll(current), 2000);
  }
}

const diskResetButton = byId("disk-reset");
diskResetButton.addEventListener("click", async () => {
  if (!window.confirm("Wyzerować pomiar zapisu godzinowego dla wszystkich dysków?")) return;
  const result = byId("disk-reset-result");
  result.hidden = true;
  diskResetButton.disabled = true;
  try {
    const response = await fetch("/api/disks/reset-hour", {
      method: "POST",
      headers: { "X-Stan-PC-Action": "reset-hourly-write" },
      signal: AbortSignal.timeout(6000),
    });
    if (!response.ok) throw new Error("HTTP " + response.status);
    result.textContent = "Wyzerowano pomiar zapisu godzinowego.";
    window.clearTimeout(pollTimer);
    await poll(++generation);
  } catch {
    result.textContent = "Nie udało się wyzerować pomiaru. Spróbuj ponownie.";
  } finally {
    result.hidden = false;
    diskResetButton.disabled = false;
  }
});

document.addEventListener("visibilitychange", () => {
  document.documentElement.classList.toggle("background-tab", document.hidden);
  window.clearTimeout(pollTimer);
  const current = ++generation;
  if (!document.hidden && document.documentElement.dataset.viewMode !== "fleet") poll(current);
});
window.addEventListener("stanpc-single-resume", () => {
  window.clearTimeout(pollTimer);
  const current = ++generation;
  if (!document.hidden) poll(current);
});

ui.filter.addEventListener("input", renderProcesses);
for (const button of sortButtons) {
  button.addEventListener("click", () => {
    ascending = sort === button.dataset.sort ? !ascending : ["name", "pid"].includes(button.dataset.sort);
    sort = button.dataset.sort;
    for (const item of sortButtons) {
      const header = item.parentElement;
      if (item === button) header.setAttribute("aria-sort", ascending ? "ascending" : "descending");
      else header.removeAttribute("aria-sort");
    }
    renderProcesses();
  });
}
gpuSelect.addEventListener("change", renderGpu);

for (const button of windowButtons) {
  button.addEventListener("click", () => {
    const nextWindow = Number(button.dataset.window);
    if (nextWindow && nextWindow !== chartWindowSeconds) loadHistory(nextWindow);
  });
}

byId("export-csv").addEventListener("click", () => {
  window.location.assign("/api/export?format=csv&window=" + chartWindowSeconds);
});
byId("export-json").addEventListener("click", () => {
  window.location.assign("/api/export?format=json&window=" + chartWindowSeconds);
});

const alertsToggle = byId("alerts-toggle");
const alertsSettings = byId("alerts-settings");
alertsToggle.addEventListener("click", () => {
  const open = alertsSettings.hidden;
  alertsSettings.hidden = !open;
  alertsToggle.setAttribute("aria-expanded", String(open));
});

byId("alerts-form").addEventListener("submit", async event => {
  event.preventDefault();
  const statusEl = byId("alerts-save-status");
  setText(statusEl, "Zapisywanie…");
  const payload = {
    cpu_temp_warn: Number(byId("alert-cpu-warn").value),
    cpu_temp_crit: Number(byId("alert-cpu-crit").value),
    gpu_temp_warn: Number(byId("alert-gpu-warn").value),
    gpu_temp_crit: Number(byId("alert-gpu-crit").value),
    ram_percent_warn: Number(byId("alert-ram-warn").value),
    volume_percent_warn: Number(byId("alert-vol-warn").value),
    disk_temp_warn: Number(byId("alert-disk-warn").value),
    disk_health: Boolean(byId("alert-disk-health").checked),
  };
  try {
    const response = await fetch("/api/alerts/config", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-Stan-PC-Action": "update-alerts",
      },
      body: JSON.stringify(payload),
      signal: AbortSignal.timeout(6000),
    });
    const body = await response.json();
    if (!response.ok) throw new Error(body.error || "HTTP " + response.status);
    alertConfigLoaded = false;
    populateAlertForm(body.alerts);
    setText(statusEl, "Zapisano progi alertów.");
  } catch (error) {
    setText(statusEl, "Błąd: " + (error?.message || "nie udało się zapisać."));
  }
});

const addressInput = byId("address");
addressInput.value = window.location.hostname;
addressInput.addEventListener("input", () => { byId("address-error").hidden = true; });
byId("address-form").addEventListener("submit", event => {
  event.preventDefault();
  const address = addressInput.value.trim();
  const parts = address.split(".");
  const valid = parts.length === 4 && parts.every(part => /^(0|[1-9]\d{0,2})$/.test(part) && Number(part) <= 255);
  const [first, second] = parts.map(Number);
  const local = first === 10 || (first === 172 && second >= 16 && second <= 31)
    || (first === 192 && second === 168) || address === "127.0.0.1";
  if (!valid || !local) {
    write("address-error", "Wpisz lokalny adres IPv4, np. 192.168.1.108.");
    byId("address-error").hidden = false;
    return;
  }
  if (address !== window.location.hostname) window.location.assign(window.location.protocol + "//" + address + ":8780/");
});
let resizeFrame = 0;
window.addEventListener("resize", () => {
  if (resizeFrame) return;
  resizeFrame = requestAnimationFrame(() => {
    resizeFrame = 0;
    drawCharts();
  });
});
poll(++generation);
