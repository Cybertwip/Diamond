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
  let sharing=false;
  window.ram64Status=state=>{
    sharing=["connecting","joined"].includes(state.mode);
    pair.textContent=sharing?"Leave center":"Join center";
    pair.disabled=state.running;
    if(sharing){
      byId("run").textContent=state.mode==="joined"?"Computing for the center":"Waiting for center";
      byId("run").disabled=true;
    }
  };
  pair.onclick=async()=>{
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
