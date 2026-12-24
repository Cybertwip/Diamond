"use strict";
function privateEndpoint(ip, port) {
  const parts = String(ip).split(".").map(Number), [a,b] = parts;
  return parts.length === 4 && parts.join(".") === ip &&
    parts.every(i => Number.isInteger(i) && i >= 0 && i <= 255) &&
    (a === 10 || a === 127 || (a === 172 && b >= 16 && b <= 31) || (a === 192 && b === 168)) &&
    Number.isInteger(port) && port >= 1024 && port <= 65535;
}

// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
// RAM64 firmware/hyper.c packets. Compare deterministic encodings before
// sharing a slot, including the exact bit patterns of FP32 zeros.
class HyperTiles {
  constructor(bytes) {
    this.limit = bytes;
    this.resident = this.logical = this.next = 0;
    this.slots = new Array(1024);
    this.buckets = new Map();
    this.history = new Uint16Array(4096);
    this.packet = new Uint32Array(4097);
  }
  encode(words) {
    if (words.every(x => x === 0)) return this.packet.subarray(0,0);
    const out = this.packet;
    this.history.fill(0);
    let n = 0, lit = -1;
    for (let i = 0; i < words.length;) {
      const h = Math.imul(words[i],2654435761) >>> 20;
      const prev = this.history[h]-1;
      this.history[h] = i+1;
      let run = 0;
      if (prev >= 0) {
        while (i+run < words.length && words[prev+run] === words[i+run]) run++;
      }
      if (run >= 3) {
        out[n++] = ((i-prev) << 16) | run;
        i += run;
        lit = -1;
      } else {
        if (lit < 0) { lit = n; out[n++] = 0; }
        out[lit]++;
        out[n++] = words[i++];
      }
      if (n >= words.length) return words;
    }
    return out.subarray(0,n);
  }
  remember(words) {
    const index = this.next;
    this.next = (index+1) % this.slots.length;
    const old = this.slots[index];
    this.slots[index] = null;
    if (old) {
      this.logical -= old.size*4;
      if (--old.refs === 0) {
        const bucket = this.buckets.get(old.hash);
        bucket.delete(old);
        if (!bucket.size) this.buckets.delete(old.hash);
        this.resident -= old.data.byteLength;
      }
    }
    if (this.logical+words.byteLength > this.limit*16) return 0;
    const encoded = this.encode(words);
    let hash = 2166136261;
    for (const word of words) hash = Math.imul(hash^word,16777619);
    hash ^= hash >>> 16;
    const bucket = this.buckets.get(hash) || new Set();
    let page;
    for (const item of bucket) {
      if (item.size === words.length && item.data.length === encoded.length &&
          encoded.every((x,i) => x === item.data[i])) { page = item; break; }
    }
    if (!page) {
      if (this.resident+encoded.byteLength > this.limit) return 0;
      page = {hash, size:words.length, refs:0, data:encoded.slice()};
      bucket.add(page);
      this.buckets.set(hash,bucket);
      this.resident += encoded.byteLength;
    }
    page.refs++;
    this.slots[index] = page;
    this.logical += words.byteLength;
    return 1;
  }
  read(ref, dst) {
    const page = this.slots[ref-1];
    if (!page || page.size !== dst.length) throw new Error("Invalid tile reference");
    const src = page.data;
    if (!src.length) { dst.fill(0); return; }
    if (src.length === dst.length) { dst.set(src); return; }
    let n = 0;
    for (let i = 0; i < src.length;) {
      const code = src[i++], distance = code >>> 16, run = code & 65535;
      if (!run || run+n > dst.length || distance > n) throw new Error("Invalid packet");
      if (distance) {
        for (let j = 0; j < run; j++) dst[n+j] = dst[n+j-distance];
      } else {
        if (i+run > src.length) throw new Error("Invalid literal");
        dst.set(src.subarray(i,i+run),n);
        i += run;
      }
      n += run;
    }
    if (n !== dst.length) throw new Error("Short page");
  }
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
    // Leave at least 4 MiB per WASM lane. An exact-minimum slider retains
    // the original protocol and reserves no directory or page buffers.
    const reserve = Math.min(16,Math.floor(mib/4),mib-4*cpus);
    const lanesMiB = mib-reserve;
    if (reserve) this.tiles = new HyperTiles(reserve*1048576);
    try {
      for (let i = 0; i < cpus; i++) {
        const lane = this.createWorker();
        this.lanes.push(lane);
        const share = Math.floor(lanesMiB/cpus) + (i < lanesMiB%cpus ? 1 : 0);
        lane.onerror = () => this.stop("Worker unavailable");
        lane.onmessage = ({data}) => {
          if (this.closed) return;
          if (data.bytes !== share*1048576) return this.stop("Memory limit unavailable");
          if (++initialized === cpus) {
            this.connect("ws://"+ip+":"+port+"/ram64/v1?cpus="+cpus+"&mib="+mib+(this.tiles ? "&hyper=1" : ""));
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
    this.tiles = null;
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
    const [magic,id,op,ma,nb,k] = new Uint32Array(data,0,6);
    const adaptive = magic === 0x324c3652 && this.tiles;
    const m = adaptive ? ma & 65535 : ma, n = adaptive ? nb & 65535 : nb;
    if ((!adaptive && magic !== 0x314c3652) || !id || ![4,5,6].includes(op) || !m || !n || m > 512 || n > 512 ||
        (op === 4 ? !k || k > 512 : k !== 0)) throw new Error("Invalid operation");
    const width = k || n, a = m*width, b = (k || m)*n;
    const ra = ma >>> 16, rb = nb >>> 16;
    if (Math.max(a,b,m*n) > 4096 || m*n*k > 131072 ||
        data.byteLength !== 24 + 4*((ra ? 0 : a)+(rb ? 0 : b)))
      throw new Error("Invalid shape");
    let values = new Float32Array(data,24);
    if (ra || rb) {
      const words = new Uint32Array(a+b), inline = new Uint32Array(data,24);
      if (ra) this.tiles.read(ra,words.subarray(0,a));
      else words.set(inline.subarray(0,a));
      if (rb) this.tiles.read(rb,words.subarray(a));
      else words.set(inline.subarray(ra ? 0 : a),a);
      values = new Float32Array(words.buffer);
    }
    if (!values.every(Number.isFinite)) throw new Error("Invalid inputs");
    this.busy = true;
    const offset = adaptive ? 12 : 8;
    const reply = new ArrayBuffer(offset + 4*m*n);
    new Uint32Array(reply,0,2).set([magic,id]);
    const result = new Float32Array(reply,offset);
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
        if (adaptive) {
          const inputs = new Uint32Array(values.buffer,values.byteOffset,a+b);
          const mask = this.tiles.remember(inputs.subarray(0,a)) |
            (this.tiles.remember(inputs.subarray(a)) << 1) |
            (this.tiles.remember(new Uint32Array(reply,offset)) << 2);
          new Uint32Array(reply)[2] = mask;
        }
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
