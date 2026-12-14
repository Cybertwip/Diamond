"use strict";
const el = id => document.getElementById(id);
const labels = Object.fromEntries([...el("op").options].map(o => [o.value, o.text]));
const modes = {
  app: ["Local CPU", "This device runs the same RAM64 math kernels in a private 64 MiB WebAssembly pool."],
  connecting: ["Pairing…", "Waiting for the compute center to verify this worker."],
  searching: ["Connecting…", "Checking the Power Intelligence service on your LAN."],
  lan: ["LAN", "Sharing FP32 math with Power Intelligence. Leave LAN to stop automatic connections."],
  joined: ["Joined", "This device is sharing its private pool and CPU with the compute center. Leave to run personal calculations."],
  qemu: ["ARM simulation", "Each card is a separate QEMU instance running a bare-metal ARM image. Timing includes emulation. Spill files live on this computer."],
  native: ["Host simulation", "Three local processes run the C kernels on this computer. Spill files are temporary."],
  usb: ["USB serial", "Only ports that answer the RAM64 handshake appear here. An ordinary Diamond console or a download-mode connection cannot accept work."]
};
const styles = [
  ["#029977", "#def7ee", '<rect x="2" y="7" width="28" height="18" rx="4"/><rect x="9" y="10" width="14" height="12" rx="1"/><path d="M4 15h3m-1.5-1.5v3m20-1h.2m1.5-2h.2M5 20h1m20 0h1"/>'],
  ["#4379d0", "#e8f0ff", '<rect x="7" y="2.5" width="18" height="27" rx="3"/><path d="M8 24h16M15 26.7h2M14 5h4"/>'],
  ["#d5863f", "#fff0de", '<rect x="2" y="6" width="28" height="20" rx="3"/><path d="M25 7v18m2.5-10v2M5 15v2"/>'],
  ["#7855bf", "#f1ecff", '<rect x="2" y="4" width="28" height="20" rx="4"/><path d="M16 24v4m-7 0h14M9 13l5 4 8-9"/>']
];
let manual = false, state, result, sending = false, inputError = "";
const devices = new Map();
const fmt = value => Number(value.toPrecision(4)).toLocaleString("en-US", {maximumSignificantDigits:4});
function bytes(amount) {
  const large = amount >= 2**30;
  return fmt(amount / (large ? 2**30 : 2**20)) + (large ? " GiB" : " MiB");
}
function inputs() {
  const op = el("op").value, mm = op === "matmul";
  el("shape").hidden = manual;
  el("inputs").hidden = !manual;
  el("inner").hidden = !mm;
  el("other").hidden = !["matmul", "add", "mul"].includes(op);
  el("fieldName").textContent = manual ? "Input values" : "Dimensions";
  el("custom").textContent = manual ? "Generate inputs" : "Enter values";
  for (const id of ["m","n","k"]) el(id).disabled = manual || (id === "k" && !mm);
  const size = el("m").value * el("n").value;
  el("hint").textContent = manual ? "Separate values with spaces and rows with new lines." :
    (mm ? fmt(size * 2 * el("k").value / 1e6) + " MFLOP" : size.toLocaleString("en-US") + " elements") +
    " · Generated FP32 inputs";
}
function matrix(id) {
  const rows = el(id).value.trim().split(/[\n;]+/).map(row => row.trim().split(/[,\s]+/));
  if (rows.some(row => row.some(x => x === "" || !Number.isFinite(Number(x)))))
    throw new Error("Enter numbers in every row.");
  return rows.map(row => row.map(Number));
}
function notice(message) {
  el("notice").hidden = !message;
  el("notice").textContent = message;
}
async function api(url, body) {
  if (window.ram64App) return window.ram64App(url,body);
  const response = await fetch(url, body === undefined ? {} : {
    method:"POST", headers:{"Content-Type":"application/json"}, body: JSON.stringify(body)
  });
  const value = await response.json();
  if (!response.ok) throw new Error(value.error || "Request failed");
  return value;
}
el("custom").onclick = () => { manual = !manual; inputs(); };
el("form").oninput = inputs;
el("help").onclick = () => el("info").showModal();
el("close").onclick = () => el("info").close();
el("form").onsubmit = async event => {
  event.preventDefault();
  if (sending || !state) return;
  inputError = "";
  sending = true;
  el("run").disabled = true;
  try {
    if (state.running) {
      await api("/stop", {});
    } else {
      const job = {op: el("op").value, repeat: el("repeat").checked};
      if (manual) {
        job.left = matrix("a");
        if (!el("other").hidden) job.right = matrix("b");
      } else {
        for (const id of ["m","n","k"]) job[id] = Number(el(id).value);
      }
      await api("/run",job);
    }
  } catch (e) { inputError = e.message; notice(inputError); }
  finally { sending = false; }
};

