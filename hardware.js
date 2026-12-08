"use strict";

const hardware = (() => {
  const atlasWidth = 1024;
  const atlasHeight = 1536;
  const svgNamespace = "http://www.w3.org/2000/svg";
  const byId = id => document.getElementById(id);
  const clamp = usage => Math.min(100, Math.max(0, usage ?? 0));
  const pulsePeriods = new WeakMap();

  // Limit repainting of SVG dash offsets without increasing the existing CPU thread cadence.
  function pulseTiming(element, seconds, maxSteps = Infinity) {
    const ticks = Math.max(1, Math.round(seconds * 30));
    if (pulsePeriods.get(element) === ticks) return;
    pulsePeriods.set(element, ticks);
    element.style.setProperty("--pulse-period", ticks / 30 + "s");
    element.style.setProperty("--pulse-steps", Math.min(ticks, maxSteps));
  }

  // All rectangles and trace paths use the same pixel coordinates as the unlit artwork.
  function scene(id, [x, y, width, height], [imageWidth, imageHeight] = [atlasWidth, atlasHeight]) {
    const element = byId(id);
    element.style.setProperty("--aspect", width / height);
    element.style.setProperty("--atlas-size", `${100 * imageWidth / width}% ${100 * imageHeight / height}%`);
    element.style.setProperty("--atlas-position", `${100 * x / (imageWidth - width || 1)}% ${100 * y / (imageHeight - height || 1)}%`);
    return {
      element,
      viewBox: [x, y, width, height].join(" "),
      place(target, [left, top, rectWidth, rectHeight]) {
        Object.assign(target.style, {
          left: 100 * (left - x) / width + "%",
          top: 100 * (top - y) / height + "%",
          width: 100 * rectWidth / width + "%",
          height: 100 * rectHeight / height + "%",
        });
      },
    };
  }

  const gpuScene = scene("gpu-board", [0, 0, 1774, 887], [1774, 887]);
  const ramScene = scene("ram-board", [246, 518, 533, 491]);
  const cpuScene = { element: byId("cpu-board"), viewBox: "0 0 1254 1030" };

  function cells(id, count, position) {
    const row = byId(id);
    return Array.from({ length: count }, (_, index) => {
      const cell = document.createElement("span");
      const fill = document.createElement("i");
      if (position) position(cell, index);
      cell.append(fill);
      row.append(cell);
      return fill;
    });
  }

  function electronField(id, count) {
    const field = byId(id);
    const particles = Array.from({ length: count }, (_, index) => {
      const particle = document.createElement("span");
      particle.style.setProperty("--lane", (12 + index * 29 % 76) + "%");
      particle.style.setProperty("--phase", -(index * .29) + "s");
      particle.style.setProperty("--pace", .72 + index % 5 * .13);
      field.append(particle);
      return particle;
    });
    return load => {
      field.style.setProperty("--cycle", (3.5 - load * .028) + "s");
      const active = Math.ceil(load * particles.length / 100);
      particles.forEach((particle, index) => particle.classList.toggle("active", index < active));
    };
  }

  function traceActivity(board, id, routes, minimum = 0) {
    const svg = byId(id);
    svg.setAttribute("viewBox", board.viewBox);
    const tracks = routes.map((route, index) => {
      return ["track", "pulse"].map(name => {
        const path = document.createElementNS(svgNamespace, "path");
        path.setAttribute("d", route);
        path.setAttribute("pathLength", "100");
        path.setAttribute("class", name);
        path.style.setProperty("--delay", -(index * .23) + "s");
        svg.append(path);
        return path;
      });
    });
    return load => {
      if (load > 0) pulseTiming(board.element, 3.4 - load * .028);
      board.element.style.setProperty("--glow", load / 100);
      const active = load ? Math.max(minimum, Math.ceil(load * tracks.length / 100)) : 0;
      tracks.forEach((pair, index) => {
        pair.forEach(path => path.classList.toggle("active", index < active));
      });
    };
  }

  const vram = [
    ["vram-top", [[639, 121], [804, 121], [970, 121], [1136, 121]]],
    ["vram-bottom", [[640, 597], [804, 597], [971, 597], [1136, 596]]],
  ].flatMap(([id, positions]) =>
    cells(id, positions.length, (cell, index) => gpuScene.place(cell, [...positions[index], 134, 105]))
  );
  for (const [id, rect] of [["ram-first", [379, 601, 47, 332]], ["ram-second", [641, 601, 46, 332]]]) {
    ramScene.place(byId(id).parentElement, rect);
  }
  ramScene.place(byId("ram-contact-first"), [316, 555, 13, 410]);
  ramScene.place(byId("ram-contact-second"), [576, 555, 13, 410]);
  gpuScene.place(byId("gpu-electrons"), [817, 305, 263, 219]);
  gpuScene.place(byId("pcie-contact"), [311, 767, 596, 34]);

  const ram = ["ram-first", "ram-second"].map(id => cells(id, 10));
  const ramElectrons = ["ram-electrons-first", "ram-electrons-second"].map(id => electronField(id, 10));
  const sparkSeeds = [
    [14, 20, 4, -4, 2.2, .78, -.11], [32, 16, -3, 4, 2.6, .95, -.46],
    [52, 22, 4, 3, 2.0, 1.09, -.83], [74, 18, -4, -3, 2.5, .86, -1.19],
    [20, 44, 5, -3, 2.7, 1.16, -.29], [42, 40, -4, -4, 2.3, .74, -.67],
    [64, 46, 3, 5, 2.8, 1.02, -1.05], [82, 42, -5, 3, 2.0, .91, -1.36],
    [16, 70, 4, -5, 2.4, .83, -.19], [36, 66, -3, -4, 2.7, 1.12, -.59],
    [56, 74, 4, -3, 2.1, .79, -.96], [78, 68, -4, -4, 2.6, 1.05, -1.28],
    [26, 32, 3, 4, 2.0, .88, -.38], [60, 28, -3, 5, 2.4, .98, -.74],
    [46, 56, 5, -2, 2.5, .76, -1.12], [70, 58, -4, 3, 2.1, 1.18, -1.49],
    [24, 82, 3, -3, 2.2, .92, -.52], [68, 80, -3, -3, 2.3, .84, -.91],
  ];
  function sparkField(id) {
    const container = byId(id);
    if (!container) return () => {};
    const items = sparkSeeds.map(([sx, sy, dx, dy, sz, sf, sp]) => {
      const dot = document.createElement("i");
      dot.style.setProperty("--sx", sx + "%");
      dot.style.setProperty("--sy", sy + "%");
      dot.style.setProperty("--dx", dx + "px");
      dot.style.setProperty("--dy", dy + "px");
      dot.style.setProperty("--sz", sz + "px");
      dot.style.setProperty("--sf", String(sf));
      dot.style.setProperty("--sp", sp + "s");
      container.append(dot);
      return dot;
    });
    return load => {
      const pct = clamp(load);
      const active = pct <= 1 ? 0 : Math.min(items.length, Math.max(2, Math.ceil(Math.sqrt(pct / 100) * items.length)));
      const period = Math.max(.52, 2.3 - (pct / 100) * 1.72);
      container.style.setProperty("--spark-period", period.toFixed(2) + "s");
      items.forEach((dot, idx) => dot.classList.toggle("active", idx < active));
    };
  }
  const cpuSparkField = sparkField("cpu-sparks");
  const gpuSparkField = sparkField("gpu-sparks");
  const igpuGrid = byId("igpu-electrons");
  for (let index = 0; index < 12; index++) {
    const block = document.createElement("span");
    block.style.setProperty("--igpu-phase", -(index * .27) + "s");
    igpuGrid.append(block);
  }

  const gpuDie = traceActivity({ ...gpuScene, viewBox: "0 0 130 116" }, "gpu-die-traces", [
    "M32 0 V27 L47 42 V57",
    "M95 116 V91 L82 78 V59",
    "M0 72 H29 L46 55 H69",
    "M130 42 H106 L91 57 H67",
    "M64 0 V32 L76 44 V66",
    "M48 116 V89 L62 75 V56",
    "M0 33 H20 L37 50 H57",
    "M130 83 H108 L91 66 H64",
    "M98 0 V21 L111 34 H130",
    "M23 116 V92 L9 78 H0",
    "M0 55 H17 L26 64 H49",
    "M130 61 H110 L100 51 H79",
    "M77 116 V96 L66 85 V74",
    "M50 0 V19 L60 29 V43",
    "M0 96 H28 L38 86 H52",
    "M130 19 H116 L103 32",
  ], 4);

  const gpuTraces = traceActivity(gpuScene, "gpu-traces", [
    "M811 246 V235 L782 208",
    "M1015 595 V583 L1030 572",
    "M759 356 H704 L645 299 H583",
    "M1300 326 H1231 L1174 383 H1138",
    "M1043 244 V231",
    "M852 579 V592",
    "M787 244 L739 233",
    "M1191 595 L1151 572 H1129",
    "M1122 248 L1153 230",
    "M753 595 L757 576 H783",
    "M760 488 H710 L644 551 H605",
    "M1278 557 H1229 L1187 514 H1138",
  ], 2);

  const cpuTraces = traceActivity(cpuScene, "cpu-traces", [
    "M119 374 H94 L61 340 H0",
    "M301 94 L247 43 H187",
    "M115 682 H78 L42 719 H0",
    "M376 926 V955 L320 1011 V1030",
    "M448 95 V61 L416 29 V0",
    "M114 523 H85 L54 492 H0",
  ]);
  function fill(cells, usage, shared = 0) {
    const count = cells.length * clamp(usage) / 100;
    const sharedCount = cells.length * Math.min(clamp(usage), clamp(shared)) / 100;
    cells.forEach((cell, index) => {
      const fraction = Math.min(1, Math.max(0, count - index));
      const sharedFraction = Math.min(fraction, Math.max(0, sharedCount - index));
      cell.style.setProperty("--fill", fraction * 100 + "%");
      cell.style.setProperty("--shared-fill", (fraction > 0 ? 100 * sharedFraction / fraction : 0) + "%");
      cell.parentElement.classList.toggle("lit", fraction > 0);
    });
  }

  return {
    pulseTiming,
    gpu(usage, memory) {
      const load = clamp(usage);
      const activity = 10 * Math.sqrt(load);
      gpuDie(activity);
      gpuTraces(activity);
      gpuSparkField(load);
      fill(vram, memory);
    },
    ram(usage, shared) {
      ram.forEach(row => fill(row, usage, shared));
      ramElectrons.forEach(animate => animate(clamp(usage)));
    },
    igpu(usage) {
      const activity = 10 * Math.sqrt(clamp(usage));
      igpuGrid.style.setProperty("--igpu-glow", activity / 100);
      igpuGrid.style.setProperty("--igpu-speed", (3.4 - activity * .027) + "s");
      igpuGrid.classList.toggle("active", activity > 0);
    },
    cpu(usage) {
      const load = clamp(usage);
      cpuTraces(load);
      cpuSparkField(load);
    },
    pause(paused) {
      byId("dashboard").classList.toggle("paused", paused);
    },
  };
})();
