// Run the packaged UI controller and kernel with real threads, WASM and sockets.
import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import {Worker} from "node:worker_threads";
import {setTimeout as pause} from "node:timers/promises";

const page = readFileSync(new URL("../../build/stage/ram64/apps/RAM64.html",import.meta.url),"utf8");
const [source,session,client] = [...page.matchAll(/<script[^>]*>([\s\S]*?)<\/script>/g)]
    .map(x=>x[1]);
assert.doesNotMatch(page, /id="run"|matrix\.csv|id="pair"/);
const valid = new Function(session+"\nreturn privateEndpoint")();
assert(!valid("198.51.100.7",12345));
assert(!valid("10.4.2.1:100",4000));
assert(!valid("10.4.2.1",80));
assert(valid("192.168.1.2",48000));

const HyperTiles = new Function(session+"\nreturn HyperTiles")();
const cache = new HyperTiles(16384);
const words = new Uint32Array(4096).fill(0x06050403);
assert.equal(cache.remember(words),1);
assert.deepEqual([...cache.slots[0].data],[1,0x06050403,65536+4095]);
assert.equal(cache.remember(words),1);
assert.equal(cache.resident,12);
const decoded = new Uint32Array(4096);
cache.read(2,decoded);
assert.deepEqual(decoded,words);
assert.throws(()=>cache.read(3,decoded));
let created = 0, announced = 0;
const slices = [], shares = [];
class Lane {
  constructor() {
    created++;
    this.thread = new Worker('const {parentPort}=require("node:worker_threads");'+
      'let onmessage; const postMessage=(data,transfer)=>parentPort.postMessage(data,transfer);\n'+
      source+'\nparentPort.on("message",data=>onmessage({data}));',{eval:true});
    this.thread.on("message",data=>this.onmessage({data}));
    this.thread.on("error",e=>{ throw e; });
  }
  postMessage(data,transfer) {
    if (data.mib) shares.push(data.mib);
    else slices.push(data.m);
    this.thread.postMessage(data,transfer);
  }
  terminate() { this.thread.terminate(); }
}
const elements = {};
for (const [,id] of page.matchAll(/id="([^"]+)"/g)) {
  elements[id] = {style:{setProperty(){}},classList:{toggle(){}},setAttribute(){},min:1};
}
elements.kernel.textContent = source;
elements.ram.max = 1024;
const window = {addEventListener(){}, RAM64Android:{
  cpus:()=>8, memoryMiB:()=>4096,
  discover(id) {
    if (id <= 0) return;
    announced++;
    window.ram64Found("198.51.100.2",1111,id);
    window.ram64Found("127.0.0.1",1111,id-1);
    window.ram64Found("127.0.0.1",Number(process.argv[2]),id);
  }
}};
const document = {getElementById:id=>elements[id],addEventListener(){}};
const limits = {getItem:()=>JSON.stringify({cpus:3,mib:64})};
new Function("document","window","Worker","localStorage",session+"\n"+client)(document,window,Lane,limits);
for(let i=0; i<200; i++) {
  await pause(70);
  if(Number(elements.total.textContent) === 12) break;
}
assert.equal(Number(elements.total.textContent), 12);
assert.equal(announced,2);
assert.equal(created,6);
assert.deepEqual(shares, [16,16,16,16,16,16]);
assert.deepEqual(slices,[1,1,1,1,1,1,1,1,2,2,1,1, 1,1,1,1,1,1,1,1,2,2,1,1]);
console.log("Automatic join and reconnect, CPU and memory limits, row splitting, graph totals and frame validation passed");
process.exit(0);