function renderNodes(nodes) {
  const total = field => bytes(nodes.reduce((sum,d) => sum+d[field], 0));
  el("capacity").innerHTML = "<b>"+total("ram")+"</b> compute pool <i></i><b>"+total("storage")+"</b> spill";
  el("status").textContent = nodes.length+" online";
  el("status").classList.toggle("off", !nodes.length);
  el("nodes").replaceChildren();
  if (!nodes.length) {
    el("nodes").innerHTML = '<div class="panel empty"><strong>Waiting for workers</strong>Connect a board running the USB build of RAM64 with a data cable. This list updates automatically.</div>';
  }
  for (const node of nodes) {
    const [base, light, icon] = styles[node.board-1];
    const [color, tint] = node.slot === 2 ? ["#8354c4","#f1ebfc"] : [base, light];
    devices.set(node.key, {name:node.name,color});
    const card = document.createElement("article");
    card.className = "card";
    card.style.setProperty("--accent",color);
    card.style.setProperty("--tint",tint);
    // Identity and units are assigned by the host from the validated board ID.
    card.innerHTML = '<div class="top"><div class="icon"><svg viewBox="0 0 32 32" fill="none" '+
      'stroke="currentColor" stroke-width="1.6" stroke-linecap="round">'+icon+'</svg></div>'+
      '<div><div class="device">'+node.name+'</div><div class="detail">'+node.soc+(node.cores?' · '+node.cores+(node.cores===1?' core':' cores'):'')+' · '+bytes(node.ram)+' pool</div></div>'+
      '<span class="online'+(node.active?' active':'')+'" title="'+(node.active?'Computing':'Idle')+'"></span></div>'+
      '<div class="load">Load<div class="meter"><i style="width:'+node.load+'%"></i></div><b>'+node.load+'%</b></div>'+
      '<div class="reading"><b>'+(node.rate?fmt(node.rate):'—')+'</b><span class="dim">'+node.unit+'</span>'+
      '<div class="spacer"></div><b>'+node.solved.toLocaleString("en-US")+'</b><span class="dim">'+(node.solved===1?'tile':'tiles')+' solved</span></div>';
    card.title = (node.slot ? node.key+"\n" : "")+bytes(node.ram)+" assigned to RAM64 · "+bytes(node.working)+" in use · "+bytes(node.storage)+" spill\nInstalled RAM is not reported by this firmware.";
    if(node.smp){
      const line=document.createElement("div"), s=node.smp;
      line.className="detail";
      line.textContent="SMP "+s.version+" · "+node.cores+"/"+s.maximum+" online";
      if(s.version===2){
        if(s.last)line.textContent+=" · "+s.last_cores+" on last tile";
        const hex=value=>"0x"+value.toString(16);
        line.title="Released "+hex(s.released)+" · Wake sent "+hex(s.signalled)+
          " · Online "+hex(s.online)+" · Last "+hex(s.last);
        if(s.error){
          line.textContent+=" · "+s.error;
          if(s.code===11){
            const missing=[];
            for(let i=1;i<s.maximum;i++)if(!(s.online & (1<<i)))missing.push(i);
            if(missing.length)line.textContent+=" (CPU "+missing.join(", ")+")";
          }else if(s.detail)line.textContent+=" ("+hex(s.detail)+")";
        }
      }
      card.append(line);
    }
    if(node.power){
      const line=document.createElement("div"), p=node.power;
      line.className="detail";
      line.textContent="Power · "+p.checks+" checks · "+p.errors+" errors · "+p.restored+" restores";
      line.title=p.skipped+" checks without a detected charger or enabled watchdog";
      card.append(line);
    }
    el("nodes").append(card);
  }
}

function renderRuns(runs) {
  el("runs").textContent = (runs[0]?.id || 0)+" completed";
  el("history").replaceChildren();
  for (const run of runs) {
    const row = el("history").insertRow();
    for (const col of [run.timestamp,labels[run.op],run.shape]) row.insertCell().textContent = col;
    const dist = row.insertCell().appendChild(document.createElement("div"));
    dist.className = "dist";
    const summary = [];
    for (const [key,count] of Object.entries(run.counts)) {
      const device = devices.get(key);
      const bar = dist.appendChild(document.createElement("i"));
      bar.style.background = device?.color || "#90a19c";
      bar.style.width = (100*count/run.tiles)+"%";
      summary.push((device?.name || "Offline worker")+" · "+count+" tiles");
    }
    dist.title = summary.join("\n");
    dist.setAttribute("aria-label",dist.title);
    row.insertCell().textContent = fmt(run.duration)+" ms";
    row.insertCell().textContent = fmt(run.rate)+" "+run.unit;
  }
  if (runs.length) {
    const last = runs[0];
    el("duration").textContent = fmt(last.duration)+" ms";
    el("speed").textContent = fmt(last.rate)+" "+last.unit;
    el("tiles").textContent = last.tiles;
  }
}

