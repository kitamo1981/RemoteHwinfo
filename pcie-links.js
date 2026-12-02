"use strict";

const pcieLinks = (() => {
  const svg = document.getElementById("pcie-links");
  const cpu = document.getElementById("cpu-board");
  const cpuFrame = document.getElementById("apu-hardware");
  const gpuFrame = document.getElementById("gpu-hardware");
  const connector = document.getElementById("pcie-contact");
  let pending = 0;

  // Separate pairs keep the two directions distinguishable through the same socket.
  const paths = Array.from({ length: 4 }, (_, index) => {
    const group = document.createElementNS("http://www.w3.org/2000/svg", "g");
    group.setAttribute("class", "apu-circuit pcie-circuit " + (index < 2 ? "pcie-to-gpu" : "pcie-to-cpu"));
    group.style.setProperty("--circuit-phase", -(index * .37) + "s");
    const rail = document.createElementNS("http://www.w3.org/2000/svg", "path");
    rail.setAttribute("class", "apu-rail");
    const pulse = document.createElementNS("http://www.w3.org/2000/svg", "path");
    pulse.setAttribute("class", "apu-pulse");
    pulse.setAttribute("pathLength", "100");
    group.append(rail, pulse);
    svg.append(group);
    return { group, rail, pulse };
  });

  function draw() {
    pending = 0;
    if (svg.hasAttribute("hidden")) return;
    const frame = svg.getBoundingClientRect();
    const origin = cpu.getBoundingClientRect();
    const from = cpuFrame.getBoundingClientRect();
    const to = gpuFrame.getBoundingClientRect();
    const pin = connector.getBoundingClientRect();
    if (!frame.width || !origin.width || !pin.width) return;
    svg.setAttribute("viewBox", `0 0 ${frame.width} ${frame.height}`);
    const adjacent = to.left >= from.right && Math.abs(from.top - to.top) < 12;
    paths.forEach(({ rail, pulse }, index) => {
      const start = [origin.left + origin.width * .91, origin.top + origin.height * (.44 + index * .029)];
      const target = [pin.left + pin.width * (.12 + index * .14), pin.top + pin.height * .57];
      const edge = (from.right + to.left) / 2 + index * 2.4;
      const lane = target[1] + 8 + index * 3;
      let points;
      if (adjacent) {
        points = [start, [edge - 10, start[1]], [edge, start[1] + 10],
          [edge, lane - 13], [edge + 13, lane], [target[0] - 8, lane], target];
      } else {
        const side = frame.right - 5 - index * 2.2;
        points = [start, [side - 9, start[1]], [side, start[1] + 9],
          [side, lane - 9], [side - 9, lane], [target[0] + 8, lane], target];
      }
      if (index >= 2) points.reverse();
      const path = "M" + points.map(([x, y]) => `${(x - frame.left).toFixed(1)} ${(y - frame.top).toFixed(1)}`).join(" L");
      rail.setAttribute("d", path);
      pulse.setAttribute("d", path);
    });
  }

  function schedule() {
    if (!pending) pending = requestAnimationFrame(draw);
  }

  const observer = new ResizeObserver(schedule);
  for (const element of [svg, cpu, cpuFrame, gpuFrame, connector]) observer.observe(element);

  return {
    update(gpu) {
      const shown = Boolean(gpu);
      const wasHidden = svg.hasAttribute("hidden");
      svg.toggleAttribute("hidden", !shown);
      if (!shown) return;
      if (wasHidden || !svg.hasAttribute("viewBox")) schedule();
      paths.forEach(({ group }, index) => {
        const rate = index < 2 ? gpu.pcie_rx : gpu.pcie_tx;
        const level = Number.isFinite(rate)
          ? Math.min(1, Math.log10(1 + Math.max(0, rate) / 4096) / 6)
          : Math.sqrt(Math.min(100, Math.max(0, gpu.usage ?? 0)) / 100);
        group.classList.toggle("active", level > 0);
        if (level > 0) hardware.pulseTiming(group, 3.6 - level * 2.8);
      });
    },
  };
})();
