"use strict";

const byId = id => document.getElementById(id);
const ui = {
  status: byId("status"), dashboard: byId("dashboard"),
  filter: byId("filter"), rows: byId("processes"),
};
const format = new Intl.NumberFormat("pl-PL", { maximumFractionDigits: 1 });
const sortButtons = [...document.querySelectorAll("[data-sort]")];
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
  hardware.pause(state !== "live");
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
      const cells = [row.insertCell(), row.insertCell(), row.insertCell(), row.insertCell()];
      cells[1].textContent = String(item.pid);
      entry = { row, cells, values: [] };
      processRows.set(item.pid, entry);
    }
    const [name, cpu, ram] = entry.values;
    if (entry.values.length === 0 || name !== item.name) setText(entry.cells[0], item.name || "—");
    if (entry.values.length === 0 || cpu !== item.cpu) setText(entry.cells[2], percent(item.cpu));
    if (entry.values.length === 0 || ram !== item.ram) setText(entry.cells[3], bytes(item.ram));
    entry.values = [item.name, item.cpu, item.ram];
    const current = ui.rows.children[index];
    if (current !== entry.row) ui.rows.insertBefore(entry.row, current ?? null);
  });
  if (!rows.length && !processRows.has(null)) {
    const row = document.createElement("tr");
    const cell = row.insertCell();
    cell.colSpan = 4;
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
  write("disk-trace-note", physical?.active
    ? "Operacje przypisane przez system do dysku. Buforowany zapis może pojawić się pod nazwą procesu systemowego."
    : "Brak aktywnego pomiaru dla poszczególnych dysków. Dostępny jest osobny ranking łączny.");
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
  const max = percentage ? 100 : Math.max(1, ...samples.map(([, value]) => value ?? 0));
  const yFor = value => height - 2 - (height - 4) * value / max;
  ctx.beginPath();
  samples.forEach(([time, value], index) => {
    if (value == null) return;
    const x = width - 2 - (width - 4) * (end - time) / 120000;
    const previous = samples[index - 1];
    if (previous?.[1] != null && time - previous[0] <= 5000) ctx.lineTo(x, yFor(value));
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

function render(data) {
  ui.dashboard.hidden = false;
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
  processes = data.processes;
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
    for (const [metric, value] of Object.entries(values)) {
      const history = charts[metric].samples;
      history.push([data.sampled_at, value]);
      while (data.sampled_at - history[0][0] > 120000) history.shift();
    }
    lastSample = data.sampled_at;
    drawCharts();
  }
}

async function poll(current) {
  if (current !== generation || document.hidden) return;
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
