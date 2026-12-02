"use strict";

const storage = (() => {
  const svgNamespace = "http://www.w3.org/2000/svg";
  const bay = document.getElementById("storage-chips");
  const bus = document.getElementById("storage-bus");
  const board = bay.parentElement;
  const summary = ["storage-read", "storage-write"].map(id => document.getElementById(id));
  const note = document.getElementById("storage-note");
  let chips = new Map();
  let routeFrame = 0;

  function drawRoutes() {
    routeFrame = 0;
    const frame = board.getBoundingClientRect();
    if (!frame.width || !frame.height) return;
    const rowsPerColumn = Math.max(1, Math.floor(frame.height * .65 / 24));
    const columns = chips.size > rowsPerColumn ? 2 : 1;
    bay.style.setProperty("--chip-columns", columns);
    bay.style.setProperty("--chip-rows", Math.max(1, Math.ceil(chips.size / columns)));
    bus.setAttribute("viewBox", `0 0 ${frame.width} ${frame.height}`);
    let index = 0;
    for (const { tile, rail, pulses } of chips.values()) {
      const tileRect = tile.getBoundingClientRect();
      const left = columns === 2 && index % 2 === 0;
      const side = left ? -1 : 1;
      const source = [left ? tileRect.left - frame.left + 1 : tileRect.right - frame.left - 1,
        (tileRect.top + tileRect.bottom) / 2 - frame.top];
      const pinX = frame.width * (.5 + side * (.03 + (index % 5) * .026));
      const pinY = frame.height * .944;
      for (const [direction, pulse] of pulses.entries()) {
        const lane = frame.width * (.5 + side * (.345 + (index % 4) * .02)) + side * direction * 1.5;
        const bend = Math.max(2, Math.min(7, Math.abs(lane - source[0])));
        const points = [
          source,
          [lane - side * bend, source[1]],
          [lane, source[1] + bend],
          [lane, frame.height * .862],
          [pinX + direction * 1.5, frame.height * .92],
          [pinX + direction * 1.5, pinY],
        ];
        // SVG pulses follow the point order. A write traverses the PCB in reverse.
        if (direction === 1) points.reverse();
        const path = "M" + points.map(([x, y]) => `${x.toFixed(1)} ${y.toFixed(1)}`).join(" L");
        pulse.setAttribute("d", path);
        if (direction === 0) rail.setAttribute("d", path);
      }
      index++;
    }
  }

  function scheduleRoutes() {
    if (!routeFrame) routeFrame = requestAnimationFrame(drawRoutes);
  }

  function makeChip() {
    const tile = document.createElement("span");
    tile.className = "storage-chip";
    tile.setAttribute("role", "img");
    const caption = document.createElement("span");
    tile.append(caption);
    const route = document.createElementNS(svgNamespace, "g");
    route.setAttribute("class", "storage-route");
    const rail = document.createElementNS(svgNamespace, "path");
    rail.setAttribute("class", "storage-rail");
    const pulses = ["read", "write"].map(direction => {
      const pulse = document.createElementNS(svgNamespace, "path");
      pulse.setAttribute("class", "storage-pulse " + direction);
      pulse.setAttribute("pathLength", "100");
      return pulse;
    });
    route.append(rail, ...pulses);
    return { tile, caption, route, rail, pulses };
  }

  const observer = new ResizeObserver(scheduleRoutes);
  observer.observe(board);
  observer.observe(bay);

  return {
    render(drives, formatSpeed) {
      const keys = [...chips.keys()];
      if (keys.length !== drives.length || drives.some((drive, index) => keys[index] !== drive.name)) {
        chips = new Map(drives.map(drive => [drive.name, chips.get(drive.name) ?? makeChip()]));
        bay.replaceChildren(...[...chips.values()].map(({ tile }) => tile));
        bus.replaceChildren(...[...chips.values()].map(({ route }) => route));
        scheduleRoutes();
      }

      const totals = [null, null];
      for (const [index, drive] of drives.entries()) {
        const { tile, caption, pulses } = chips.get(drive.name);
        const model = drive.model?.trim() || drive.label;
        caption.textContent = model;
        tile.title = [drive.label, drive.model, "Odczyt " + formatSpeed(drive.rates?.[0]),
          "Zapis " + formatSpeed(drive.rates?.[1])].filter(Boolean).join(" · ");
        tile.setAttribute("aria-label", tile.title);
        pulses.forEach((pulse, direction) => {
          const rate = drive.rates?.[direction];
          const active = Number.isFinite(rate) && rate > 0;
          pulse.classList.toggle("active", active);
          tile.classList.toggle(direction === 0 ? "reading" : "writing", active);
          if (Number.isFinite(rate)) totals[direction] = (totals[direction] ?? 0) + rate;
          if (!active) return;
          const pace = Math.min(1, Math.log10(1 + rate / 4096) / 5);
          hardware.pulseTiming(pulse, 2.9 - pace * 2.25);
          pulse.style.setProperty("--transfer-phase", -((index % 7) * .19 + direction * .32) + "s");
          pulse.style.setProperty("--pulse-gap", pace >= .7 ? "49" : "104");
        });
      }
      summary.forEach((element, direction) => { element.textContent = formatSpeed(totals[direction]); });
      note.textContent = drives.length ? "Każda kostka odpowiada jednemu dyskowi fizycznemu."
        : "Brak danych o dyskach.";
    },
  };
})();
