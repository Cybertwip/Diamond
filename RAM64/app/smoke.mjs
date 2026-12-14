// Exercise the actual worker embedded in the standalone app. No browser or board needed.
import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import {setTimeout as pause} from "node:timers/promises";
import {once} from "node:events";
import {createInterface} from "node:readline";

const page=readFileSync(new URL("../../build/ram64/apps/RAM64.html",import.meta.url),"utf8");
const worker=page.match(/<script type="text\/plain" id="kernel">([\s\S]*?)<\/script>/)[1];
let reply;
const send=new Function("onmessage","postMessage",worker+"\nreturn onmessage;")(null,x=>{reply=x});
async function api(url,body){
  reply=null;
  await send({data:{id:1,url,body}});
  if(reply.error)throw new Error(reply.error);
  return reply.value;
}
async function until(ready){
  for(let i=0;i<240;i++){
    const state=await api("/state");
    if(ready(state))return state;
    await pause(50);
  }
  throw new Error("Worker timed out");
}
async function run(body){
  await api("/run",body);
  const state=await until(s=>!s.running);
  assert.equal(state.error,"");
  return (await api("/result")).values;
}
assert.deepEqual(await run({op:"matmul",left:[[1,2],[3,4]],right:[[5,6],[7,8]]}),[[19,22],[43,50]]);
assert.equal(await (await api("/matrix.csv")).text(),"19,22\r\n43,50\r\n");
assert.deepEqual(await run({op:"add",left:[[1,-1]],right:[[4,7]]}),[[5,6]]);
assert.deepEqual(await run({op:"mul",left:[[1,-1]],right:[[4,7]]}),[[4,-7]]);
assert.deepEqual(await run({op:"softmax",left:[[0,0]]}),[[.5,.5]]);
for(const op of ["silu","rmsnorm","layernorm","gelu"]){
  const out=await run({op,m:135,n:16});
  assert.ok(out.flat().every(Number.isFinite));
  assert.equal((await api("/state")).history[0].tiles,3);
}
await api("/run",{op:"matmul",m:128,n:64,k:64,repeat:true});
await assert.rejects(api("/join",{}),/Stop/);
await api("/stop");
await assert.rejects(api("/join",{address:"ws://example.org",code:"x".repeat(18)}),/secure/);
await assert.rejects(api("/lan",{ip:"198.51.100.7",port:12345}),/LAN/);

const lines=createInterface({input:process.stdin});
const config=JSON.parse((await once(lines,"line"))[0]);
await api("/lan",{ip:"127.0.0.1",port:config.lan});
await until(s=>s.mode==="lan");
console.log("lan");
await until(s=>s.mode==="app");
assert.deepEqual(await run({op:"add",left:[[1,2]],right:[[3,4]]}),[[4,6]]);
await api("/join",{...config,code:"x".repeat(18)});
await until(s=>s.mode==="app" && s.error);
await api("/join",config);
await until(s=>s.mode==="joined");
await assert.rejects(api("/run",{op:"relu",left:[[0]]}),/busy/);
console.log("joined");
assert.equal((await once(lines,"line"))[0],"done");
await until(s=>s.nodes.some(n=>n.key.startsWith("peer-") && n.name==="This device" && n.solved>=2));
await api("/leave");
await until(s=>s.mode==="app");
assert.deepEqual(await run({op:"relu",left:[[1,-2]]}),[[1,0]]);
lines.close();
console.log("Local math, CSV, pairing, shared work and disconnect passed");