const palette = [[33,35,94],[52,93,164],[24,134,146],[44,199,157],[215,251,120]];
const heat = el("heat");
function draw() {
  if (!result) return;
  const {values,minimum,maximum} = result;
  const ratio = window.devicePixelRatio || 1;
  const w = heat.width = Math.round(heat.clientWidth*ratio);
  const h = heat.height = Math.round(heat.clientHeight*ratio);
  const dx = w/values[0].length, dy = h/values.length;
  const ctx = heat.getContext("2d");
  ctx.font = "550 "+Math.floor(Math.min(19*ratio,dy*.44))+"px ui-monospace,monospace";
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  const gap = Math.min(dx,dy) > 3*ratio ? 1 : 0;
  values.forEach((row,i) => row.forEach((v,j) => {
    const f = maximum === minimum ? .5 : (v-minimum)/(maximum-minimum);
    const s = Math.min(3,Math.floor(4*f));
    const rgb = palette[s].map((a,c) => Math.round(a+(palette[s+1][c]-a)*(4*f-s)));
    ctx.fillStyle = "rgb("+rgb.join(",")+")";
    const x = Math.round(j*dx), y = Math.round(i*dy);
    ctx.fillRect(x,y,Math.round((j+1)*dx)-x-gap,Math.round((i+1)*dy)-y-gap);
    if (dx>45*ratio && dy>17*ratio) {
      ctx.fillStyle = f>.57 ? "#092d2e":"#fff";
      ctx.fillText(fmt(v),(j+.5)*dx,(i+.5)*dy,dx-8*ratio);
    }
  }));
}
new ResizeObserver(draw).observe(heat);
heat.onpointerleave = () => { el("cell").hidden = true; };
heat.onpointermove = event => {
  if (!result) return;
  const cell = el("cell"), {values,rows,cols} = result;
  const h = values.length, w = values[0].length;
  const i = Math.floor(event.offsetY/heat.clientHeight*h);
  const j = Math.floor(event.offsetX/heat.clientWidth*w);
  if (values[i]?.[j] === undefined) return;
  cell.hidden = false;
  cell.textContent = "["+Math.floor(i*rows/h)+", "+Math.floor(j*cols/w)+"]  "+fmt(values[i][j]);
  cell.style.left = Math.min(heat.clientWidth-cell.offsetWidth-5,event.offsetX+12)+"px";
  cell.style.top = Math.max(4,event.offsetY-35)+"px";
};
function renderResult() {
  const {rows,cols,values,minimum,maximum} = result;
  el("placeholder").hidden = true;
  el("csv").hidden = false;
  el("size").textContent = rows+" × "+cols;
  el("min").textContent = fmt(minimum);
  el("max").textContent = fmt(maximum);
  el("resolution").textContent = rows*cols === values.length*values[0].length ?
    "All values" : values.length+" × "+values[0].length+" samples";
  draw();
}

async function poll() {
  try {
    const incoming = await api("/state");
    const [mode,explanation] = modes[incoming.mode];
    el("mode").textContent = mode;
    el("mode").classList.toggle("connected", incoming.nodes.length > 0);
    el("modeDescription").textContent = explanation;
    if (incoming.history[0] && incoming.history[0].id !== result?.id) {
      result = await api("/result");
      renderResult();
    }
    state = incoming;
    const inference = state.inference;
    el("inference").hidden = !inference?.jobs && !inference?.active;
    if (inference) {
      const last = inference.last;
      el("inference").textContent = "Power Intelligence · "+inference.jobs+" blocks"+
        (inference.active ? " · Computing…" : last ? " · Last "+last.op+" on "+last.workers+" workers" : "");
    }
    const ports = state.recent || [];
    el("bootPorts").hidden = !ports.length;
    el("bootPorts").textContent = "Seen in the last minute · "+ports.map(p =>
      p.name+" @ "+p.port+(p.count>1 ? " ("+p.count+" connections)" : "")).join(" · ");
    renderNodes(state.nodes);
    renderRuns(state.history);
    const button = el("run");
    button.disabled = sending || inference?.active || (!state.running && !state.nodes.length);
    button.classList.toggle("stop",state.running);
    button.formNoValidate = state.running;
    button.textContent = state.running ? "Stop · "+state.progress.join(" / ")+" tiles" : "Run calculation";
    if (window.ram64App) window.ram64Status(state);
    el("repeat").disabled = state.running;
    notice(inputError || state.error || (state.unavailable ? "Some workers did not respond. Retrying…" : ""));
  } catch (e) {
    state = null;
    el("bootPorts").hidden = true;
    el("mode").textContent = "Disconnected";
    el("mode").classList.remove("connected");
    el("run").disabled = true;
    renderNodes([]);
    notice("Cannot reach the solver. Retrying…");
  }
  setTimeout(poll, document.hidden ? 1800 : 450);
}
inputs();
poll();
