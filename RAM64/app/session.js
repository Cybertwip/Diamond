"use strict";
function privateEndpoint(ip, port) {
  const parts = String(ip).split(".").map(Number), [a,b] = parts;
  return parts.length === 4 && parts.join(".") === ip &&
    parts.every(i => Number.isInteger(i) && i >= 0 && i <= 255) &&
    (a === 10 || a === 127 || (a === 172 && b >= 16 && b <= 31) || (a === 192 && b === 168)) &&
    Number.isInteger(port) && port >= 1024 && port <= 65535;
}

// A device has one socket in Conquest. Parallel lanes return disjoint rows
// and the host gets a single reply, only after every slice succeeded.
class Session {
  constructor(createWorker, status, completed) {
    this.createWorker = createWorker;
    this.status = status;
    this.completed = completed;
    this.lanes = [];
    this.closed = false;
  }
  start(ip, port, cpus, mib) {
    if (!privateEndpoint(ip,port) || this.closed || this.lanes.length ||
        !Number.isInteger(cpus) || cpus < 1 || cpus > 32 ||
        !Number.isInteger(mib) || mib < 4*cpus || mib > 1024) throw new Error("Invalid LAN worker");
    this.watch(8000);
    let initialized = 0;
    try {
      for (let i = 0; i < cpus; i++) {
        const lane = this.createWorker();
        this.lanes.push(lane);
        const share = Math.floor(mib/cpus) + (i < mib%cpus ? 1 : 0);
        lane.onerror = () => this.stop("Worker unavailable");
        lane.onmessage = ({data}) => {
          if (this.closed) return;
          if (data.bytes !== share*1048576) return this.stop("Memory limit unavailable");
          if (++initialized === cpus) {
            this.connect("ws://"+ip+":"+port+"/ram64/v1?cpus="+cpus+"&mib="+mib);
          }
        };
        lane.postMessage({mib:share});
      }
    } catch { this.stop("Worker unavailable"); }
  }
  watch(ms) {
    clearTimeout(this.timeout);
    this.timeout = setTimeout(() => this.stop(), ms);
  }
  stop(reason = "") {
    if (this.closed) return;
    this.closed = true;
    clearTimeout(this.timeout);
    if (this.socket) this.socket.close();
    this.lanes.forEach(lane => lane.terminate());
    this.status("closed", reason);
  }
  connect(address) {
    let ws;
    try { ws = this.socket = new WebSocket(address, "power-ram64.v1"); }
    catch { this.stop(); return; }
    ws.binaryType = "arraybuffer";
    this.watch(4000);
    ws.onclose = ws.onerror = () => this.stop();
    let greeted = false;
    ws.onmessage = ({data}) => {
      if (this.closed) return;
      try {
        if (!greeted) {
          if (data !== "Power Intelligence RAM64/1" || ws.protocol !== "power-ram64.v1") return this.stop();
          ws.send("RAM64/1");
          greeted = true;
        } else if (data === "ping") {
          ws.send("pong");
        } else {
          this.tile(data);
        }
        this.watch(10000);
      } catch { this.stop(); }
    };
  }
  tile(data) {
    if (this.busy || !(data instanceof ArrayBuffer) || data.byteLength < 24 || data.byteLength > 32792)
      throw new Error("Invalid frame");
    const [magic,id,op,m,n,k] = new Uint32Array(data,0,6);
    if (magic !== 0x314c3652 || !id || ![4,5,6].includes(op) || !m || !n || m > 512 || n > 512 ||
        (op === 4 ? !k || k > 512 : k !== 0)) throw new Error("Invalid operation");
    const width = k || n, a = m*width, b = (k || m)*n;
    if (Math.max(a,b,m*n) > 4096 || m*n*k > 131072 || data.byteLength !== 24 + 4*(a+b))
      throw new Error("Invalid shape");
    const values = new Float32Array(data,24);
    if (!values.every(Number.isFinite)) throw new Error("Invalid inputs");
    this.busy = true;
    const reply = new ArrayBuffer(8 + 4*m*n);
    new Uint32Array(reply,0,2).set([magic,id]);
    const result = new Float32Array(reply,8);
    const count = Math.min(m,this.lanes.length);
    let pending = count;
    for (let i = 0; i < count; i++) {
      const start = Math.floor(i*m/count), end = Math.floor((i+1)*m/count);
      const lane = this.lanes[i];
      lane.onmessage = ({data:rows}) => {
        if (this.closed) return;
        result.set(rows,start*n);
        if (--pending) return;
        this.busy = false;
        if (this.socket.readyState !== WebSocket.OPEN) return this.stop();
        this.socket.send(reply);
        // Conquest first checks a 1x1 addition. Keep it off the activity graph.
        if (!this.verified) {
          this.verified = true;
          this.status("connected");
        } else this.completed();
      };
      const left = values.slice(start*width,end*width);
      const right = k ? values.slice(a) : values.slice(a+start*n,a+end*n);
      lane.postMessage({op,m:end-start,n,k,left,right},[left.buffer,right.buffer]);
    }
  }
}
