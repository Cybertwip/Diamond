"use strict";
(() => {
  const $ = id => document.getElementById(id);
  const cpus = $("cpus"), ram = $("ram"), status = $("status");
  const android = window.RAM64Android;
  const apple = window.webkit?.messageHandlers?.discover;
  const workerURL = URL.createObjectURL(new Blob([$("kernel").textContent], {type:"text/javascript"}));
  const available = window.ram64Capacity?.cpus || android?.cpus() || navigator.hardwareConcurrency || 1;
  const memory = window.ram64Capacity?.mib || android?.memoryMiB() || (navigator.deviceMemory || 4)*1024;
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

  // Native hosts own the LAN connection, worker threads and the rolling
  // counters. Rendering a frame is never a prerequisite for serving a job.
  const bridge = window.webkit?.messageHandlers?.worker;
  const service = android?.configure ? android : null;
  const desktop = !android && !apple && window.location?.hostname === "127.0.0.1";
  if (service || bridge || desktop) {
    const control = $("background"), note = $("backgroundNote");
    let stream, pending, paused = false, error = false;
    const settings = () => ({cpus:+cpus.value,mib:+ram.value});
    window.ram64ServiceError = () => {error = true;show("Could not start sharing");};
    window.ram64Snapshot = (state, option = "", detail = "") => {
      if (document.hidden) return;
      const {running, peer} = state;
      paused = !running;
      show(error ? "Could not start sharing" : !running ? "Sharing stopped" :
           peer ? "Connected to Conquest" : "Searching for Conquest", peer);
      total = state.total;
      for (let i=0;i<61;++i) samples[i] = state.samples[i];
      draw();
      control.hidden = !service && !option && !desktop;
      control.textContent = desktop ? "Quit RAM64" : service ? running ? "Stop sharing" : "Start sharing" : option;
      control.disabled = !!option && !peer && option.startsWith("Start");
      note.textContent = desktop ? "Closing the window keeps sharing active." : service ? running ? "Sharing continues with the screen locked." : "" : detail;
    };
    async function subscribe() {
      stream?.abort();
      const request = stream = new AbortController();
      try {
        const r = await fetch("/worker?"+new URLSearchParams(settings()),
          {headers:{"X-RAM64":"1"},signal:request.signal,cache:"no-store"});
        if (!r.ok) throw new Error();
        const reader=r.body.getReader(), decoder = new TextDecoder();
        let text="";
        while(!request.signal.aborted){
          const {done,value}=await reader.read();
          if(done) break;
          const lines=(text+decoder.decode(value,{stream:true})).split("\n");
          text=lines.pop();
          if(lines.length) window.ram64Snapshot(JSON.parse(lines.at(-1)));
        }
      } catch {}
      if (request.signal.aborted) return;
      show("Reconnecting");
      pending=setTimeout(subscribe,2000);
    }
    function configure() {
      error=false;
      const {cpus,mib}=settings();
      if(service) service.configure(cpus,mib);
      if(bridge) bridge.postMessage({cpus,mib});
      if(desktop) subscribe();
    }
    control.onclick=async ()=>{
      if(desktop) {
        clearTimeout(pending);
        stream?.abort();
        try {
          await fetch("/quit",{method:"POST",headers:{"X-RAM64":"1"}});
          show("Sharing stopped");
          control.hidden=true;
          note.textContent="You can close this window.";
          cpus.disabled=ram.disabled=true;
          window.close();
        } catch {show("Worker disconnected");}
        return;
      }
      if(service) {
        if(paused) configure();
        else service.configure(0,0);
      } else if(bridge) bridge.postMessage({background:true});
    };
    for(const input of [cpus,ram]){
      input.oninput=limits;
      input.onchange=()=>{
        limits();
        try {localStorage.setItem("ram64.limits",JSON.stringify(settings()));} catch {}
        clearTimeout(pending);
        if(!paused) pending=setTimeout(configure,250);
      };
    }
    if(service) {
      const refresh=()=>{if(!document.hidden)window.ram64Snapshot(JSON.parse(service.snapshot()));};
      setInterval(refresh,1000);
      document.addEventListener("visibilitychange",refresh);
    }
    window.addEventListener("pagehide",()=>{clearTimeout(pending);stream?.abort();});
    window.addEventListener("pageshow",ev=>{if(ev.persisted&&desktop)subscribe();});
    configure();
    return;
  }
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
