"use strict";

const apuLinks = (() => {
  const namespace = "http://www.w3.org/2000/svg";
  const byId = id => document.getElementById(id);
  const metrics = byId("metrics");
  const overlay = byId("apu-links");
  const cpuFrame = byId("cpu-board");
  const ramFrame = byId("ram-hardware");
  const gpuFrame = byId("gpu-hardware");
  const ssdFrame = byId("storage-hardware");
  const ssd = ssdFrame.querySelector(".storage-board");
  const contacts = ["ram-contact-first", "ram-contact-second"].map(byId);
  let frameRequest = 0;
  let combined = false;

  // Anchor points hand-mapped to the copper artwork in apu-board.png (1774 × 887).
  const memoryTraces = [
    { from: 330, to: 270, bend: 1310, contact: 0, pin: .25 },
    { from: 340, to: 280, bend: 1314, contact: 0, pin: .275 },
    { from: 349, to: 289, bend: 1318, contact: 0, pin: .30 },
    { from: 359, to: 298, bend: 1322, contact: 0, pin: .325 },
    { from: 416, to: 433, bend: 1587, contact: 1, pin: .49 },
    { from: 427, to: 443, bend: 1580, contact: 1, pin: .525 },
    { from: 437, to: 454, bend: 1574, contact: 1, pin: .56 },
    { from: 526, to: 586, bend: 1321, contact: 0, pin: .70 },
    { from: 536, to: 597, bend: 1317, contact: 1, pin: .735 },
  ];
  const diskTraces = [{ from: 721, to: 762, bend: 1222 }, { from: 732, to: 773, bend: 1217 }];

  function makeCircuit(kind, phase) {
    const group = document.createElementNS(namespace, "g");
    group.setAttribute("class", "apu-circuit " + kind);
    group.style.setProperty("--circuit-phase", phase + "s");
    const rail = document.createElementNS(namespace, "path");
    rail.setAttribute("class", "apu-rail");
    const pulse = document.createElementNS(namespace, "path");
    pulse.setAttribute("class", "apu-pulse");
    pulse.setAttribute("pathLength", "100");
    group.append(rail, pulse);
    const spark = kind === "memory" ? document.createElementNS(namespace, "circle") : null;
    if (spark) {
      spark.setAttribute("class", "apu-contact-spark");
      spark.setAttribute("r", "2");
      group.append(spark);
    }
    overlay.append(group);
    return { group, rail, pulse, spark };
  }
  const memory = memoryTraces.map((_, index) => makeCircuit("memory", -index * .29));
  const read = makeCircuit("drive-read", -.35);
  const write = makeCircuit("drive-write", -.81);

  function pathData(points) {
    return "M" + points.map(([x, y]) => `${x.toFixed(1)} ${y.toFixed(1)}`).join(" L");
  }

  function setPath(circuit, board, extension, reverse = false, contact) {
    const points = [...board, ...extension];
    circuit.rail.setAttribute("d", pathData([board.at(-1), ...extension]));
    circuit.pulse.setAttribute("d", pathData(reverse ? points.reverse() : points));
    if (contact && circuit.spark) {
      circuit.spark.setAttribute("cx", contact[0]);
      circuit.spark.setAttribute("cy", contact[1]);
      const length = points.slice(1).reduce((sum, [x, y], index) =>
        sum + Math.hypot(x - points[index][0], y - points[index][1]), 0);
      const end = points.at(-1);
      const remainder = Math.hypot(end[0] - contact[0], end[1] - contact[1]);
      // The leading edge travels 110 normalized units during one animation cycle.
      circuit.spark.style.setProperty("--contact-delay", (1 - remainder / length) / 1.1 - .86);
    }
  }

  function drawDesktop(frame, source, ram, disk, drive, rect) {
    const graphics = rect(gpuFrame);
    const trackTop = Math.min(source.y, ram.y, disk.y, graphics.w ? graphics.y : source.y);
    const spacing = Math.min(2.2, source.h * .06 / (memory.length + 2));
    const folded = target => target.x <= source.right || Math.abs(target.y - source.y) >= 12;

    function upperRoute(target, approach, index) {
      const lane = trackTop + 1 + spacing * index;
      const start = [source.x + source.w * (.30 + index * .032), source.y + source.h * .085];
      const points = [start, [start[0], lane + 4], [start[0] + 4, lane]];
      if (!folded(target)) return [...points, [approach - 5, lane], [approach, lane + 5]];
      // When cards wrap, use the outer gutter and re-enter along the target PCB's top.
      const gutter = frame.width - 3 - index * .85;
      const entry = target.y + 3 + spacing * index;
      return [...points, [gutter - 4, lane], [gutter, lane + 4],
        [gutter, entry - 4], [gutter - 4, entry], [approach + 5, entry], [approach, entry + 5]];
    }

    memory.forEach((circuit, index) => {
      const trace = memoryTraces[index];
      const contact = rect(contacts[trace.contact]);
      const pin = [contact.x + contact.w * .5, contact.y + contact.h * trace.pin];
      const approach = pin[0] - 4 - (index % 4) * 2.5;
      const [start, ...route] = upperRoute(ram, approach, index + 2);
      setPath(circuit, [start], [...route, [approach, pin[1] - 5], pin,
        [pin[0] + 9, pin[1] + 2]], false, pin);
    });

    for (const [index, circuit] of [write, read].entries()) {
      const pin = [drive.x + drive.w * (.54 + index * .07), drive.y + drive.h * .944];
      const approach = drive.x - 8 - index * 3;
      const [start, ...route] = upperRoute(disk, approach, index);
      setPath(circuit, [start], [...route, [approach, pin[1] - 9],
        [approach + 9, pin[1]], pin], index === 1);
    }
  }

  function draw() {
    frameRequest = 0;
    if (overlay.hasAttribute("hidden")) return;
    const frame = overlay.getBoundingClientRect();
    if (!frame.width || !frame.height) return;
    const rect = element => {
      const bound = element.getBoundingClientRect();
      return { x: bound.left - frame.left, y: bound.top - frame.top, w: bound.width, h: bound.height,
        right: bound.right - frame.left, bottom: bound.bottom - frame.top };
    };
    overlay.setAttribute("viewBox", `0 0 ${frame.width} ${frame.height}`);
    const source = rect(cpuFrame);
    const ram = rect(ramFrame);
    const disk = rect(ssdFrame);
    const drive = rect(ssd);
    if (!source.h || !ram.h || !disk.h || !drive.w) return;
    if (!combined) {
      drawDesktop(frame, source, ram, disk, drive, rect);
      return;
    }
    const sameRow = target => target.x > source.right + 4 && Math.abs(target.y - source.y) < 12;
    const pixel = ([x, y]) => [source.x + source.w * x / 1774, source.y + source.h * y / 887];
    const boardPath = ({from, to, bend}, start, run = Math.abs(to - from)) =>
      [[start, from], [bend, from], [bend + run, to], [1774, to]].map(pixel);

    memory.forEach((circuit, index) => {
      const trace = memoryTraces[index];
      const board = boardPath(trace, 1204, index >= 4 && index <= 6 ? 11 : undefined);
      const [edgeX, edgeY] = board.at(-1);
      const target = rect(contacts[trace.contact]);
      const pin = [target.x + target.w * .5, target.y + target.h * trace.pin];
      const end = [pin[0] + 12, pin[1] + (index % 2 ? -3 : 3)];
      let extension;
      if (sameRow(ram)) {
        const via = trace.contact ? ram.bottom - 34 + (index % 4) * 3 : pin[1];
        extension = [[edgeX + 6, edgeY], [edgeX + 21, via], [pin[0] - 11, via]];
        if (via !== pin[1]) extension.push([pin[0] - 11, pin[1] + 7], [pin[0] - 4, pin[1]]);
      } else {
        const gutter = frame.width - 4 - index * .85;
        const via = ram.y + 7 + index * 2.4;
        extension = [[gutter, edgeY], [gutter, via],
          [pin[0] - 11 - (index % 4) * 2, via], [pin[0] - 8, pin[1] - 6]];
      }
      setPath(circuit, board, [...extension, pin, end], false, pin);
    });

    for (const [index, circuit] of [write, read].entries()) {
      const board = boardPath(diskTraces[index], 1206);
      const [edgeX, edgeY] = board.at(-1);
      const pin = [drive.x + drive.w * (.55 + index * .055), drive.y + drive.h * .944];
      const lane = Math.min(sameRow(disk) ? source.bottom : disk.bottom, disk.bottom) - 7 - index * 5;
      const extension = sameRow(disk)
        ? [[edgeX + 7, edgeY], [edgeX + 16, lane], [pin[0] - 9, lane], pin]
        : [[frame.width - 13 - index * 3, edgeY], [frame.width - 13 - index * 3, lane], [pin[0] + 9, lane], pin];
      setPath(circuit, board, extension, index === 1);
    }
  }

  function schedule() {
    if (!frameRequest) frameRequest = requestAnimationFrame(draw);
  }

  function activate(circuit, amount) {
    circuit.group.classList.toggle("active", amount > 0);
    if (amount > 0) hardware.pulseTiming(circuit.group, 3.4 - amount * 2.65);
  }

  const observer = new ResizeObserver(schedule);
  for (const element of [metrics, cpuFrame, gpuFrame, ramFrame, ssdFrame, ssd, ...contacts]) observer.observe(element);

  return {
    update(igpu, drives, cpuLoad) {
      const shown = Boolean(igpu) || Number.isFinite(cpuLoad);
      const wasHidden = overlay.hasAttribute("hidden");
      overlay.toggleAttribute("hidden", !shown);
      if (!shown) return;
      if (wasHidden || combined !== Boolean(igpu) || !overlay.hasAttribute("viewBox")) schedule();
      combined = Boolean(igpu);
      const load = Math.sqrt(Math.min(100, Math.max(0, (combined ? igpu.usage : cpuLoad) ?? 0)) / 100);
      memory.forEach(circuit => activate(circuit, load));
      const diskLoad = index => Math.min(1, Math.log10(1 + drives.reduce(
        (sum, drive) => sum + Math.max(0, drive.rates?.[index] ?? 0), 0) / 4096) / 5);
      activate(read, diskLoad(0));
      activate(write, diskLoad(1));
    },
  };
})();
