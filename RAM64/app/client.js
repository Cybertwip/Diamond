"use strict";
(() => {
  const $ = id => document.getElementById(id);
  const cpus = $("cpus"), ram = $("ram"), status = $("status");
  const android = window.RAM64Android;
  const apple = window.webkit?.messageHandlers?.discover;
  const workerURL = URL.createObjectURL(new Blob([$("kernel").textContent], {type:"text/javascript"}));
  const available = android?.cpus() || navigator.hardwareConcurrency || 1;
  const memory = android?.memoryMiB() || (navigator.deviceMemory || 4)*1024;
  cpus.max = Math.min(32, available);
  ram.max = Math.max(4*Number(cpus.max), Math.min(1024, Math.floor(memory/16)*4));
  let saved;
  try { saved = JSON.parse(localStorage.getItem("ram64.limits")); } catch {}
  cpus.value = saved?.cpus || Math.min(4,available);
  ram.value = saved?.mib || 64;
  function limits() {
    ram.min = 4*Number(cpus.value);
    for (const input of [cpus, ram]) {
      const fraction = input.max === input.min ? 1 : (input.value-input.min)/(input.max-input.min);
      input.style.setProperty("--fill", 100*fraction+"%");
    }
    $("cpuValue").textContent = cpus.value+" of "+cpus.max;
    $("ramValue").textContent = ram.value+" MiB";
    cpus.setAttribute("aria-valuetext", $("cpuValue").textContent+" CPUs");
    ram.setAttribute("aria-valuetext", $("ramValue").textContent);
  }
  limits();

  // Keep a rolling window of actual replies, including zeroes while idle.
  const samples = new Array(61).fill(0);
  let count = 0, total = 0, last = performance.now();
  function draw() {
    const rate = samples[60], top = Math.max(3, Math.ceil(Math.max(...samples)/3)*3);
    const path = samples.map((n,i) => (i ? "L" : "M")+i*10+","+ (150-150*n/top)).join("");
    $("line").setAttribute("d",path);
    $("area").setAttribute("d",path+"L600,150H0Z");
    $("dot").style.top = 100*(1-rate/top)+"%";
    $("peak").textContent = top;
    $("rate").textContent = rate.toLocaleString();
    $("total").textContent = total.toLocaleString();
  }
  draw();
  setInterval(() => {
    const now = performance.now(), seconds = (now-last)/1000;
    last = now;
    const ticks = Math.min(61, Math.max(1,Math.round(seconds)));
    const active = count || samples.some(Boolean);
    samples.copyWithin(0,ticks);
    samples.fill(0,61-ticks);
    samples[60] = Math.round(count/seconds);
    if (active) draw();
    count = 0;
  },1000);

  const queue = new Map();
  let generation = 1, session, endpoint, retry, scan, pendingRestart;
  function show(message, ip) {
    status.textContent = message;
    status.classList.toggle("live", !!ip);
    $("peer").textContent = ip || "Trusted LAN";
  }
  function connectNext() {
    if (session || pendingRestart || !queue.size) return;
    const [key, target] = queue.entries().next().value;
    queue.delete(key);
    endpoint = target;
    show("Connecting");
    const attempt = new Session(() => new Worker(workerURL), (state,reason) => {
      if (session !== attempt) return;
      if (state === "connected") {
        queue.clear();
        clearTimeout(scan);
        show("Connected to Conquest",target.ip);
        if (android) android.discover(0);
      } else if (state === "closed") {
        session = null;
        endpoint = null;
        show(reason || "Searching for Conquest");
        clearTimeout(retry);
        retry = setTimeout(() => {
          if (!session) {
            connectNext();
            if (!session) discover();
          }
        }, reason ? 5000 : 1000);
      }
    }, () => { count++; total++; });
    session = attempt;
    attempt.start(target.ip,target.port,Number(cpus.value),Number(ram.value));
  }
  window.ram64Found = (ip,port,id) => {
    if (id !== generation || session?.verified || !privateEndpoint(ip,port) || queue.size >= 32) return;
    if (endpoint?.ip === ip && endpoint.port === port) return;
    queue.set(ip+":"+port,{ip,port});
    connectNext();
  };
  window.ram64DiscoveryError = id => {
    if (id === generation && !session) show("Check LAN access");
  };
  async function discover() {
    if (session) return;
    clearTimeout(scan);
    const id = ++generation;
    scan = setTimeout(discover,android ? 15000 : 6000);
    try {
      if (android) android.discover(id);
      else if (apple) apple.postMessage(id);
      else if (location.hostname === "127.0.0.1") {
        const response = await fetch("/discover",{headers:{"X-RAM64":"1"},cache:"no-store"});
        for (const item of await response.json()) window.ram64Found(item.ip,item.port,id);
      } else {
        clearTimeout(scan);
        show("Open the native app");
      }
    } catch { window.ram64DiscoveryError(id); }
  }
  function apply() {
    limits();
    try { localStorage.setItem("ram64.limits",JSON.stringify({cpus:+cpus.value,mib:+ram.value})); } catch {}
    clearTimeout(pendingRestart);
    pendingRestart = setTimeout(() => {
      pendingRestart = null;
      const previous = session, target = endpoint;
      session = endpoint = null;
      previous?.stop();
      if (target) queue.set(target.ip+":"+target.port,target);
      connectNext();
      if (!session) discover();
    },350);
  }
  for (const input of [cpus,ram]) {
    input.oninput = limits;
    input.onchange = apply;
  }
  window.addEventListener("online",discover);
  document.addEventListener("visibilitychange",() => { if (!document.hidden) discover(); });
  discover();
})();
