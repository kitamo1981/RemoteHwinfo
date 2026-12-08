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

  const cards = new Map();
  let activeMode = "single";
  let fleetPollTimer = 0;
  let fleetGen = 0;
  let backboneFrame = 0;
  let lastNodes = [];

  // Exact VRAM chip positions in desktop-gpu.png (1774x887) as percentages
  const VRAM_RECTS = [
    [36.02, 13.64], [45.32, 13.64], [54.68, 13.64], [64.04, 13.64],
    [36.08, 67.31], [45.32, 67.31], [54.74, 67.31], [64.04, 67.31],
  ];

  // Deterministic organic micro-spark positions & drift vectors inside CPU/GPU dies
  const SPARK_SEEDS = [
    [16, 22, 3, -3, 2.0, 0.78, -0.10],
    [34, 18, -2, 3, 2.4, 0.94, -0.45],
    [54, 24, 3, 2, 1.9, 1.08, -0.82],
    [76, 20, -3, -2, 2.3, 0.85, -1.18],
    [22, 46, 4, -2, 2.5, 1.15, -0.28],
    [44, 42, -3, -3, 2.1, 0.74, -0.66],
    [66, 48, 2, 4, 2.6, 1.02, -1.04],
    [82, 44, -4, 2, 1.8, 0.91, -1.35],
    [18, 72, 3, -4, 2.2, 0.83, -0.19],
    [38, 68, -2, -3, 2.5, 1.12, -0.58],
    [58, 74, 3, -2, 2.0, 0.79, -0.95],
    [78, 70, -3, -3, 2.4, 1.05, -1.27],
    [28, 34, 2, 3, 1.8, 0.88, -0.37],
    [62, 30, -2, 4, 2.2, 0.98, -0.73],
    [48, 58, 4, -1, 2.3, 0.76, -1.11],
    [72, 60, -3, 2, 1.9, 1.18, -1.48],
  ];

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  function svgEl(tag, attrs = {}) {
    const node = document.createElementNS(SVG_NS, tag);
    for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, String(v));
    return node;
  }

  function setText(node, value) {
    const text = String(value);
    if (node.textContent !== text) node.textContent = text;
  }

  function formatGiB(bytes) {
    if (!Number.isFinite(bytes) || bytes <= 0) return "0";
    return fmt1.format(bytes / (1024 ** 3));
  }

  function formatRateMB(bps) {
    if (!Number.isFinite(bps) || bps <= 0) return "0 MB/s";
    const mb = bps / (1024 * 1024);
    if (mb >= 100) return fmt0.format(mb) + " MB/s";
    if (mb >= 1) return fmt1.format(mb) + " MB/s";
    const kb = bps / 1024;
    return fmt0.format(kb) + " KB/s";
  }

  function formatUptime(seconds) {
    if (!Number.isFinite(seconds) || seconds <= 0) return "";
    const days = Math.floor(seconds / 86400);
    const hours = Math.floor((seconds % 86400) / 3600);
    if (days > 0) return `${days}d ${hours}h`;
    const mins = Math.floor((seconds % 3600) / 60);
    return hours > 0 ? `${hours}h ${mins}m` : `${mins}m`;
  }

  function createSparkLayer(extraClass) {
    const layer = el("div", `core-sparks ${extraClass}`);
    layer.setAttribute("aria-hidden", "true");
    const items = SPARK_SEEDS.map(([sx, sy, dx, dy, sz, sf, sp]) => {
      const spark = document.createElement("i");
      spark.style.setProperty("--sx", sx + "%");
      spark.style.setProperty("--sy", sy + "%");
      spark.style.setProperty("--dx", dx + "px");
      spark.style.setProperty("--dy", dy + "px");
      spark.style.setProperty("--sz", sz + "px");
      spark.style.setProperty("--sf", String(sf));
      spark.style.setProperty("--sp", sp + "s");
      layer.append(spark);
      return spark;
    });
    return {
      el: layer,
      update(load) {
        const pct = clamp(load);
        const activeCount = pct <= 1 ? 0 : Math.min(items.length, Math.max(2, Math.ceil(Math.sqrt(pct / 100) * items.length)));
        const period = Math.max(0.52, 2.25 - (pct / 100) * 1.68);
        layer.style.setProperty("--spark-period", period.toFixed(2) + "s");
        items.forEach((spark, idx) => spark.classList.toggle("active", idx < activeCount));
      },
    };
  }

  function buildBusSvg(uniqueKey) {
    const svg = svgEl("svg", {
      class: "fleet-bus-svg",
      viewBox: "0 0 100 180",
      preserveAspectRatio: "none",
      "aria-hidden": "true",
    });
    const defs = svgEl("defs");
    const makeGrad = (id, c1, c2, x1, y1, x2, y2) => {
      const g = svgEl("linearGradient", { id, x1, y1, x2, y2, gradientUnits: "userSpaceOnUse" });
      g.append(
        svgEl("stop", { offset: "0%", "stop-color": c1 }),
        svgEl("stop", { offset: "100%", "stop-color": c2 }),
      );
      defs.append(g);
    };
    const safe = uniqueKey.replace(/[^a-zA-Z0-9_-]/g, "_");
    makeGrad(`g-cr-${safe}`, "#c58eff", "#70c4ff", 0, 42, 100, 42);
    makeGrad(`g-cg-${safe}`, "#c58eff", "#70efd5", 0, 46, 0, 134);
    makeGrad(`g-cs-${safe}`, "#c58eff", "#ffc97a", 0, 52, 100, 136);
    makeGrad(`g-gr-${safe}`, "#70efd5", "#70c4ff", 0, 130, 100, 50);
    svg.append(defs);

    const makeBundle = (routes, colorRef, reverseEven = false) => {
      const group = svgEl("g");
      group.style.setProperty("--bus-color", colorRef);
      const lanes = routes.map((d, idx) => {
        const track = svgEl("path", { d, class: "fleet-bus-track", pathLength: "100" });
        const pulse = svgEl("path", {
          d,
          class: "fleet-bus-pulse" + (reverseEven && idx % 2 === 1 ? " reverse" : ""),
          pathLength: "100",
        });
        pulse.style.setProperty("--bus-delay", -(idx * 0.43) + "s");
        group.append(track, pulse);
        return { track, pulse };
      });
      svg.append(group);
      return {
        setVisible(visible) {
          group.style.display = visible ? "" : "none";
        },
        update(intensity) {
          const pct = clamp(intensity);
          const norm = pct / 100;
          group.style.setProperty("--bus-glow", norm.toFixed(2));
          const period = Math.max(0.65, 2.9 - norm * 2.15);
          const activeCount = pct <= 1 ? 0 : Math.min(lanes.length, Math.max(1, Math.ceil(Math.sqrt(norm) * lanes.length)));
          lanes.forEach(({ pulse }, idx) => {
            pulse.style.setProperty("--bus-period", (period * (0.9 + (idx % 3) * 0.14)).toFixed(2) + "s");
            pulse.classList.toggle("active", idx < activeCount);
          });
        },
      };
    };

    // CPU (top-left) <-> RAM (top-right): 4 horizontal PCB memory traces
    const cpuRam = makeBundle([
      "M 0 28 H 100",
      "M 0 36 H 38 L 46 34 H 100",
      "M 0 44 H 54 L 62 46 H 100",
      "M 0 52 H 100",
    ], `url(#g-cr-${safe})`, true);

    // CPU (top-left) <-> GPU (bottom-left): 3 PCIe lanes curving cleanly in the bus gap
    const cpuGpu = makeBundle([
      "M 0 60 H 18 L 28 72 V 110 L 18 122 H 0",
      "M 0 66 H 12 L 20 76 V 106 L 12 116 H 0",
      "M 0 72 H 8 L 13 80 V 102 L 8 110 H 0",
    ], `url(#g-cg-${safe})`, true);

    // CPU (top-left) <-> SSD (bottom-right): 3 diagonal 45-degree NVMe traces
    const cpuSsd = makeBundle([
      "M 0 56 H 30 L 66 122 H 100",
      "M 0 62 H 26 L 62 128 H 100",
      "M 0 68 H 22 L 58 134 H 100",
    ], `url(#g-cs-${safe})`, true);

    // GPU (bottom-left) <-> RAM (top-right): 2 DMA diagonal traces
    const gpuRam = makeBundle([
      "M 0 130 H 24 L 64 58 H 100",
      "M 0 138 H 28 L 70 64 H 100",
    ], `url(#g-gr-${safe})`, false);

    // Subtle via dots at trace junctions (split dGPU vias so they hide cleanly on iGPU-only PCs)
    const viaGroup = svgEl("g");
    for (const [cx, cy, color] of [
      [3, 28, "#c58eff"], [3, 56, "#c58eff"], [97, 28, "#70c4ff"], [97, 52, "#70c4ff"],
      [97, 122, "#ffc97a"], [97, 134, "#ffc97a"],
    ]) {
      viaGroup.append(svgEl("circle", { cx, cy, r: 2.2, fill: color, opacity: "0.75" }));
    }
    const gpuViaGroup = svgEl("g");
    for (const [cx, cy, color] of [
      [3, 122, "#70efd5"], [3, 138, "#70efd5"],
    ]) {
      gpuViaGroup.append(svgEl("circle", { cx, cy, r: 2.2, fill: color, opacity: "0.75" }));
    }
    svg.append(viaGroup, gpuViaGroup);

    return {
      svg,
      cpuRam,
      cpuGpu,
      cpuSsd,
      gpuRam,
      setHasDgpu(hasDgpu) {
        cpuGpu.setVisible(hasDgpu);
        gpuRam.setVisible(hasDgpu);
        gpuViaGroup.style.display = hasDgpu ? "" : "none";
      },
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
    const hwBadge = el("span", "fleet-chip-badge");
    hwBadge.hidden = true;
    const alertBadge = el("span", "fleet-alert-badge");
    alertBadge.hidden = true;
    idBox.append(led, hostEl, ipEl, hwBadge, alertBadge);

    const actions = el("div", "fleet-card-actions");
    const expandBtn = el("button", "fleet-expand-btn", "Powiększ ↗");
    expandBtn.type = "button";
    expandBtn.title = node.local ? "Przełącz na pełny widok tego komputera" : `Otwórz pełny panel ${node.url}`;
    expandBtn.addEventListener("click", () => {
      if (node.local) {
        setViewMode("single");
      } else {
        window.open(card.dataset.url || node.url, "_blank", "noopener");
      }
    });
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

    // Motherboard PCB stage
    const board = el("div", "fleet-board");

    // --- 1. CPU (+ iGPU) BAY ---
    const cpuBay = el("section", "fleet-bay bay-cpu");
    const cpuHead = el("div", "fleet-bay-head");
    const cpuTitle = el("div", "fleet-bay-title");
    const cpuLabel = el("span", "fleet-bay-label", "CPU");
    const cpuNameEl = el("span", "fleet-bay-name");
    cpuTitle.append(cpuLabel, cpuNameEl);
    const cpuVals = el("div", "fleet-bay-vals");
    const cpuValWrap = el("span", "fleet-bay-val");
    const cpuTag = el("span", "fleet-val-tag", "CPU");
    cpuTag.hidden = true;
    const cpuVal = document.createElement("span");
    cpuVal.textContent = "—";
    cpuValWrap.append(cpuTag, cpuVal);
    const igpuValWrap = el("span", "fleet-bay-val igpu-val");
    igpuValWrap.hidden = true;
    const igpuTag = el("span", "fleet-val-tag", "iGPU");
    const igpuVal = document.createElement("span");
    igpuVal.textContent = "—";
    igpuValWrap.append(igpuTag, igpuVal);
    cpuVals.append(cpuValWrap, igpuValWrap);
    cpuHead.append(cpuTitle, cpuVals);

    const cpuStage = el("div", "mini-stage");
    const miniCpu = el("div", "mini-hw mini-cpu");
    const cpuCavity = el("div", "mini-cpu-cavity");
    const cpuHalf = el("div", "mini-die-half cpu-half");
    const cpuCoresGrid = el("div", "mini-cpu-cores");
    const cpuSparks = createSparkLayer("cpu-sparks");
    cpuHalf.append(cpuCoresGrid, cpuSparks.el);

    const igpuHalf = el("div", "mini-die-half igpu-half");
    igpuHalf.hidden = true;
    const igpuCoresGrid = el("div", "mini-igpu-cores");
    const igpuTiles = Array.from({ length: 8 }, () => {
      const tile = el("span", "mini-igpu-core");
      igpuCoresGrid.append(tile);
      return tile;
    });
    const igpuSparks = createSparkLayer("igpu-sparks");
    igpuHalf.append(igpuCoresGrid, igpuSparks.el);

    cpuCavity.append(cpuHalf, igpuHalf);
    miniCpu.append(cpuCavity);
    cpuStage.append(miniCpu);

    const cpuFoot = el("div", "fleet-bay-foot");
    const cpuSub = el("span", "fleet-bay-sub", "—");
    const igpuSub = el("span", "fleet-bay-sub igpu-sub");
    igpuSub.hidden = true;
    cpuFoot.append(cpuSub, igpuSub);
    cpuBay.append(cpuHead, cpuStage, cpuFoot);

    // --- 2. RAM BAY ---
    const ramBay = el("section", "fleet-bay bay-ram");
    const ramHead = el("div", "fleet-bay-head");
    const ramLabel = el("span", "fleet-bay-label", "RAM");
    const ramVal = el("strong", "fleet-bay-val", "—");
    ramHead.append(ramLabel, ramVal);

    const ramStage = el("div", "mini-stage");
    const miniRam = el("div", "mini-hw mini-ram");
    const buildRamStick = cls => {
      const stick = el("div", `mini-ram-stick ${cls}`);
      const cells = Array.from({ length: 8 }, () => {
        const cell = el("span", "mini-ram-cell");
        const fill = document.createElement("i");
        cell.append(fill);
        stick.append(cell);
        return { cell, fill };
      });
      const stream = el("div", "mini-ram-stream");
      const particles = Array.from({ length: 5 }, (_, idx) => {
        const p = document.createElement("span");
        p.style.setProperty("--lane", (16 + idx * 17) + "%");
        p.style.setProperty("--phase", -(idx * 0.37) + "s");
        stream.append(p);
        return p;
      });
      stick.append(stream);
      miniRam.append(stick);
      return { cells, stream, particles };
    };
    const ramSticks = [buildRamStick("first"), buildRamStick("second")];
    ramStage.append(miniRam);
    const ramFoot = el("div", "fleet-bay-foot");
    const ramSub = el("span", "fleet-bay-sub", "—");
    ramFoot.append(ramSub);
    ramBay.append(ramHead, ramStage, ramFoot);

    // --- 3. DEDICATED GPU BAY (full-width card artwork, hidden when PC has only iGPU) ---
    const gpuBay = el("section", "fleet-bay bay-gpu");
    const gpuHead = el("div", "fleet-bay-head");
    const gpuTitle = el("div", "fleet-bay-title");
    const gpuLabel = el("span", "fleet-bay-label", "GPU");
    const gpuNameEl = el("span", "fleet-bay-name");
    gpuTitle.append(gpuLabel, gpuNameEl);
    const gpuVal = el("strong", "fleet-bay-val", "—");
    gpuHead.append(gpuTitle, gpuVal);

    const gpuStage = el("div", "mini-stage");
    const miniGpu = el("div", "mini-hw mini-gpu");
    const gpuDie = el("div", "mini-gpu-die");
    const gpuSparks = createSparkLayer("gpu-sparks");
    gpuDie.append(gpuSparks.el);
    miniGpu.append(gpuDie);
    const vramChips = VRAM_RECTS.map(([left, top]) => {
      const chip = el("span", "mini-vram");
      chip.style.left = left + "%";
      chip.style.top = top + "%";
      const fill = document.createElement("i");
      chip.append(fill);
      miniGpu.append(chip);
      return { chip, fill };
    });
    gpuStage.append(miniGpu);

    const gpuFoot = el("div", "fleet-bay-foot");
    const gpuSub = el("span", "fleet-bay-sub", "—");
    gpuFoot.append(gpuSub);
    gpuBay.append(gpuHead, gpuStage, gpuFoot);

    // --- 4. SSD / NVMe BAY (full-width horizontal M.2 stick) ---
    const ssdBay = el("section", "fleet-bay bay-ssd");
    const ssdHead = el("div", "fleet-bay-head");
    const ssdLabel = el("span", "fleet-bay-label", "SSD · NVMe");
    const ssdTemp = el("strong", "fleet-bay-val", "—");
    ssdHead.append(ssdLabel, ssdTemp);

    const ssdStage = el("div", "mini-stage");
    const miniSsd = el("div", "mini-hw mini-ssd");
    const ssdArt = svgEl("svg", {
      class: "mini-ssd-art",
      viewBox: "0 778 1254 410",
      preserveAspectRatio: "xMidYMid slice",
      "aria-hidden": "true",
    });
    const ssdImg = svgEl("image", {
      href: "/storage-board.png",
      width: "1254",
      height: "1254",
    });
    ssdArt.append(ssdImg);
    const ssdNandGrid = el("div", "mini-ssd-nands");
    const nandBlocks = Array.from({ length: 4 }, () => {
      const block = el("span", "mini-nand");
      ssdNandGrid.append(block);
      return block;
    });
    const ssdPulseSvg = svgEl("svg", {
      class: "mini-ssd-pulses",
      viewBox: "0 0 100 100",
      preserveAspectRatio: "none",
      "aria-hidden": "true",
    });
    const ssdReadPath = svgEl("path", { d: "M 14 34 H 90", class: "read", pathLength: "100" });
    const ssdWritePath = svgEl("path", { d: "M 14 66 H 90", class: "write", pathLength: "100" });
    ssdPulseSvg.append(ssdReadPath, ssdWritePath);
    miniSsd.append(ssdArt, ssdNandGrid, ssdPulseSvg);
    ssdStage.append(miniSsd);

    const ssdFoot = el("div", "fleet-bay-foot");
    const ssdRate = el("span", "fleet-bay-ssd-rate", "R: — · W: —");
    const ssdMiniCanvas = el("canvas", "fleet-ssd-mini-chart");
    ssdMiniCanvas.width = 92;
    ssdMiniCanvas.height = 16;
    ssdFoot.append(ssdRate, ssdMiniCanvas);
    ssdBay.append(ssdHead, ssdStage, ssdFoot);

    // Central animated PCB Bus
    const bus = buildBusSvg(node.id);
    board.append(cpuBay, bus.svg, ramBay, gpuBay, ssdBay);

    // Bottom 2-minute activity sparkline bars
    const sparkline = el("div", "fleet-sparkline");
    sparkline.setAttribute("aria-hidden", "true");
    const sparkBars = Array.from({ length: 36 }, () => {
      const bar = document.createElement("span");
      sparkline.append(bar);
      return bar;
    });

    const offlineBanner = el("p", "fleet-offline-banner");
    offlineBanner.hidden = true;

    card.append(head, board, offlineBanner, sparkline);

    let cpuTileEls = [];
    function ensureCpuTiles(count) {
      const target = Math.max(4, Math.min(12, count || 8));
      if (cpuTileEls.length === target) return;
      const cols = target <= 4 ? 2 : target <= 6 ? 3 : 4;
      cpuCoresGrid.style.setProperty("--mini-cols", String(cols));
      const frag = document.createDocumentFragment();
      cpuTileEls = Array.from({ length: target }, () => {
        const tile = el("span", "mini-cpu-core");
        frag.append(tile);
        return tile;
      });
      cpuCoresGrid.replaceChildren(frag);
    }
    ensureCpuTiles(8);

    function drawSsdMiniSparkline(samples, hasAlert) {
      const ctx = ssdMiniCanvas.getContext("2d");
      if (!ctx) return;
      const w = ssdMiniCanvas.width;
      const h = ssdMiniCanvas.height;
      ctx.clearRect(0, 0, w, h);
      if (!samples || samples.length < 2) return;
      const maxVal = Math.max(20, ...samples);
      ctx.beginPath();
      samples.forEach((val, idx) => {
        const x = (idx / (samples.length - 1)) * w;
        const y = h - 2 - (Math.min(maxVal, Math.max(0, val)) / maxVal) * (h - 4);
        if (idx === 0) ctx.moveTo(x, y);
        else ctx.lineTo(x, y);
      });
      ctx.strokeStyle = hasAlert ? "#ffc97a" : "#e2a957";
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

      // Build compact hardware badge (e.g., "RTX 4070 · Ryzen 7" or "Ryzen APU · Radeon 780M")
      if (data.online) {
        const parts = [];
        if (data.gpu?.name) {
          parts.push(data.gpu.name.replace(/^NVIDIA GeForce\s+/i, "").replace(/^AMD Radeon\s+/i, "Radeon "));
        } else if (data.igpu?.model) {
          parts.push(data.igpu.model.replace(/^AMD\s+/i, ""));
        }
        if (data.cpu_model) {
          const shortCpu = data.cpu_model
            .replace(/\(R\)|\(TM\)|Processor|CPU|with Radeon.*$/gi, "")
            .replace(/\s+/g, " ")
            .trim()
            .split(" ")
            .slice(0, 3)
            .join(" ");
          if (shortCpu) parts.push(shortCpu);
        }
        const badgeText = parts.join(" · ");
        hwBadge.hidden = !badgeText;
        if (badgeText) setText(hwBadge, badgeText);
      } else {
        hwBadge.hidden = true;
      }

      if (hasAlert) {
        const first = alerts[0];
        setText(alertBadge, first.message || "Alert");
        alertBadge.classList.toggle("is-idle", false);
        alertBadge.hidden = false;
      } else if (data.online && data.uptime > 0 && (data.cpu?.percent ?? 0) < 12) {
        const up = formatUptime(data.uptime);
        if (up) {
          setText(alertBadge, `Idle · ${up}`);
          alertBadge.classList.toggle("is-idle", true);
          alertBadge.hidden = false;
        } else {
          alertBadge.hidden = true;
        }
      } else {
        alertBadge.hidden = true;
      }

      offlineBanner.hidden = data.online;
      if (!data.online) {
        setText(offlineBanner, data.error || "Brak odpowiedzi serwera Stan PC.");
      }

      // ---- 1. CPU (+ iGPU) UPDATE ----
      const hasDgpu = Boolean(data.online && data.gpu);
      const hasIgpu = Boolean(data.online && data.igpu);
      const cpuPct = data.online ? clamp(data.cpu?.percent) : 0;
      const igpuPct = hasIgpu ? clamp(data.igpu?.usage) : 0;

      // Toggle 3-bay (iGPU-only, no discrete GPU bay) vs 4-bay (discrete GPU visible)
      board.classList.toggle("no-dgpu", data.online && !hasDgpu);
      bus.setHasDgpu(!data.online || hasDgpu);

      // Whenever PC has iGPU (either dual iGPU+dGPU or iGPU-only), split the CPU die in half: CPU | iGPU
      miniCpu.classList.toggle("is-apu", hasIgpu);
      igpuHalf.hidden = !hasIgpu;
      cpuTag.hidden = !hasIgpu;
      igpuValWrap.hidden = !hasIgpu;
      setText(cpuLabel, hasIgpu ? "CPU + iGPU" : "CPU");
      if (hasIgpu && data.igpu?.model) {
        setText(cpuNameEl, data.igpu.model.replace(/^AMD\s+/i, ""));
        cpuNameEl.hidden = false;
      } else {
        cpuNameEl.hidden = true;
      }

      cpuCavity.style.setProperty("--die-glow", (Math.max(cpuPct, igpuPct * 0.7) / 100).toFixed(2));
      cpuBay.style.setProperty("--bay-glow", (Math.max(cpuPct, igpuPct * 0.7) / 100).toFixed(2));
      const coreLoads = Array.isArray(data.cpu?.cores) && data.cpu.cores.length ? data.cpu.cores : null;
      ensureCpuTiles(coreLoads ? coreLoads.length : 8);
      cpuTileEls.forEach((tile, idx) => {
        const load = !data.online ? 0 : (coreLoads ? clamp(coreLoads[idx % coreLoads.length]) : cpuPct);
        tile.style.setProperty("--core-glow", (load / 100).toFixed(2));
      });
      cpuSparks.update(cpuPct);

      if (hasIgpu) {
        const igpuGlow = Math.sqrt(igpuPct / 100);
        igpuTiles.forEach(tile => tile.style.setProperty("--igpu-glow", igpuGlow.toFixed(2)));
        igpuSparks.update(igpuPct);
        setText(igpuVal, data.igpu?.usage != null ? fmt0.format(data.igpu.usage) + "%" : "—");
        const igpuParts = [];
        if (data.igpu?.temperature != null) igpuParts.push(fmt0.format(data.igpu.temperature) + "°C");
        if ((data.igpu?.shared_bytes || 0) > 0) igpuParts.push(formatGiB(data.igpu.shared_bytes) + " GB");
        igpuSub.hidden = igpuParts.length === 0;
        if (igpuParts.length) setText(igpuSub, "iGPU: " + igpuParts.join(" · "));
      } else {
        igpuSparks.update(0);
        igpuSub.hidden = true;
      }

      setText(cpuVal, data.online && data.cpu?.percent != null ? fmt0.format(data.cpu.percent) + "%" : "—");
      const cpuParts = [];
      if (data.cpu?.temperature != null) cpuParts.push(fmt0.format(data.cpu.temperature) + "°C");
      if (data.cpu?.power_w != null) cpuParts.push(fmt0.format(data.cpu.power_w) + " W");
      else if (data.cpu?.clock_mhz != null) cpuParts.push(fmt1.format(data.cpu.clock_mhz / 1000) + " GHz");
      setText(cpuSub, data.online ? ((hasIgpu ? "CPU: " : "") + (cpuParts.join(" · ") || "Aktywny")) : "Offline");

      // ---- 2. RAM UPDATE ----
      const ramPct = data.online ? clamp(data.ram?.percent) : 0;
      const sharedPct = data.online ? clamp(data.ram?.shared_percent) : 0;
      ramBay.style.setProperty("--bay-glow", (ramPct / 100).toFixed(2));
      for (const stick of ramSticks) {
        const totalCells = stick.cells.length;
        const fillCount = (ramPct / 100) * totalCells;
        const sharedCount = (Math.min(ramPct, sharedPct) / 100) * totalCells;
        stick.cells.forEach(({ cell, fill }, idx) => {
          const frac = Math.min(1, Math.max(0, fillCount - idx));
          const sFrac = Math.min(frac, Math.max(0, sharedCount - idx));
          fill.style.setProperty("--fill", (frac * 100).toFixed(1) + "%");
          fill.style.setProperty("--shared-fill", (frac > 0 ? (100 * sFrac / frac) : 0).toFixed(1) + "%");
          cell.classList.toggle("lit", frac > 0.05);
        });
        const activeStreams = ramPct <= 2 ? 0 : Math.ceil((ramPct / 100) * stick.particles.length);
        stick.stream.style.setProperty("--cycle", Math.max(0.9, 2.8 - (ramPct / 100) * 1.7).toFixed(2) + "s");
        stick.particles.forEach((p, idx) => p.classList.toggle("active", idx < activeStreams));
      }
      setText(ramVal, data.online && data.ram?.percent != null ? fmt0.format(data.ram.percent) + "%" : "—");
      setText(
        ramSub,
        data.online && data.ram?.total > 0
          ? `${formatGiB(data.ram.used)} / ${formatGiB(data.ram.total)} GB`
          : (data.online ? "—" : "Offline"),
      );

      // ---- 3. DEDICATED GPU UPDATE (external card only; module hidden on iGPU-only PCs) ----
      const gpuUsage = hasDgpu ? clamp(data.gpu.usage) : 0;
      let vramPct = 0;
      let gpuSubText = data.online ? "—" : "Offline";
      if (hasDgpu) {
        setText(gpuLabel, "GPU");
        const shortGpu = (data.gpu.name || "")
          .replace(/^NVIDIA GeForce\s+/i, "")
          .replace(/^AMD Radeon\s+/i, "Radeon ");
        setText(gpuNameEl, shortGpu);
        gpuNameEl.hidden = !shortGpu;
        vramPct = data.gpu.vram_percent != null
          ? clamp(data.gpu.vram_percent)
          : (data.gpu.total_mb > 0 ? clamp((data.gpu.used_mb / data.gpu.total_mb) * 100) : 0);
        const parts = [];
        if (data.gpu.total_mb > 0) {
          parts.push(`VRAM ${fmt1.format((data.gpu.used_mb || 0) / 1024)} / ${fmt0.format(data.gpu.total_mb / 1024)} GB`);
        }
        if (data.gpu.temperature != null) parts.push(fmt0.format(data.gpu.temperature) + "°C");
        if (data.gpu.power_w != null) parts.push(fmt0.format(data.gpu.power_w) + " W");
        gpuSubText = parts.join(" · ") || data.gpu.name;
      } else {
        gpuNameEl.hidden = true;
      }

      const gpuGlow = Math.sqrt(gpuUsage / 100);
      gpuDie.style.setProperty("--die-glow", gpuGlow.toFixed(2));
      gpuBay.style.setProperty("--bay-glow", gpuGlow.toFixed(2));
      gpuSparks.update(gpuUsage);
      // Fill 8 VRAM chips progressively with VRAM usage
      const vramFillCount = (vramPct / 100) * vramChips.length;
      vramChips.forEach(({ chip, fill }, idx) => {
        const frac = Math.min(1, Math.max(0, vramFillCount - idx));
        fill.style.setProperty("--fill", (frac * 100).toFixed(1) + "%");
        chip.classList.toggle("lit", frac > 0.05);
      });
      setText(gpuVal, hasDgpu ? fmt0.format(gpuUsage) + "%" : "—");
      setText(gpuSub, gpuSubText);

      // ---- 4. SSD / NVMe UPDATE ----
      const readBps = data.online ? (data.ssd?.read_bps || 0) : 0;
      const writeBps = data.online ? (data.ssd?.write_bps || 0) : 0;
      const totalIoMB = (readBps + writeBps) / (1024 * 1024);
      const ssdActivity = data.online ? clamp(Math.log1p(totalIoMB) / Math.log1p(600) * 100) : 0;
      const hasCpuAlert = alerts.some(a => /cpu/i.test((a.metric || "") + " " + (a.message || "")));
      const hasGpuAlert = alerts.some(a => /gpu/i.test((a.metric || "") + " " + (a.message || "")));
      const hasRamAlert = alerts.some(a => /ram|pami/i.test((a.metric || "") + " " + (a.message || "")));
      const hasSsdAlert = alerts.some(a => /disk|dysk|smart|ssd|vol/i.test((a.metric || "") + " " + (a.message || "")));
      cpuBay.classList.toggle("bay-alert", hasCpuAlert);
      gpuBay.classList.toggle("bay-alert", hasGpuAlert);
      ramBay.classList.toggle("bay-alert", hasRamAlert);
      ssdBay.classList.toggle("bay-alert", hasSsdAlert);
      ssdBay.style.setProperty("--bay-glow", (ssdActivity / 100).toFixed(2));

      const drives = Array.isArray(data.ssd?.drives) ? data.ssd.drives : [];
      nandBlocks.forEach((block, idx) => {
        const drv = drives[idx];
        const r = drv ? (drv.read_bps || 0) : (idx === 0 ? readBps : 0);
        const w = drv ? (drv.write_bps || 0) : (idx === 0 ? writeBps : 0);
        const activeRead = data.online && r > 64 * 1024;
        const activeWrite = data.online && w > 64 * 1024;
        const glow = !data.online ? 0 : Math.min(1, Math.log1p((r + w) / (1024 * 1024)) / Math.log1p(250));
        block.classList.toggle("reading", activeRead);
        block.classList.toggle("writing", activeWrite);
        block.style.setProperty("--nand-glow", (hasSsdAlert ? Math.max(0.65, glow) : glow).toFixed(2));
      });

      const readActive = data.online && readBps > 64 * 1024;
      const writeActive = data.online && writeBps > 64 * 1024;
      const readSpeed = Math.max(0.55, 2.3 - clamp(Math.log1p(readBps / (1024 * 1024)) / Math.log1p(600)) * 1.65);
      const writeSpeed = Math.max(0.55, 2.3 - clamp(Math.log1p(writeBps / (1024 * 1024)) / Math.log1p(600)) * 1.65);
      ssdReadPath.style.setProperty("--ssd-period", readSpeed.toFixed(2) + "s");
      ssdWritePath.style.setProperty("--ssd-period", writeSpeed.toFixed(2) + "s");
      ssdReadPath.classList.toggle("active", readActive);
      ssdWritePath.classList.toggle("active", writeActive);

      setText(ssdRate, data.online ? `R: ${formatRateMB(readBps)} · W: ${formatRateMB(writeBps)}` : "Offline");
      setText(ssdTemp, data.online && data.ssd?.max_temp != null ? `${fmt0.format(data.ssd.max_temp)}°C` : (data.online ? `${data.ssd?.drive_count || 0} dysk.` : "—"));
      drawSsdMiniSparkline(data.ssd_history, hasSsdAlert);

      // ---- 5. INTER-COMPONENT PCB BUS ANIMATIONS ----
      const pcieMB = hasDgpu ? ((data.gpu.pcie_rx || 0) + (data.gpu.pcie_tx || 0)) / (1024 * 1024) : 0;
      const pcieIntensity = hasDgpu ? Math.max(gpuUsage, clamp(Math.log1p(pcieMB) / Math.log1p(500) * 100)) : 0;
      bus.cpuRam.update(data.online ? Math.max(cpuPct, igpuPct, ramPct * 0.85) : 0);
      bus.cpuGpu.update(data.online && hasDgpu ? pcieIntensity : 0);
      bus.cpuSsd.update(data.online ? Math.max(ssdActivity, cpuPct * 0.25) : 0);
      bus.gpuRam.update(data.online && hasDgpu ? Math.max(gpuUsage * 0.8, vramPct * 0.5) : 0);

      // ---- 6. BOTTOM ACTIVITY SPARKLINE ----
      const hist = Array.isArray(data.history) ? data.history : [];
      const pad = Math.max(0, sparkBars.length - hist.length);
      sparkBars.forEach((bar, idx) => {
        const val = idx < pad ? 0 : clamp(hist[idx - pad]);
        bar.style.setProperty("--bar", Math.max(10, val) + "%");
        bar.style.setProperty("--bar-alpha", (val / 100).toFixed(2));
      });
    }

    update(node);
    return { el: card, update };
  }

  function drawBackbone() {
    backboneFrame = 0;
    if (fleetView.hidden || !fleetBackbone || !fleetStage) return;
    const stageRect = fleetStage.getBoundingClientRect();
    if (!stageRect.width || !stageRect.height) return;

    const w = Math.round(stageRect.width);
    const h = Math.round(stageRect.height + 18);
    fleetBackbone.setAttribute("viewBox", `0 0 ${w} ${h}`);

    const frag = document.createDocumentFragment();
    const hubX = Math.round(w / 2);
    const hubY = 0;

    lastNodes.forEach((node, idx) => {
      const entry = cards.get(node.id);
      if (!entry) return;
      const rect = entry.el.getBoundingClientRect();
      const targetX = Math.round(rect.left - stageRect.left + rect.width * 0.5);
      const targetY = Math.round(rect.top - stageRect.top + 18);
      const laneOffset = (idx - (lastNodes.length - 1) / 2) * 5;
      const startX = hubX + laneOffset;
      const midY = Math.max(8, targetY - 12);
      const dx = targetX - startX;
      const chamfer = Math.min(14, Math.abs(dx) * 0.45);
      const dir = dx >= 0 ? 1 : -1;
      const d = Math.abs(dx) < 6
        ? `M ${startX} ${hubY} V ${targetY}`
        : `M ${startX} ${hubY} V ${Math.max(4, midY - chamfer)} L ${startX + dir * chamfer} ${midY} H ${targetX - dir * chamfer} L ${targetX} ${Math.min(targetY, midY + chamfer)} V ${targetY}`;

      const rail = svgEl("path", { d, class: "backbone-rail", pathLength: "100" });
      const pulse = svgEl("path", {
        d,
        class: "backbone-pulse" + (!node.online ? " offline" : (node.alerts?.length ? " alert" : "")),
        pathLength: "100",
      });
      const load = node.online ? clamp(node.cpu?.percent) : 0;
      const period = Math.max(1.1, 3.2 - (load / 100) * 1.9);
      pulse.style.setProperty("--bus-period", period.toFixed(2) + "s");
      pulse.style.setProperty("--bus-delay", -(idx * 0.55) + "s");
      frag.append(rail, pulse);
    });
    fleetBackbone.replaceChildren(frag);
  }

  function scheduleBackbone() {
    if (backboneFrame) return;
    backboneFrame = requestAnimationFrame(drawBackbone);
  }

  function renderFleet(payload) {
    const nodes = Array.isArray(payload.nodes) ? payload.nodes : [];
    lastNodes = nodes;

    // Update top badge count
    fleetCountBadge.hidden = false;
    setText(fleetCountBadge, String(nodes.length));

    // Summary pill
    const online = payload.online_count ?? nodes.filter(n => n.online).length;
    const alerts = payload.alert_count ?? 0;
    const alertLabel = alerts === 1 ? "1 alert" : (alerts >= 2 && alerts <= 4 ? `${alerts} alerty` : `${alerts} alertów`);
    setText(fleetSummaryText, `${online}/${nodes.length} online · ${alertLabel}`);

    // Reconcile cards in order without destroying active CSS animations
    const incomingIds = new Set(nodes.map(n => n.id));
    for (const [id, entry] of cards) {
      if (!incomingIds.has(id)) {
        entry.el.remove();
        cards.delete(id);
      }
    }

    nodes.forEach((node, index) => {
      let entry = cards.get(node.id);
      if (!entry) {
        entry = createPcCard(node);
        cards.set(node.id, entry);
      } else {
        entry.update(node);
      }
      const current = fleetGrid.children[index];
      if (current !== entry.el) {
        fleetGrid.insertBefore(entry.el, current || null);
      }
    });

    scheduleBackbone();
  }

  function showFeedback(message, isError = false) {
    setText(fleetFeedback, message);
    fleetFeedback.classList.toggle("error", isError);
    fleetFeedback.hidden = !message;
  }

  async function pollFleet(gen) {
    if (gen !== fleetGen || activeMode !== "fleet" || document.hidden) return;
    try {
      const response = await fetch("/api/fleet", {
        cache: "no-store",
        signal: AbortSignal.timeout(8000),
      });
      if (gen !== fleetGen || activeMode !== "fleet") return;
      if (!response.ok) throw new Error("HTTP " + response.status);
      const data = await response.json();
      if (gen !== fleetGen || activeMode !== "fleet") return;
      renderFleet(data);
      fleetView.classList.toggle("fleet-paused", false);
    } catch {
      if (gen !== fleetGen || activeMode !== "fleet") return;
      fleetView.classList.toggle("fleet-paused", true);
      setText(fleetSummaryText, "Brak połączenia z flotą · ponawiam…");
    }
    if (gen === fleetGen && activeMode === "fleet" && !document.hidden) {
      fleetPollTimer = window.setTimeout(() => pollFleet(gen), 2000);
    }
  }

  async function addHost(rawAddress, label = "") {
    const cleaned = rawAddress.trim();
    if (!cleaned) return;
    let address = cleaned;
    let port = 8780;
    if (cleaned.includes(":")) {
      const [h, p] = cleaned.split(":");
      address = h.trim();
      port = Number(p);
    }
    const parts = address.split(".");
    const valid = parts.length === 4 && parts.every(part => /^(0|[1-9]\d{0,2})$/.test(part) && Number(part) <= 255);
    const [first, second] = parts.map(Number);
    const local = first === 10 || (first === 172 && second >= 16 && second <= 31)
      || (first === 192 && second === 168) || address === "127.0.0.1";
    if (!valid || !local || !Number.isInteger(port) || port < 1 || port > 65535) {
      showFeedback("Podaj lokalny adres IPv4 (np. 192.168.1.15 lub 192.168.1.15:8780).", true);
      return;
    }

    showFeedback(`Dodawanie ${address}…`, false);
    try {
      const response = await fetch("/api/fleet/hosts", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-Stan-PC-Action": "update-fleet",
        },
        body: JSON.stringify({ action: "add", address, port, label }),
        signal: AbortSignal.timeout(8000),
      });
      const body = await response.json();
      if (!response.ok) throw new Error(body.error || "HTTP " + response.status);
      renderFleet(body);
      showFeedback(`Dodano komputer ${address}.`, false);
      byId("fleet-add-ip").value = "";
    } catch (error) {
      showFeedback("Błąd: " + (error?.message || "nie udało się dodać hosta."), true);
    }
  }

  async function removeHost(id, label) {
    if (!window.confirm(`Usunąć komputer ${label} (${id}) z widoku wielu PC?`)) return;
    try {
      const response = await fetch("/api/fleet/hosts", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-Stan-PC-Action": "update-fleet",
        },
        body: JSON.stringify({ action: "remove", id }),
        signal: AbortSignal.timeout(8000),
      });
      const body = await response.json();
      if (!response.ok) throw new Error(body.error || "HTTP " + response.status);
      renderFleet(body);
      showFeedback(`Usunięto komputer ${label}.`, false);
    } catch (error) {
      showFeedback("Błąd: " + (error?.message || "nie udało się usunąć hosta."), true);
    }
  }

  async function discoverLan() {
    const btn = byId("fleet-discover-btn");
    btn.disabled = true;
    setText(btn, "Skanowanie…");
    showFeedback("Skanowanie lokalnej podsieci na porcie 8780…", false);
    try {
      const response = await fetch("/api/fleet/discover", {
        method: "POST",
        headers: { "X-Stan-PC-Action": "discover-fleet" },
        signal: AbortSignal.timeout(15000),
      });
      const body = await response.json();
      if (!response.ok) throw new Error(body.error || "HTTP " + response.status);
      const found = Array.isArray(body.discovered) ? body.discovered : [];
      fleetDiscovery.hidden = false;
      const frag = document.createDocumentFragment();
      if (!found.length) {
        frag.append(el("p", "muted", "Nie znaleziono innych aktywnych serwerów Stan PC w tej podsieci."));
      } else {
        for (const item of found) {
          const row = el("div", "fleet-discovered-item");
          const label = el("span", "", `${item.host} (${item.address})${item.cpu_model ? " · " + item.cpu_model : ""}`);
          row.append(label);
          if (item.already_added) {
            row.append(el("span", "muted", "Już na liście"));
          } else {
            const addBtn = el("button", "", "+ Dodaj");
            addBtn.type = "button";
            addBtn.addEventListener("click", async () => {
              addBtn.disabled = true;
              await addHost(`${item.address}:${item.port}`, item.host !== item.address ? item.host : "");
              setText(addBtn, "Dodano");
            });
            row.append(addBtn);
          }
          frag.append(row);
        }
      }
      fleetDiscoveryList.replaceChildren(frag);
      showFeedback(`Zakończono skanowanie. Znaleziono: ${found.length}.`, false);
    } catch (error) {
      showFeedback("Nie udało się przeskanować sieci: " + (error?.message || "błąd."), true);
    } finally {
      btn.disabled = false;
      setText(btn, "Skanuj LAN");
    }
  }

  function setViewMode(mode) {
    activeMode = mode === "fleet" ? "fleet" : "single";
    const isFleet = activeMode === "fleet";
    document.documentElement.dataset.viewMode = activeMode;
    singleBtn.classList.toggle("active", !isFleet);
    singleBtn.setAttribute("aria-pressed", String(!isFleet));
    fleetBtn.classList.toggle("active", isFleet);
    fleetBtn.setAttribute("aria-pressed", String(isFleet));

    fleetView.hidden = !isFleet;
    if (dashboardEl) {
      if (isFleet) {
        dashboardEl.dataset.wasVisible = String(!dashboardEl.hidden);
        dashboardEl.hidden = true;
      } else {
        dashboardEl.hidden = false;
      }
    }
    if (typeof hardware !== "undefined" && hardware?.pause) {
      hardware.pause(isFleet);
    }

    try {
      window.localStorage.setItem("stanpc_view_mode", activeMode);
    } catch { /* ignore storage restrictions */ }

    window.clearTimeout(fleetPollTimer);
    fleetGen++;
    if (isFleet) {
      pollFleet(fleetGen);
      scheduleBackbone();
    }
  }

  // Event wiring
  singleBtn.addEventListener("click", () => setViewMode("single"));
  fleetBtn.addEventListener("click", () => setViewMode("fleet"));

  byId("fleet-add-form").addEventListener("submit", event => {
    event.preventDefault();
    addHost(byId("fleet-add-ip").value);
  });
  byId("fleet-discover-btn").addEventListener("click", discoverLan);
  byId("fleet-discovery-close").addEventListener("click", () => { fleetDiscovery.hidden = true; });

  const densityButtons = [...document.querySelectorAll(".density-btn")];
  function applyDensity(cols) {
    fleetGrid.dataset.columns = cols;
    for (const btn of densityButtons) {
      const on = btn.dataset.columns === cols;
      btn.classList.toggle("active", on);
      btn.setAttribute("aria-pressed", String(on));
    }
    try { window.localStorage.setItem("stanpc_fleet_cols", cols); } catch {}
    scheduleBackbone();
  }
  for (const btn of densityButtons) {
    btn.addEventListener("click", () => applyDensity(btn.dataset.columns));
  }
  try {
    const savedCols = window.localStorage.getItem("stanpc_fleet_cols");
    if (savedCols && ["2", "3", "auto"].includes(savedCols)) applyDensity(savedCols);
  } catch {}

  document.addEventListener("visibilitychange", () => {
    window.clearTimeout(fleetPollTimer);
    fleetGen++;
    if (!document.hidden && activeMode === "fleet") {
      pollFleet(fleetGen);
    }
  });
  window.addEventListener("resize", () => {
    if (activeMode === "fleet") scheduleBackbone();
  });

  // Light initial check to populate the host-count badge even when starting in single-PC mode
  fetch("/api/fleet", { cache: "no-store" })
    .then(r => (r.ok ? r.json() : null))
    .then(data => {
      if (data && Array.isArray(data.nodes)) {
        fleetCountBadge.hidden = false;
        setText(fleetCountBadge, String(data.nodes.length));
      }
    })
    .catch(() => {});

  // Restore saved mode or ?view=fleet query parameter
  const params = new URLSearchParams(window.location.search);
  let initialMode = params.get("view");
  if (!initialMode) {
    try { initialMode = window.localStorage.getItem("stanpc_view_mode"); } catch {}
  }
  if (initialMode === "fleet") {
    setViewMode("fleet");
  }
})();
