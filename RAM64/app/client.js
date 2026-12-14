"use strict";
(() => {
  const byId=id=>document.getElementById(id);
  const workerURL=URL.createObjectURL(new Blob([document.querySelector("#kernel").textContent],{type:"text/javascript"}));
  const worker=new Worker(workerURL);
  const pending=new Map();
  let next=0;
  window.ram64App=(url,body)=>new Promise((resolve,reject)=>{
    const id=++next;
    pending.set(id,{resolve,reject});
    worker.postMessage({id,url,body});
  });
  worker.onmessage=({data:{id,error,value}})=>{
    const call=pending.get(id);
    pending.delete(id);
    if(error)call.reject(new Error(error));
    else call.resolve(value);
  };
  worker.onerror=()=>{
    for(const call of pending.values())call.reject(new Error("Worker unavailable"));
    pending.clear();
  };
  const pair=byId("pair"), dialog=byId("connection");
  let sharing=false,auto=false,request=0,busy=false;
  const apple=window.webkit?.messageHandlers?.discover;
  const android=window.RAM64Android;
  const desktop=location.protocol==="http:"&&location.hostname==="127.0.0.1"&&!android;
  byId("lanOption").hidden=!(desktop||android||apple);
  // Native discovery supplies numeric endpoints only. Retry with fresh
  // records after a host exits, changes address or drops the connection.
  window.ram64Found=async(ip,port,generation)=>{
    if(!auto||busy||generation!==request)return;
    busy=true;
    try{await window.ram64App("/lan",{ip,port})}catch{busy=false}
  };
  function discover(){
    const id=++request;
    if(apple)apple.postMessage(auto?id:0);
    else if(android)android.discover(auto?id:0);
    else if(auto&&desktop)fetch("/discover",{cache:"no-store",headers:{"X-RAM64":"1"}}).then(r=>r.json()).then(list=>{
      if(list.length){
        const endpoint=list[Math.floor(Math.random()*list.length)];
        window.ram64Found(endpoint.ip,endpoint.port,id);
      }
    }).catch(()=>{});
  }
  let retry;
  byId("autoJoin").onclick=()=>{
    dialog.close();auto=true;pair.textContent="Leave LAN";
    discover();retry=setInterval(()=>{if(!busy)discover()},6000);
  };
  window.ram64Status=state=>{
    if(auto&&state.mode==="app")busy=false;
    sharing=["connecting","joined","searching","lan"].includes(state.mode);
    pair.textContent=auto?"Leave LAN":sharing?"Leave center":"Join center";
    pair.disabled=state.running;
    if(sharing||auto){
      byId("run").textContent=state.mode==="lan"?"Power Intelligence · "+state.host:
        auto?"Looking for Power Intelligence…":state.mode==="joined"?"Computing for the center":"Waiting for center";
      byId("run").disabled=true;
    }
  };
  pair.onclick=async()=>{
    if(auto){auto=busy=false;clearInterval(retry);discover();await window.ram64App("/leave");return}
    if(sharing){await window.ram64App("/leave");return}
    dialog.showModal();
  };
  byId("dismiss").onclick=()=>dialog.close();
  byId("connect").onsubmit=async e=>{
    e.preventDefault();
    try{
      await window.ram64App("/join",{address:byId("address").value.trim(),code:byId("pass").value.trim()});
      byId("pass").value="";
      byId("pairError").textContent="";
      dialog.close();
    }catch(error){byId("pairError").textContent=error.message}
  };
  byId("csv").onclick=async e=>{
    e.preventDefault();
    const blob=await window.ram64App("/matrix.csv");
    if(window.webkit?.messageHandlers?.csv){
      window.webkit.messageHandlers.csv.postMessage(await blob.text());return;
    }
    if(window.RAM64Android){
      window.RAM64Android.exportCSV(await blob.text());return;
    }
    const link=document.createElement("a");
    link.download="ram64.csv";link.href=URL.createObjectURL(blob);
    link.click();setTimeout(()=>URL.revokeObjectURL(link.href),2000);
  };
})();
