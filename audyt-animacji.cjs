const assert = require("node:assert/strict");
const vm = require("node:vm");
const fs = require("node:fs");
const path = require("node:path");
const { performance } = require("node:perf_hooks");

async function run(dir, profile, showTable) {
  let counts = {};
  let requests = 0;
  const elements = new Map(), frames = [], observers = [], listeners = {}, timers = new Map();
  function count(key) { counts[key] = (counts[key] ?? 0) + 1; }
  class Element {
    constructor(tag = "", isFragment = false) {
      this.tag = tag; this.isFragment = isFragment; this.children = []; this.attributes = new Map();
      this.dataset = {}; this.value = ""; this.style = { setProperty() { count("cssWrites"); } };
      this.classes = new Set();
      this.classList = { toggle: (k, on) => { if (on) this.classes.add(k); else this.classes.delete(k); } };
    }
    get textContent() { return this.text ?? ""; }
    set textContent(value) { this.text = String(value); count("textWrites"); }
    get hidden() { return this.hasAttribute("hidden"); }
    set hidden(value) { this.toggleAttribute("hidden", value); }
    get width() { return this.w ?? 300; }
    set width(v) { this.w = v; count("canvasResets"); }
    get height() { return this.h ?? 150; }
    set height(v) { this.h = v; count("canvasResets"); }
    setAttribute(k,v) { this.attributes.set(k,String(v)); }
    hasAttribute(k) { return this.attributes.has(k); }
    toggleAttribute(k,on) { if (on) this.attributes.set(k,""); else this.attributes.delete(k); }
    append(...items) { for (const item of items) this.insertBefore(item, null); }
    insertBefore(item, before) {
      if (item.isFragment) { for (const child of [...item.children]) this.insertBefore(child,before); return; }
      item.remove();
      const at = before ? this.children.indexOf(before) : this.children.length;
      this.children.splice(at, 0, item);
      item.parentElement = this;
      count("insertions");
      if (this.tag === "processes") count("processMoves");
    }
    remove() {
      if (!this.parentElement) return;
      const a = this.parentElement.children, at = a.indexOf(this);
      if (at >= 0) a.splice(at, 1);
      this.parentElement = null;
    }
    replaceChildren(...items) { for (const child of [...this.children]) child.remove(); this.append(...items); }
    insertCell() { const n = new Element("td"); count("td"); this.append(n); return n; }
    addEventListener(type, cb) { (this.listeners ??= {})[type] = cb; }
    querySelector() { return element("storage-board"); }
    focus() {}
    getBoundingClientRect() { return this.hidden ? {width:0,height:0} : {left:0,top:0,right:420,bottom:120,width:420,height:120}; }
    getContext() {
      return { clearRect(){ count("canvasDraws"); }, scale(){ count("canvasDraws"); }, setTransform(){},
        beginPath(){}, moveTo(){}, lineTo(){}, stroke(){}, arc(){}, fill(){} };
    }
  }
  function element(id) {
    if (!elements.has(id)) elements.set(id, new Element(id));
    return elements.get(id);
  }
  element("storage-chips").parentElement = element("storage-board");
  for (const id of ["ram-first","ram-second"]) element(id).parentElement = element(id+"-parent");
  const document = { documentElement: element("html"), visibilityState: "visible", hidden: false,
    getElementById: element, querySelectorAll: selector => selector === ".hardware" ?
      ["apu-hardware","gpu-hardware","ram-hardware","storage-hardware"].map(element) : [],
    createElement: tag => { count(tag); return new Element(tag); }, createElementNS: (_, tag) => new Element(tag),
    createDocumentFragment: () => new Element("",true),
    addEventListener: (type, cb) => { listeners[type] = cb; } };
  let id = 0;
  const window = { devicePixelRatio: 1.5, location: { hostname: "127.0.0.1" }, addEventListener(){},
    setTimeout(cb) { timers.set(++id, cb); return id; }, clearTimeout(timer) { timers.delete(timer); } };
  const ctx = vm.createContext({document,window, Option: class extends Element {},
    ResizeObserver: class { observe(){} },
    IntersectionObserver: class {
      constructor(cb) { this.cb = cb; this.targets = []; observers.push(this); }
      observe(el) { this.targets.push(el); }
    },
    requestAnimationFrame: cb => { frames.push(cb); return frames.length; },
    AbortSignal, fetch: async () => { requests++; return {status: 503}; }, console });
  window.IntersectionObserver = ctx.IntersectionObserver;
  for (const src of ["hardware.js","storage.js","apu-links.js","pcie-links.js","app.js"]) {
    vm.runInContext(fs.readFileSync(path.join(dir, src),"utf8"),ctx);
  }
  for (const entry of observers) entry.cb(entry.targets.map(target => ({
    target, isIntersecting: showTable || !["process-card","download-chart","upload-chart"].includes(target.tag),
  })));
  const render = vm.runInContext("render",ctx);
  const fixture = Array.from({length: 210}, (_, n) => ({
    host:"Stan PC", uptime:90000 + n*2, sampled_at:(n+1)*2000, cpu:4+n%74, cpu_model:profile,
    cpu_temperature:67, cores:Array.from({length:16}, (_,i)=> (i*13+n)%100),
    physical_cores:Array.from({length:8},(_,i)=>(i*23+n)%100),
    core_threads:Array.from({length:8},(_,i)=>[i*2,i*2+1]),
    ram:{total:68719476736, used:19327352832+n*32768, percent:31+n%20/10},
    igpu:profile==="APU" ? {usage:10+n%55, shared_bytes:800000000, processes:{105:8,102:2}} : null,
    gpus:profile==="dGPU" ? [{name:"RTX 5070 Ti",usage:9+n%89,used:8200+n,total:16384,temperature:52,pcie_rx:19030000+n*18004,pcie_tx:260000+n*700}] : [],
    gpu_processes: {gpu:{104:18,103:6}, vram:{104:2000000000,105:660000000}},
    network:[1300000+n*14000,98000+n*1100], interface:"LAN",
    volumes:[{name:"C:",used:13000000000+n*200,total:1000000000000}],
    disk_day:"2026-12-02",
    drives:Array.from({length:3},(_,i)=>({name:"PhysicalDrive"+i,model:"NVMe "+i,
      rates:[180000+i*n*910,82000000/(i+1)+n*5000],daily:[6300000000+n*20000,23000000000+n*500000],
      hourly_write:900000000+n*180000,
      totals:[13000000000+n*20000,43000000000+n*500000]})),
    processes:Array.from({length:400},(_,i)=>({pid:100+i,name:"proces-"+i+".exe",
      cpu:i<45 ? ((i*11 + n*3)%99)/20 : 0, ram:20000000+i*470000+(i<45?n*4900:0), write:i<6 ? n*21038+i*94121 : 0})),
  }));
  function tick(sample) { render(sample); while (frames.length) frames.shift()(); }
  for (const sample of fixture.slice(0,30)) tick(sample);
  counts = {};
  const elapsed = [];
  for (let i=30;i<fixture.length;i+=30) {
    const start = performance.now();
    for (const sample of fixture.slice(i,i+30)) tick(sample);
    elapsed.push((performance.now()-start)/30);
  }
  const median = elapsed.sort((a,b)=>a-b)[Math.floor(elapsed.length/2)];
  const results = { profile, table:showTable?"visible":"out", ms:+median.toFixed(3),
    rowNodes:(counts.tr??0)+(counts.td??0), processMoves:counts.processMoves??0, canvasResets:counts.canvasResets??0, canvasDraws:counts.canvasDraws??0,
    finalRows:element("processes").children.length, topCPU:element("top-cpu").children[0].children[0].textContent,
  };
  if (observers.length) {
    assert.equal(results.finalRows, showTable ? 400 : 0);
    const all = observers[0];
    const card = element("process-card");
    all.cb([{target:card,isIntersecting:true}]);
    assert.equal(element("processes").children.length, 400);
    assert.equal(element("processes").children[0].children[1].textContent, "105");
    element("filter").value = "proces-123.exe";
    element("filter").listeners.input();
    assert.equal(element("processes").children.length, 1);
    assert.equal(element("processes").children[0].children[1].textContent, "223");
    element("filter").value = "no matching process";
    element("filter").listeners.input();
    assert.equal(element("processes").children[0].children[0].textContent, "Brak pasujących procesów.");
    const hardware = all.targets.filter(target => target.tag.endsWith("-hardware"));
    all.cb(hardware.map(target => ({target,isIntersecting:false})));
    assert.ok(hardware.every(target => target.classes.has("offscreen")));
    assert.ok(element("apu-links").classes.has("offscreen") && element("pcie-links").classes.has("offscreen"));
    all.cb([{target:element("apu-hardware"),isIntersecting:true}]);
    assert.ok(!element("apu-links").classes.has("offscreen") && !element("pcie-links").classes.has("offscreen"));
    if (profile === "APU") assert.equal(element("apu-links").hidden, false);
    assert.equal(element("pcie-links").hidden, profile !== "dGPU");
    if (requests === 0) {
      await vm.runInContext('token = "test"; poll(++generation)',ctx);
    } else {
      await new Promise(setImmediate);
    }
    assert.equal(timers.size, 1);
    document.hidden = true;
    listeners.visibilitychange();
    assert.equal(timers.size, 0);
    assert.ok(document.documentElement.classes.has("background-tab"));
    const previousRequests = requests;
    await vm.runInContext('poll(generation)',ctx);
    assert.equal(requests, previousRequests);
    document.hidden = false;
    listeners.visibilitychange();
    await new Promise(setImmediate);
    assert.equal(requests, previousRequests + 1);
    assert.equal(timers.size, 1);
    assert.ok(!document.documentElement.classes.has("background-tab"));
  }
  return results;
}
(async () => {
  for (const dir of process.argv.slice(2)) {
    for (const profile of ["APU","dGPU"]) {
      for (const table of [false,true]) console.log(dir, JSON.stringify(await run(dir,profile,table)));
    }
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
