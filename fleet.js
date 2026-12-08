"use strict";

(() => {
  const SVG_NS = "http://www.w3.org/2000/svg";
  const byId = id => document.getElementById(id);
  const fleetView = byId("fleet-view");
  const fleetGrid = byId("fleet-grid");
  const fleetStage = byId("fleet-stage");
  const fleetBackbone = byId("fleet-backbone");
  const fleetSummaryText = byId("fleet-summary-text");
  const fleetFeedback = byId("fleet-feedback");
  const fleetDiscovery = byId("fleet-discovery");
  const fleetDiscoveryList = byId("fleet-discovery-list");
  const fleetCountBadge = byId("fleet-count-badge");
  const singleBtn = byId("view-single-btn");
  const fleetBtn = byId("view-fleet-btn");
  const dashboardEl = byId("dashboard");
  if (!fleetView || !fleetGrid || !singleBtn || !fleetBtn) return;

  const fmt1 = new Intl.NumberFormat("pl-PL", { maximumFractionDigits: 1 });
  const fmt0 = new Intl.NumberFormat("pl-PL", { maximumFractionDigits: 0 });
  const clamp = (v, min = 0, max = 100) => Math.min(max, Math.max(min, Number.isFinite(v) ? v : 0));
  const logPct = (val, ref) => clamp(Math.log1p(Math.max(0, val)) / Math.log1p(ref) * 100);

  const varCache = new WeakMap();
  const setVar = (node, prop, value) => {
    let map = varCache.get(node);
    if (!map) varCache.set(node, map = new Map());
    if (map.get(prop) !== value) { map.set(prop, value); node.style.setProperty(prop, value); }
  };
  const setText = (node, val) => { const s = String(val); if (node.textContent !== s) node.textContent = s; };
  const el = (tag, cls, text) => {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text !== undefined) n.textContent = text;
    return n;
  };
  const svgEl = (tag, attrs = {}) => {
    const n = document.createElementNS(SVG_NS, tag);
    for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, String(v));
    return n;
  };

  const formatGiB = b => (Number.isFinite(b) && b > 0 ? fmt1.format(b / 1073741824) : "0");
  const formatRate = bps => {
    if (!Number.isFinite(bps) || bps <= 0) return "0 MB/s";
    const mb = bps / 1048576;
    return mb >= 100 ? fmt0.format(mb) + " MB/s" : mb >= 1 ? fmt1.format(mb) + " MB/s" : fmt0.format(bps / 1024) + " KB/s";
  };
  const formatUptime = s => {
    if (!Number.isFinite(s) || s <= 0) return "";
    const d = Math.floor(s / 86400), h = Math.floor((s % 86400) / 3600), m = Math.floor((s % 3600) / 60);
    return d > 0 ? `${d}d ${h}h` : h > 0 ? `${h}h ${m}m` : `${m}m`;
  };
  const cleanGpuName = s => (s || "").replace(/^NVIDIA GeForce\s+/i, "").replace(/^AMD Radeon\s+/i, "Radeon ");

  const VRAM_RECTS = [
    [36.02, 13.64], [45.32, 13.64], [54.68, 13.64], [64.04, 13.64],
    [36.08, 67.31], [45.32, 67.31], [54.74, 67.31], [64.04, 67.31],
  ];
  const SPARK_SEEDS = [
    [16, 22, 3, -3, 2.0, .78, -.10], [34, 18, -2, 3, 2.4, .94, -.45],
    [54, 24, 3, 2, 1.9, 1.08, -.82], [76, 20, -3, -2, 2.3, .85, -1.18],
    [22, 46, 4, -2, 2.5, 1.15, -.28], [44, 42, -3, -3, 2.1, .74, -.66],
    [66, 48, 2, 4, 2.6, 1.02, -1.04], [82, 44, -4, 2, 1.8, .91, -1.35],
    [18, 72, 3, -4, 2.2, .83, -.19], [38, 68, -2, -3, 2.5, 1.12, -.58],
    [58, 74, 3, -2, 2.0, .79, -.95], [78, 70, -3, -3, 2.4, 1.05, -1.27],
    [28, 34, 2, 3, 1.8, .88, -.37], [62, 30, -2, 4, 2.2, .98, -.73],
    [48, 58, 4, -1, 2.3, .76, -1.11], [72, 60, -3, 2, 1.9, 1.18, -1.48],
  ];

  const cards = new Map();
  let activeMode = "single", fleetPollTimer = 0, fleetGen = 0, backboneFrame = 0, lastNodes = [];

  function fillCells(cells, pct, sharedPct = 0) {
    const n = cells.length, fillCnt = (pct / 100) * n, shCnt = (Math.min(pct, sharedPct) / 100) * n;
    cells.forEach(({ cell, fill }, i) => {
      const f = Math.min(1, Math.max(0, fillCnt - i));
      const sf = Math.min(f, Math.max(0, shCnt - i));
      setVar(fill, "--fill", (f * 100).toFixed(1) + "%");
      if (sharedPct > 0 || f === 0) setVar(fill, "--shared-fill", (f > 0 ? 100 * sf / f : 0).toFixed(1) + "%");
      cell.classList.toggle("lit", f > 0.05);
    });
  }

  function createSparkLayer(cls) {
    const layer = el("div", `core-sparks ${cls}`);
    layer.setAttribute("aria-hidden", "true");
    const items = SPARK_SEEDS.map(([sx, sy, dx, dy, sz, sf, sp]) => {
      const dot = document.createElement("i");
      Object.entries({ "--sx": sx + "%", "--sy": sy + "%", "--dx": dx + "px", "--dy": dy + "px", "--sz": sz + "px", "--sf": sf, "--sp": sp + "s" })
        .forEach(([k, v]) => dot.style.setProperty(k, String(v)));
      layer.append(dot);
      return dot;
    });
    return {
      el: layer,
      update(load) {
        const pct = clamp(load);
        const active = pct <= 1 ? 0 : Math.min(items.length, Math.max(2, Math.ceil(Math.sqrt(pct / 100) * items.length)));
        setVar(layer, "--spark-period", Math.max(0.52, 2.25 - (pct / 100) * 1.68).toFixed(2) + "s");
        items.forEach((dot, i) => dot.classList.toggle("active", i < active));
      },
    };
  }

  function buildBusSvg(key) {
    const svg = svgEl("svg", { class: "fleet-bus-svg", viewBox: "0 0 100 180", preserveAspectRatio: "none", "aria-hidden": "true" });
    const defs = svgEl("defs");
    const safe = key.replace(/[^a-zA-Z0-9_-]/g, "_");
    for (const [id, c1, c2, x1, y1, x2, y2] of [
      [`cr-${safe}`, "#c58eff", "#70c4ff", 0, 42, 100, 42],
      [`cg-${safe}`, "#c58eff", "#70efd5", 0, 46, 0, 134],
      [`cs-${safe}`, "#c58eff", "#ffc97a", 0, 52, 100, 136],
      [`gr-${safe}`, "#70efd5", "#70c4ff", 0, 130, 100, 50],
    ]) {
      const g = svgEl("linearGradient", { id, x1, y1, x2, y2, gradientUnits: "userSpaceOnUse" });
      g.append(svgEl("stop", { offset: "0%", "stop-color": c1 }), svgEl("stop", { offset: "100%", "stop-color": c2 }));
      defs.append(g);
    }
    svg.append(defs);

    const makeBundle = (routes, colorRef, revEven = false) => {
      const group = svgEl("g");
      group.style.setProperty("--bus-color", colorRef);
      const lanes = routes.map((d, idx) => {
        const track = svgEl("path", { d, class: "fleet-bus-track", pathLength: "100" });
        const pulse = svgEl("path", { d, class: "fleet-bus-pulse" + (revEven && idx % 2 ? " reverse" : ""), pathLength: "100" });
        pulse.style.setProperty("--bus-delay", -(idx * 0.43) + "s");
        group.append(track, pulse);
        return pulse;
      });
      svg.append(group);
      return {
        setVisible: on => { group.style.display = on ? "" : "none"; },
        update(intensity) {
          const pct = clamp(intensity), norm = pct / 100;
          setVar(group, "--bus-glow", norm.toFixed(2));
          const period = Math.max(0.65, 2.9 - norm * 2.15);
          const active = pct <= 1 ? 0 : Math.min(lanes.length, Math.max(1, Math.ceil(Math.sqrt(norm) * lanes.length)));
          lanes.forEach((pulse, i) => {
            setVar(pulse, "--bus-period", (period * (0.9 + (i % 3) * 0.14)).toFixed(2) + "s");
            pulse.classList.toggle("active", i < active);
          });
        },
      };
    };

    const cpuRam = makeBundle(["M 0 28 H 100", "M 0 36 H 38 L 46 34 H 100", "M 0 44 H 54 L 62 46 H 100", "M 0 52 H 100"], `url(#cr-${safe})`, true);
    const cpuGpu = makeBundle(["M 0 60 H 18 L 28 72 V 110 L 18 122 H 0", "M 0 66 H 12 L 20 76 V 106 L 12 116 H 0", "M 0 72 H 8 L 13 80 V 102 L 8 110 H 0"], `url(#cg-${safe})`, true);
    const cpuSsd = makeBundle(["M 0 56 H 30 L 66 122 H 100", "M 0 62 H 26 L 62 128 H 100", "M 0 68 H 22 L 58 134 H 100"], `url(#cs-${safe})`, true);
    const gpuRam = makeBundle(["M 0 130 H 24 L 64 58 H 100", "M 0 138 H 28 L 70 64 H 100"], `url(#gr-${safe})`, false);

    const addVias = pts => {
      const g = svgEl("g");
      for (const [cx, cy, fill] of pts) g.append(svgEl("circle", { cx, cy, r: 2.2, fill, opacity: "0.75" }));
      svg.append(g);
      return g;
    };
    addVias([[3, 28, "#c58eff"], [3, 56, "#c58eff"], [97, 28, "#70c4ff"], [97, 52, "#70c4ff"], [97, 122, "#ffc97a"], [97, 134, "#ffc97a"]]);
    const gpuVias = addVias([[3, 122, "#70efd5"], [3, 138, "#70efd5"]]);

    return {
      svg, cpuRam, cpuGpu, cpuSsd, gpuRam,
      setHasDgpu(on) { cpuGpu.setVisible(on); gpuRam.setVisible(on); gpuVias.style.display = on ? "" : "none"; },
    };
  }

  function createPcCard(node) {
    const card = el("article", "fleet-card");
    card.dataset.nodeId = node.id;

    // Header
    const head = el("div", "fleet-card-head");
    const idBox = el("div", "fleet-card-id");
    const led = el("span", "fleet-led");
    led.setAttribute("aria-hidden", "true");
    const hostEl = el("strong", "fleet-host", node.host);
    const ipEl = el("span", "fleet-ip", node.port === 8780 ? node.ip : `${node.ip}:${node.port}`);
    const hwBadge = el("span", "fleet-chip-badge"); hwBadge.hidden = true;
    const alertBadge = el("span", "fleet-alert-badge"); alertBadge.hidden = true;
    idBox.append(led, hostEl, ipEl, hwBadge, alertBadge);

    const actions = el("div", "fleet-card-actions");
    const expandBtn = el("button", "fleet-expand-btn", "Powiększ ↗");
    expandBtn.type = "button";
    expandBtn.title = node.local ? "Przełącz na pełny widok tego komputera" : `Otwórz pełny panel ${node.url}`;
    expandBtn.addEventListener("click", () => node.local ? setViewMode("single") : window.open(card.dataset.url || node.url, "_blank", "noopener"));
    actions.append(expandBtn);
    if (!node.local) {
      const removeBtn = el("button", "fleet-remove-btn", "×");
      removeBtn.type = "button";
      removeBtn.title = "Usuń komputer z widoku wielu PC";
      removeBtn.setAttribute("aria-label", `Usuń ${node.host}`);
      removeBtn.addEventListener("click", () => removeHost(node.id, node.host));
      actions.append(removeBtn);
    }
    head.append(idBox, actions);

    const board = el("div", "fleet-board");

    // 1. CPU (+ iGPU) bay
    const cpuBay = el("section", "fleet-bay bay-cpu");
    const cpuLabel = el("span", "fleet-bay-label", "CPU");
    const cpuNameEl = el("span", "fleet-bay-name");
    const cpuTag = el("span", "fleet-val-tag", "CPU"); cpuTag.hidden = true;
    const cpuVal = el("span", "", "—");
    const cpuValWrap = el("span", "fleet-bay-val"); cpuValWrap.append(cpuTag, cpuVal);
    const igpuVal = el("span", "", "—");
    const igpuValWrap = el("span", "fleet-bay-val igpu-val"); igpuValWrap.hidden = true;
    igpuValWrap.append(el("span", "fleet-val-tag", "iGPU"), igpuVal);
    const cpuHead = el("div", "fleet-bay-head");
    const cpuTitle = el("div", "fleet-bay-title"); cpuTitle.append(cpuLabel, cpuNameEl);
    const cpuVals = el("div", "fleet-bay-vals"); cpuVals.append(cpuValWrap, igpuValWrap);
    cpuHead.append(cpuTitle, cpuVals);

    const miniCpu = el("div", "mini-hw mini-cpu");
    const cpuCavity = el("div", "mini-cpu-cavity");
    const cpuCoresGrid = el("div", "mini-cpu-cores");
    const cpuSparks = createSparkLayer("cpu-sparks");
    const cpuHalf = el("div", "mini-die-half cpu-half"); cpuHalf.append(cpuCoresGrid, cpuSparks.el);
    const igpuCoresGrid = el("div", "mini-igpu-cores");
    const igpuTiles = Array.from({ length: 8 }, () => { const t = el("span", "mini-igpu-core"); igpuCoresGrid.append(t); return t; });
    const igpuSparks = createSparkLayer("igpu-sparks");
    const igpuHalf = el("div", "mini-die-half igpu-half"); igpuHalf.hidden = true; igpuHalf.append(igpuCoresGrid, igpuSparks.el);
    cpuCavity.append(cpuHalf, igpuHalf); miniCpu.append(cpuCavity);
    const cpuStage = el("div", "mini-stage"); cpuStage.append(miniCpu);
    const cpuSub = el("span", "fleet-bay-sub", "—");
    const igpuSub = el("span", "fleet-bay-sub igpu-sub"); igpuSub.hidden = true;
    const cpuFoot = el("div", "fleet-bay-foot"); cpuFoot.append(cpuSub, igpuSub);
    cpuBay.append(cpuHead, cpuStage, cpuFoot);

    // 2. RAM bay
    const ramBay = el("section", "fleet-bay bay-ram");
    const ramVal = el("strong", "fleet-bay-val", "—");
    const ramHead = el("div", "fleet-bay-head"); ramHead.append(el("span", "fleet-bay-label", "RAM"), ramVal);
    const miniRam = el("div", "mini-hw mini-ram");
    const ramSticks = ["first", "second"].map(cls => {
      const stick = el("div", `mini-ram-stick ${cls}`);
      const cells = Array.from({ length: 8 }, () => {
        const cell = el("span", "mini-ram-cell"), fill = document.createElement("i");
        cell.append(fill); stick.append(cell); return { cell, fill };
      });
      const stream = el("div", "mini-ram-stream");
      const particles = Array.from({ length: 5 }, (_, i) => {
        const p = document.createElement("span");
        p.style.setProperty("--lane", (16 + i * 17) + "%");
        p.style.setProperty("--phase", -(i * 0.37) + "s");
        stream.append(p); return p;
      });
      stick.append(stream); miniRam.append(stick);
      return { cells, stream, particles };
    });
    const ramStage = el("div", "mini-stage"); ramStage.append(miniRam);
    const ramSub = el("span", "fleet-bay-sub", "—");
    const ramFoot = el("div", "fleet-bay-foot"); ramFoot.append(ramSub);
    ramBay.append(ramHead, ramStage, ramFoot);

    // 3. Dedicated GPU bay (hidden on iGPU-only PCs)
    const gpuBay = el("section", "fleet-bay bay-gpu");
    const gpuNameEl = el("span", "fleet-bay-name");
    const gpuVal = el("strong", "fleet-bay-val", "—");
    const gpuTitle = el("div", "fleet-bay-title"); gpuTitle.append(el("span", "fleet-bay-label", "GPU"), gpuNameEl);
    const gpuHead = el("div", "fleet-bay-head"); gpuHead.append(gpuTitle, gpuVal);
    const miniGpu = el("div", "mini-hw mini-gpu");
    const gpuDie = el("div", "mini-gpu-die");
    const gpuSparks = createSparkLayer("gpu-sparks");
    gpuDie.append(gpuSparks.el); miniGpu.append(gpuDie);
    const vramChips = VRAM_RECTS.map(([left, top]) => {
      const cell = el("span", "mini-vram"), fill = document.createElement("i");
      cell.style.left = left + "%"; cell.style.top = top + "%";
      cell.append(fill); miniGpu.append(cell); return { cell, fill };
    });
    const gpuStage = el("div", "mini-stage"); gpuStage.append(miniGpu);
    const gpuSub = el("span", "fleet-bay-sub", "—");
    const gpuFoot = el("div", "fleet-bay-foot"); gpuFoot.append(gpuSub);
    gpuBay.append(gpuHead, gpuStage, gpuFoot);

    // 4. SSD / NVMe bay (full-width horizontal M.2 stick)
    const ssdBay = el("section", "fleet-bay bay-ssd");
    const ssdTemp = el("strong", "fleet-bay-val", "—");
    const ssdHead = el("div", "fleet-bay-head"); ssdHead.append(el("span", "fleet-bay-label", "SSD · NVMe"), ssdTemp);
    const miniSsd = el("div", "mini-hw mini-ssd");
    const ssdArt = svgEl("svg", { class: "mini-ssd-art", viewBox: "0 778 1254 410", preserveAspectRatio: "xMidYMid slice", "aria-hidden": "true" });
    ssdArt.append(svgEl("image", { href: "/storage-board.png", width: "1254", height: "1254" }));
    const ssdNandGrid = el("div", "mini-ssd-nands");
    const nandBlocks = Array.from({ length: 4 }, () => { const b = el("span", "mini-nand"); ssdNandGrid.append(b); return b; });
    const ssdPulseSvg = svgEl("svg", { class: "mini-ssd-pulses", viewBox: "0 0 100 100", preserveAspectRatio: "none", "aria-hidden": "true" });
    const ssdReadPath = svgEl("path", { d: "M 14 34 H 90", class: "read", pathLength: "100" });
    const ssdWritePath = svgEl("path", { d: "M 14 66 H 90", class: "write", pathLength: "100" });
    ssdPulseSvg.append(ssdReadPath, ssdWritePath);
    miniSsd.append(ssdArt, ssdNandGrid, ssdPulseSvg);
    const ssdStage = el("div", "mini-stage"); ssdStage.append(miniSsd);
    const ssdRate = el("span", "fleet-bay-ssd-rate", "R: — · W: —");
    const ssdCanvas = el("canvas", "fleet-ssd-mini-chart"); ssdCanvas.width = 92; ssdCanvas.height = 16;
    const ssdFoot = el("div", "fleet-bay-foot"); ssdFoot.append(ssdRate, ssdCanvas);
    ssdBay.append(ssdHead, ssdStage, ssdFoot);

    const bus = buildBusSvg(node.id);
    board.append(cpuBay, bus.svg, ramBay, gpuBay, ssdBay);

    const sparkline = el("div", "fleet-sparkline"); sparkline.setAttribute("aria-hidden", "true");
    const sparkBars = Array.from({ length: 36 }, () => { const s = document.createElement("span"); sparkline.append(s); return s; });
    const offlineBanner = el("p", "fleet-offline-banner"); offlineBanner.hidden = true;
    card.append(head, board, offlineBanner, sparkline);

    let cpuTileEls = [], lastSsdSig = "";
    function ensureCpuTiles(count) {
      const target = Math.max(4, Math.min(12, count || 8));
      if (cpuTileEls.length === target) return;
      setVar(cpuCoresGrid, "--mini-cols", String(target <= 4 ? 2 : target <= 6 ? 3 : 4));
      const frag = document.createDocumentFragment();
      cpuTileEls = Array.from({ length: target }, () => { const t = el("span", "mini-cpu-core"); frag.append(t); return t; });
      cpuCoresGrid.replaceChildren(frag);
    }
    ensureCpuTiles(8);

    function drawSsdMini(samples, alertOn) {
      const sig = (alertOn ? "1:" : "0:") + (samples ? samples.join(",") : "");
      if (sig === lastSsdSig) return;
      lastSsdSig = sig;
      const ctx = ssdCanvas.getContext("2d");
      if (!ctx) return;
      const { width: w, height: h } = ssdCanvas;
      ctx.clearRect(0, 0, w, h);
      if (!samples || samples.length < 2) return;
      const maxV = Math.max(20, ...samples);
      ctx.beginPath();
      samples.forEach((v, i) => {
        const x = (i / (samples.length - 1)) * w;
        const y = h - 2 - (Math.min(maxV, Math.max(0, v)) / maxV) * (h - 4);
        i === 0 ? ctx.moveTo(x, y) : ctx.lineTo(x, y);
      });
      ctx.strokeStyle = alertOn ? "#ffc97a" : "#e2a957";
      ctx.lineWidth = 1.4;
      ctx.stroke();
    }

    function update(data) {
      card.dataset.url = data.url;
      setText(hostEl, data.host);
      setText(ipEl, data.port === 8780 ? data.ip : `${data.ip}:${data.port}`);
      const alerts = Array.isArray(data.alerts) ? data.alerts : [];
      const hasAlert = data.online && alerts.length > 0;
      card.classList.toggle("has-alert", hasAlert);
      card.classList.toggle("is-offline", !data.online);

      if (data.online) {
        const parts = [];
        if (data.gpu?.name) parts.push(cleanGpuName(data.gpu.name));
        else if (data.igpu?.model) parts.push(data.igpu.model.replace(/^AMD\s+/i, ""));
        if (data.cpu_model) {
          const shortCpu = data.cpu_model.replace(/\(R\)|\(TM\)|Processor|CPU|with Radeon.*$/gi, "").replace(/\s+/g, " ").trim().split(" ").slice(0, 3).join(" ");
          if (shortCpu) parts.push(shortCpu);
        }
        const badge = parts.join(" · ");
        hwBadge.hidden = !badge;
        if (badge) setText(hwBadge, badge);
      } else hwBadge.hidden = true;

      if (hasAlert) {
        setText(alertBadge, alerts[0].message || "Alert");
        alertBadge.classList.toggle("is-idle", false);
        alertBadge.hidden = false;
      } else if (data.online && data.uptime > 0 && (data.cpu?.percent ?? 0) < 12) {
        const up = formatUptime(data.uptime);
        alertBadge.hidden = !up;
        if (up) { setText(alertBadge, `Idle · ${up}`); alertBadge.classList.toggle("is-idle", true); }
      } else alertBadge.hidden = true;

      offlineBanner.hidden = data.online;
      if (!data.online) setText(offlineBanner, data.error || "Brak odpowiedzi serwera Stan PC.");

      // 1. CPU + iGPU
      const hasDgpu = Boolean(data.online && data.gpu);
      const hasIgpu = Boolean(data.online && data.igpu);
      const cpuPct = data.online ? clamp(data.cpu?.percent) : 0;
      const igpuPct = hasIgpu ? clamp(data.igpu?.usage) : 0;

      board.classList.toggle("no-dgpu", data.online && !hasDgpu);
      bus.setHasDgpu(!data.online || hasDgpu);
      miniCpu.classList.toggle("is-apu", hasIgpu);
      igpuHalf.hidden = cpuTag.hidden = igpuValWrap.hidden = !hasIgpu;
      setText(cpuLabel, hasIgpu ? "CPU + iGPU" : "CPU");
      cpuNameEl.hidden = !(hasIgpu && data.igpu?.model);
      if (hasIgpu && data.igpu?.model) setText(cpuNameEl, data.igpu.model.replace(/^AMD\s+/i, ""));

      const cpuGlow = (Math.max(cpuPct, igpuPct * 0.7) / 100).toFixed(2);
      setVar(cpuCavity, "--die-glow", cpuGlow);
      setVar(cpuBay, "--bay-glow", cpuGlow);
      const cores = Array.isArray(data.cpu?.cores) && data.cpu.cores.length ? data.cpu.cores : null;
      ensureCpuTiles(cores ? cores.length : 8);
      cpuTileEls.forEach((t, i) => setVar(t, "--core-glow", (!data.online ? 0 : (cores ? clamp(cores[i % cores.length]) : cpuPct) / 100).toFixed(2)));
      cpuSparks.update(cpuPct);

      if (hasIgpu) {
        const g = Math.sqrt(igpuPct / 100).toFixed(2);
        igpuTiles.forEach(t => setVar(t, "--igpu-glow", g));
        igpuSparks.update(igpuPct);
        setText(igpuVal, data.igpu?.usage != null ? fmt0.format(data.igpu.usage) + "%" : "—");
        const ip = [data.igpu?.temperature != null ? fmt0.format(data.igpu.temperature) + "°C" : "", (data.igpu?.shared_bytes || 0) > 0 ? formatGiB(data.igpu.shared_bytes) + " GB" : ""].filter(Boolean);
        igpuSub.hidden = !ip.length;
        if (ip.length) setText(igpuSub, "iGPU: " + ip.join(" · "));
      } else { igpuSparks.update(0); igpuSub.hidden = true; }

      setText(cpuVal, data.online && data.cpu?.percent != null ? fmt0.format(data.cpu.percent) + "%" : "—");
      const cp = [
        data.cpu?.temperature != null ? fmt0.format(data.cpu.temperature) + "°C" : "",
        data.cpu?.power_w != null ? fmt0.format(data.cpu.power_w) + " W" : (data.cpu?.clock_mhz != null ? fmt1.format(data.cpu.clock_mhz / 1000) + " GHz" : ""),
      ].filter(Boolean);
      setText(cpuSub, data.online ? ((hasIgpu ? "CPU: " : "") + (cp.join(" · ") || "Aktywny")) : "Offline");

      // 2. RAM
      const ramPct = data.online ? clamp(data.ram?.percent) : 0;
      const sharedPct = data.online ? clamp(data.ram?.shared_percent) : 0;
      setVar(ramBay, "--bay-glow", (ramPct / 100).toFixed(2));
      for (const s of ramSticks) {
        fillCells(s.cells, ramPct, sharedPct);
        const active = ramPct <= 2 ? 0 : Math.ceil((ramPct / 100) * s.particles.length);
        setVar(s.stream, "--cycle", Math.max(0.9, 2.8 - (ramPct / 100) * 1.7).toFixed(2) + "s");
        s.particles.forEach((p, i) => p.classList.toggle("active", i < active));
      }
      setText(ramVal, data.online && data.ram?.percent != null ? fmt0.format(data.ram.percent) + "%" : "—");
      setText(ramSub, data.online && data.ram?.total > 0 ? `${formatGiB(data.ram.used)} / ${formatGiB(data.ram.total)} GB` : (data.online ? "—" : "Offline"));

      // 3. Dedicated GPU
      const gpuUsage = hasDgpu ? clamp(data.gpu.usage) : 0;
      let vramPct = 0, gpuSubText = data.online ? "—" : "Offline";
      if (hasDgpu) {
        const sn = cleanGpuName(data.gpu.name);
        gpuNameEl.hidden = !sn;
        if (sn) setText(gpuNameEl, sn);
        vramPct = data.gpu.vram_percent != null ? clamp(data.gpu.vram_percent) : (data.gpu.total_mb > 0 ? clamp((data.gpu.used_mb / data.gpu.total_mb) * 100) : 0);
        gpuSubText = [
          data.gpu.total_mb > 0 ? `VRAM ${fmt1.format((data.gpu.used_mb || 0) / 1024)} / ${fmt0.format(data.gpu.total_mb / 1024)} GB` : "",
          data.gpu.temperature != null ? fmt0.format(data.gpu.temperature) + "°C" : "",
          data.gpu.power_w != null ? fmt0.format(data.gpu.power_w) + " W" : "",
        ].filter(Boolean).join(" · ") || data.gpu.name;
      } else gpuNameEl.hidden = true;

      const gpuGlow = Math.sqrt(gpuUsage / 100).toFixed(2);
      setVar(gpuDie, "--die-glow", gpuGlow);
      setVar(gpuBay, "--bay-glow", gpuGlow);
      gpuSparks.update(gpuUsage);
      fillCells(vramChips, vramPct);
      setText(gpuVal, hasDgpu ? fmt0.format(gpuUsage) + "%" : "—");
      setText(gpuSub, gpuSubText);

      // 4. SSD + per-bay alerts
      const rBps = data.online ? (data.ssd?.read_bps || 0) : 0, wBps = data.online ? (data.ssd?.write_bps || 0) : 0;
      const ssdAct = data.online ? logPct((rBps + wBps) / 1048576, 600) : 0;
      const alertMatch = rx => alerts.some(a => rx.test((a.metric || "") + " " + (a.message || "")));
      const ssdAlert = alertMatch(/disk|dysk|smart|ssd|vol/i);
      cpuBay.classList.toggle("bay-alert", alertMatch(/cpu/i));
      gpuBay.classList.toggle("bay-alert", alertMatch(/gpu/i));
      ramBay.classList.toggle("bay-alert", alertMatch(/ram|pami/i));
      ssdBay.classList.toggle("bay-alert", ssdAlert);
      setVar(ssdBay, "--bay-glow", (ssdAct / 100).toFixed(2));

      const drives = Array.isArray(data.ssd?.drives) ? data.ssd.drives : [];
      nandBlocks.forEach((b, i) => {
        const d = drives[i], r = d ? (d.read_bps || 0) : (i === 0 ? rBps : 0), w = d ? (d.write_bps || 0) : (i === 0 ? wBps : 0);
        const g = !data.online ? 0 : logPct((r + w) / 1048576, 250) / 100;
        b.classList.toggle("reading", data.online && r > 65536);
        b.classList.toggle("writing", data.online && w > 65536);
        setVar(b, "--nand-glow", (ssdAlert ? Math.max(0.65, g) : g).toFixed(2));
      });
      setVar(ssdReadPath, "--ssd-period", Math.max(0.55, 2.3 - (logPct(rBps / 1048576, 600) / 100) * 1.65).toFixed(2) + "s");
      setVar(ssdWritePath, "--ssd-period", Math.max(0.55, 2.3 - (logPct(wBps / 1048576, 600) / 100) * 1.65).toFixed(2) + "s");
      ssdReadPath.classList.toggle("active", data.online && rBps > 65536);
      ssdWritePath.classList.toggle("active", data.online && wBps > 65536);
      setText(ssdRate, data.online ? `R: ${formatRate(rBps)} · W: ${formatRate(wBps)}` : "Offline");
      setText(ssdTemp, data.online && data.ssd?.max_temp != null ? `${fmt0.format(data.ssd.max_temp)}°C` : (data.online ? `${data.ssd?.drive_count || 0} dysk.` : "—"));
      drawSsdMini(data.ssd_history, ssdAlert);

      // 5. PCB Buses
      const pcieInt = hasDgpu ? Math.max(gpuUsage, logPct(((data.gpu.pcie_rx || 0) + (data.gpu.pcie_tx || 0)) / 1048576, 500)) : 0;
      bus.cpuRam.update(data.online ? Math.max(cpuPct, igpuPct, ramPct * 0.85) : 0);
      bus.cpuGpu.update(data.online && hasDgpu ? pcieInt : 0);
      bus.cpuSsd.update(data.online ? Math.max(ssdAct, cpuPct * 0.25) : 0);
      bus.gpuRam.update(data.online && hasDgpu ? Math.max(gpuUsage * 0.8, vramPct * 0.5) : 0);

      // 6. Bottom sparkline
      const hist = Array.isArray(data.history) ? data.history : [], pad = Math.max(0, sparkBars.length - hist.length);
      sparkBars.forEach((bar, i) => {
        const v = i < pad ? 0 : clamp(hist[i - pad]);
        setVar(bar, "--bar", Math.max(10, v) + "%");
        setVar(bar, "--bar-alpha", (v / 100).toFixed(2));
      });
    }

    update(node);
    return { el: card, update };
  }

  function drawBackbone() {
    backboneFrame = 0;
    if (fleetView.hidden || !fleetBackbone || !fleetStage) return;
    const sRect = fleetStage.getBoundingClientRect();
    if (!sRect.width || !sRect.height) return;
    const w = Math.round(sRect.width), h = Math.round(sRect.height + 18), hubX = Math.round(w / 2);
    fleetBackbone.setAttribute("viewBox", `0 0 ${w} ${h}`);
    const frag = document.createDocumentFragment();
    lastNodes.forEach((node, idx) => {
      const entry = cards.get(node.id);
      if (!entry) return;
      const r = entry.el.getBoundingClientRect();
      const tx = Math.round(r.left - sRect.left + r.width * 0.5), ty = Math.round(r.top - sRect.top + 18);
      const sx = hubX + (idx - (lastNodes.length - 1) / 2) * 5, midY = Math.max(8, ty - 12), dx = tx - sx;
      const ch = Math.min(14, Math.abs(dx) * 0.45), dir = dx >= 0 ? 1 : -1;
      const d = Math.abs(dx) < 6 ? `M ${sx} 0 V ${ty}` : `M ${sx} 0 V ${Math.max(4, midY - ch)} L ${sx + dir * ch} ${midY} H ${tx - dir * ch} L ${tx} ${Math.min(ty, midY + ch)} V ${ty}`;
      const pulse = svgEl("path", { d, class: "backbone-pulse" + (!node.online ? " offline" : (node.alerts?.length ? " alert" : "")), pathLength: "100" });
      pulse.style.setProperty("--bus-period", Math.max(1.1, 3.2 - (node.online ? clamp(node.cpu?.percent) : 0) * 0.019).toFixed(2) + "s");
      pulse.style.setProperty("--bus-delay", -(idx * 0.55) + "s");
      frag.append(svgEl("path", { d, class: "backbone-rail", pathLength: "100" }), pulse);
    });
    fleetBackbone.replaceChildren(frag);
  }
  const scheduleBackbone = () => { if (!backboneFrame) backboneFrame = requestAnimationFrame(drawBackbone); };

  function renderFleet(payload) {
    const nodes = Array.isArray(payload.nodes) ? payload.nodes : [];
    lastNodes = nodes;
    fleetCountBadge.hidden = false;
    setText(fleetCountBadge, nodes.length);
    const online = payload.online_count ?? nodes.filter(n => n.online).length;
    const alerts = payload.alert_count ?? 0;
    const aWord = alerts === 1 ? "alert" : (alerts >= 2 && alerts <= 4 ? "alerty" : "alertów");
    setText(fleetSummaryText, `${online}/${nodes.length} online · ${alerts} ${aWord}`);

    const ids = new Set(nodes.map(n => n.id));
    for (const [id, entry] of cards) if (!ids.has(id)) { entry.el.remove(); cards.delete(id); }
    nodes.forEach((node, i) => {
      let entry = cards.get(node.id);
      if (!entry) cards.set(node.id, entry = createPcCard(node));
      else entry.update(node);
      if (fleetGrid.children[i] !== entry.el) fleetGrid.insertBefore(entry.el, fleetGrid.children[i] || null);
    });
    scheduleBackbone();
  }

  const showFeedback = (msg, err = false) => { setText(fleetFeedback, msg); fleetFeedback.classList.toggle("error", err); fleetFeedback.hidden = !msg; };

  async function apiPost(url, action, bodyObj = null, timeoutMs = 8000) {
    const headers = { "X-Stan-PC-Action": action };
    if (bodyObj) headers["Content-Type"] = "application/json";
    const res = await fetch(url, { method: "POST", headers, body: bodyObj ? JSON.stringify(bodyObj) : undefined, signal: AbortSignal.timeout(timeoutMs) });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || "HTTP " + res.status);
    return data;
  }

  async function pollFleet(gen) {
    if (gen !== fleetGen || activeMode !== "fleet" || document.hidden) return;
    try {
      const res = await fetch("/api/fleet", { cache: "no-store", signal: AbortSignal.timeout(8000) });
      if (gen !== fleetGen || activeMode !== "fleet") return;
      if (!res.ok) throw new Error("HTTP " + res.status);
      const data = await res.json();
      if (gen !== fleetGen || activeMode !== "fleet") return;
      renderFleet(data);
      fleetView.classList.toggle("fleet-paused", false);
    } catch {
      if (gen !== fleetGen || activeMode !== "fleet") return;
      fleetView.classList.toggle("fleet-paused", true);
      setText(fleetSummaryText, "Brak połączenia z flotą · ponawiam…");
    }
    if (gen === fleetGen && activeMode === "fleet" && !document.hidden) fleetPollTimer = window.setTimeout(() => pollFleet(gen), 2000);
  }

  async function addHost(raw, label = "") {
    const s = raw.trim();
    if (!s) return;
    const [addrPart, portPart] = s.includes(":") ? s.split(":") : [s, "8780"];
    const address = addrPart.trim(), port = Number(portPart), parts = address.split(".");
    const [a, b] = parts.map(Number);
    const valid = parts.length === 4 && parts.every(p => /^(0|[1-9]\d{0,2})$/.test(p) && Number(p) <= 255);
    const lan = a === 10 || (a === 172 && b >= 16 && b <= 31) || (a === 192 && b === 168) || address === "127.0.0.1";
    if (!valid || !lan || !Number.isInteger(port) || port < 1 || port > 65535) {
      showFeedback("Podaj lokalny adres IPv4 (np. 192.168.1.15 lub 192.168.1.15:8780).", true);
      return;
    }
    showFeedback(`Dodawanie ${address}…`);
    try {
      renderFleet(await apiPost("/api/fleet/hosts", "update-fleet", { action: "add", address, port, label }));
      showFeedback(`Dodano komputer ${address}.`);
      byId("fleet-add-ip").value = "";
    } catch (e) { showFeedback("Błąd: " + (e?.message || "nie udało się dodać hosta."), true); }
  }

  async function removeHost(id, label) {
    if (!window.confirm(`Usunąć komputer ${label} (${id}) z widoku wielu PC?`)) return;
    try {
      renderFleet(await apiPost("/api/fleet/hosts", "update-fleet", { action: "remove", id }));
      showFeedback(`Usunięto komputer ${label}.`);
    } catch (e) { showFeedback("Błąd: " + (e?.message || "nie udało się usunąć hosta."), true); }
  }

  async function discoverLan() {
    const btn = byId("fleet-discover-btn");
    btn.disabled = true; setText(btn, "Skanowanie…");
    showFeedback("Skanowanie lokalnej podsieci na porcie 8780…");
    try {
      const { discovered = [] } = await apiPost("/api/fleet/discover", "discover-fleet", null, 15000);
      fleetDiscovery.hidden = false;
      const frag = document.createDocumentFragment();
      if (!discovered.length) frag.append(el("p", "muted", "Nie znaleziono innych aktywnych serwerów Stan PC w tej podsieci."));
      for (const item of discovered) {
        const row = el("div", "fleet-discovered-item");
        row.append(el("span", "", `${item.host} (${item.address})${item.cpu_model ? " · " + item.cpu_model : ""}`));
        if (item.already_added) row.append(el("span", "muted", "Już na liście"));
        else {
          const addBtn = el("button", "", "+ Dodaj"); addBtn.type = "button";
          addBtn.addEventListener("click", async () => {
            addBtn.disabled = true;
            await addHost(`${item.address}:${item.port}`, item.host !== item.address ? item.host : "");
            setText(addBtn, "Dodano");
          });
          row.append(addBtn);
        }
        frag.append(row);
      }
      fleetDiscoveryList.replaceChildren(frag);
      showFeedback(`Zakończono skanowanie. Znaleziono: ${discovered.length}.`);
    } catch (e) { showFeedback("Nie udało się przeskanować sieci: " + (e?.message || "błąd."), true); }
    finally { btn.disabled = false; setText(btn, "Skanuj LAN"); }
  }

  function setViewMode(mode) {
    activeMode = mode === "fleet" ? "fleet" : "single";
    const isFleet = activeMode === "fleet";
    document.documentElement.dataset.viewMode = activeMode;
    singleBtn.classList.toggle("active", !isFleet); singleBtn.setAttribute("aria-pressed", String(!isFleet));
    fleetBtn.classList.toggle("active", isFleet); fleetBtn.setAttribute("aria-pressed", String(isFleet));
    fleetView.hidden = !isFleet;
    if (dashboardEl) dashboardEl.hidden = isFleet;
    if (typeof hardware !== "undefined" && hardware?.pause) hardware.pause(isFleet);
    try { window.localStorage.setItem("stanpc_view_mode", activeMode); } catch {}
    window.clearTimeout(fleetPollTimer);
    fleetGen++;
    if (isFleet) { pollFleet(fleetGen); scheduleBackbone(); }
    else window.dispatchEvent(new Event("stanpc-single-resume"));
  }

  singleBtn.addEventListener("click", () => setViewMode("single"));
  fleetBtn.addEventListener("click", () => setViewMode("fleet"));
  byId("fleet-add-form").addEventListener("submit", e => { e.preventDefault(); addHost(byId("fleet-add-ip").value); });
  byId("fleet-discover-btn").addEventListener("click", discoverLan);
  byId("fleet-discovery-close").addEventListener("click", () => { fleetDiscovery.hidden = true; });

  const densityBtns = [...document.querySelectorAll(".density-btn")];
  const applyDensity = cols => {
    fleetGrid.dataset.columns = cols;
    densityBtns.forEach(b => { const on = b.dataset.columns === cols; b.classList.toggle("active", on); b.setAttribute("aria-pressed", String(on)); });
    try { window.localStorage.setItem("stanpc_fleet_cols", cols); } catch {}
    scheduleBackbone();
  };
  densityBtns.forEach(b => b.addEventListener("click", () => applyDensity(b.dataset.columns)));
  try { const c = window.localStorage.getItem("stanpc_fleet_cols"); if (["2", "3", "auto"].includes(c)) applyDensity(c); } catch {}

  document.addEventListener("visibilitychange", () => { window.clearTimeout(fleetPollTimer); fleetGen++; if (!document.hidden && activeMode === "fleet") pollFleet(fleetGen); });
  window.addEventListener("resize", () => { if (activeMode === "fleet") scheduleBackbone(); });

  fetch("/api/fleet", { cache: "no-store" }).then(r => (r.ok ? r.json() : null)).then(d => {
    if (d?.nodes) { fleetCountBadge.hidden = false; setText(fleetCountBadge, d.nodes.length); }
  }).catch(() => {});

  let initMode = new URLSearchParams(window.location.search).get("view");
  if (!initMode) try { initMode = window.localStorage.getItem("stanpc_view_mode"); } catch {}
  if (initMode === "fleet") setViewMode("fleet");
})();
