// Exercise graph-only clients with a simulated native worker. No browser
// workers or timers should be required to serve a tile between snapshots.
import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
const page = readFileSync(new URL("../../build/stage/ram64/apps/RAM64.html",import.meta.url),"utf8");
const client = [...page.matchAll(/<script[^>]*>([\s\S]*?)<\/script>/g)].at(-1)[1];
for (const platform of ["android","apple","desktop"]) {
  const el={}, events={}, calls=[];
  for (const [,id] of page.matchAll(/id="([^"]+)"/g)) {
    el[id]={style:{setProperty(){}},classList:{toggle(){}},setAttribute(){},min:1};
  }
  const state={running:true,peer:"192.168.1.10",total:10,samples:Array(61).fill(0)};
  const document={getElementById:id=>el[id],addEventListener:(k,v)=>events[k]=v};
  const window={addEventListener:(k,v)=>events[k]=v,close(){},ram64Capacity:{cpus:8,mib:4096}};
  if(platform==="apple") window.webkit={messageHandlers:{worker:{postMessage:m=>calls.push(m)}}};
  if(platform==="android") window.RAM64Android={
    configure:(cpus,mib)=>calls.push({cpus,mib}),
    snapshot:()=>JSON.stringify(state)
  };
  if(platform==="desktop") window.location={hostname:"127.0.0.1"};
  const fetch=async (url,{signal})=>{
    calls.push({url,signal});
    return new Response(new ReadableStream({start(controller){
      controller.enqueue(new TextEncoder().encode(JSON.stringify(state)+"\n"));
    }}));
  };
  const localStorage={getItem:()=>JSON.stringify({cpus:3,mib:64}),setItem(){}};
  new Function("document","window","localStorage","fetch","setInterval",client)(
      document,window,localStorage,fetch,()=>{});
  if(platform==="desktop") assert.match(calls[0].url,/worker\?cpus=3&mib=64/);
  else assert.deepEqual(calls[0],{cpus:3,mib:64});
  window.ram64Snapshot(state);
  assert.equal(el.total.textContent,"10");
  document.hidden=true;
  state.total=17;
  state.samples[60]=7;
  window.ram64Snapshot(state);
  assert.equal(el.total.textContent,"10");
  document.hidden=false;
  if(events.visibilitychange) events.visibilitychange();
  window.ram64Snapshot(state,"Start background session");
  assert.equal(el.total.textContent,"17");
  assert.equal(el.rate.textContent,"7");
  assert.equal(calls.length,1);
  if(platform==="desktop"){
    events.pagehide();
    assert(calls[0].signal.aborted);
    assert.equal(calls.length,1);
  } else {
    await el.background.onclick();
    assert.deepEqual(calls.at(-1),platform==="apple"?{background:true}:{cpus:0,mib:0});
  }
}
console.log("Desktop window close, hidden graph catch-up and mobile controls passed");
