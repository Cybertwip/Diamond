"use strict";
// Runs off the UI thread. Each new session instantiates fresh, zeroed memory.
const names = ["hello","put","get","zero","matmul","add","mul","relu",
               "softmax","rmsnorm","silu","layernorm","gelu"];
const block = 512*512;
let kernel, timer, current, socket, remote = false, last, counter=0;
const node = {key:"app",board:4,name:"This device",soc:"Local CPU",ram:64*1048576,
  transport:"app",storage:0,solved:0,active:false,working:0,load:0,rate:0,unit:"MFLOP/s"};
const state = {mode:"app",nodes:[node],running:false,progress:[0,0],history:[],error:""};
function check(test,reason){if(!test)throw new Error(reason)}
function matrix(input){
  check(Array.isArray(input)&&input.length&&input.length<=4096,"Use 1–4096 rows.");
  const width=input[0]?.length;
  check(width>0&&width<=512&&input.every(row=>Array.isArray(row)&&row.length===width&&
    row.every(v=>Number.isFinite(v)&&Math.abs(v)<=1e12)),"Use equal rows of 1–512 finite numbers.");
  return {rows:input.length,width,values:new Float32Array(input.flat())};
}
function generated(m,n,scale,seed) {
  const values=new Float32Array(m*n);
  for(let i=0;i<m;i++)for(let j=0;j<n;j++)
    values[i*n+j]=Math.sin((i+1)*scale*(1+j%7)/m+j*j*seed%(2*Math.PI));
  return values;
}
function prepare(job){
  const {op,repeat}=job, id=names.indexOf(op);
  check(id>=4,"Choose a math operation.");
  const mm=id===4,binary=id===5||id===6;
  let {m,n,k}=job,a,b;
  if(job.left){
    const left=matrix(job.left);
    m=left.rows;n=left.width;a=left.values;k=0;
    if(mm||binary){
      const right=matrix(job.right);
      if(mm){k=n;n=right.width;check(k===right.rows,"A columns must equal B rows.")}
      else check(m===right.rows&&n===right.width,"Both shapes must match.");
      b=right.values;
    }
  }else{
    if(!mm)k=0;
    check([m,n,k].every(Number.isInteger)&&m>=1&&m<=4096&&n>=1&&n<=512&&
      k>=(mm?1:0)&&k<=512,"Use 1–4096 rows and up to 512 columns or inner values.");
    a=generated(m,k||n,2.3,1.7);
    if(mm){
      b=new Float32Array(k*n);
      for(let i=0;i<k;i++)for(let j=0;j<n;j++)b[i*n+j]=Math.cos(j*4.8*(1+i%7)/n+i*i*.8%(2*Math.PI));
    }else if(binary)b=generated(m,n,4.5,1.3);
  }
  return {id,op,a,b,m,n,k,repeat,values:new Float32Array(m*n)};
}
function stop(){
  clearTimeout(timer);
  current=null;state.running=false;
  node.load=0;node.active=false;node.working=0;
}
function tile(){
  if(!current)return;
  try{
    const {a,b,m,n,k,id,op,values,repeat}=current;
    const pool=new Float32Array(kernel.memory.buffer,kernel.pool(),block*3);
    const offset=current.row, rows=Math.min(m-offset,64),width=k||n;
    if(!offset){
      state.progress=[0,Math.ceil(m/64)];
      current.start=performance.now();
      if(k)pool.set(b,block);
    }
    node.working=4*(rows*(width+n)+(k?k*n:b?rows*n:0));
    node.active=true;node.load=100;
    pool.set(a.subarray(offset*width,(offset+rows)*width));
    if(!k&&b)pool.set(b.subarray(offset*n,(offset+rows)*n),block);
    check(kernel.calculate(id,rows,n,k)===0,"Kernel rejected the tile.");
    values.set(pool.subarray(2*block,2*block+rows*n),offset*n);
    current.row+=rows;node.solved++;state.progress[0]++;
    if(current.row<m){timer=setTimeout(tile,0);return}
    const duration=Math.max(performance.now()-current.start,.001);
    let minimum=Infinity,maximum=-Infinity;
    for(const x of values){minimum=Math.min(minimum,x);maximum=Math.max(maximum,x)}
    check(Number.isFinite(minimum)&&Number.isFinite(maximum),"Non-finite output. Try smaller values.");
    const tiles=state.progress[0];
    node.rate=m*n*(k?2*k:1)/duration/1000;node.unit=k?"MFLOP/s":"M elem/s";
    last={id:++counter,rows:m,cols:n,values,minimum,maximum};
    state.history.unshift({id:counter,op,shape:(k?[m,k,n]:[m,n]).join(" × "),duration,
      rate:node.rate,unit:node.unit,tiles,counts:{app:tiles},first:values[0],timestamp:new Date().toTimeString().slice(0,8)});
    if(state.history.length>12)state.history.pop();
    if(!repeat){stop();return}
    current.values=new Float32Array(m*n);current.row=0;
    node.active=false;node.working=0;node.load=0;
    timer=setTimeout(tile,180);
  }catch(e){stop();state.error=e.message}
}
function preview(){
  check(last,"No result yet.");
  const {rows,cols,values}=last;
  const h=Math.min(40,rows),w=Math.min(90,cols);
  return {...last,values:Array.from({length:h},(_,i)=>Array.from({length:w},(_,j)=>
    values[Math.floor(i*rows/h)*cols+Math.floor(j*cols/w)]))};
}
function csv(){
  check(last,"No result yet.");
  const rows=[];
  for(let p=0;p<last.values.length;p+=last.cols)rows.push(last.values.subarray(p,p+last.cols).join(",")+"\r\n");
  return new Blob(rows,{type:"text/csv"});
}
const loaded=WebAssembly.compile(Uint8Array.from(atob("__KERNEL__"),c=>c.charCodeAt(0)));
function fresh(module){
  kernel=new WebAssembly.Instance(module).exports;
  kernel.init();
}
const boot=loaded.then(module=>{fresh(module);return module});
function join(url,key){
  const host=new URL(url);
  check(host.protocol==="wss:"||(host.protocol==="ws:"&&["localhost","127.0.0.1","[::1]"].includes(host.hostname)),
    "Use a secure wss:// compute center address.");
  check(!host.username&&!host.password&&key.length>=16,"Enter your pairing code.");
  socket=new WebSocket(host);socket.binaryType="arraybuffer";
  state.mode="connecting";state.error="";
  const conn=socket;
  const timeout=setTimeout(()=>{if(!remote)conn.close()},8000);
  conn.onopen=()=>conn.send(key);
  conn.onmessage=({data})=>{
    if(typeof data==="string"&&remote){
      // The center supplies only numbers. Keep names, units and icons local.
      try {
        const roster=JSON.parse(data);
        const names=["J36 Ultra","Alcatel Pixi 7","Joinet J13","RAM64 app"];
        check(Array.isArray(roster)&&roster.length<=128,"Bad roster");
        state.nodes=roster.map((item,i)=>{
          const {board,ram,load,rate,solved}=item;
          check(Number.isInteger(board)&&board>=1&&board<=4&&
            [ram,load,rate,solved].every(Number.isFinite),"Bad stats");
          return {key:"peer-"+i,board,ram,load,rate,solved,name:item.self?"This device":names[board-1]+" · "+(i+1),
            soc:board===4?"WebAssembly":"USB",storage:0,working:0,active:!!item.active,unit:item.flop?"MFLOP/s":"M elem/s"};
        });
      }catch{conn.close()}
      return;
    }
    if(!(data instanceof ArrayBuffer)||data.byteLength<44||data.byteLength>16428){conn.close();return}
    const bytes=new Uint8Array(kernel.memory.buffer,kernel.mailbox(),16428);
    bytes.set(new Uint8Array(data));
    const start=performance.now(),size=kernel.exchange(data.byteLength);
    if(!size){conn.close();return}
    const h=new Uint32Array(bytes.buffer,bytes.byteOffset,11);
    if(h[3]===0&&h[2]>=4){
      const cmd=new Uint32Array(data,0,11);
      const elapsed=Math.max(.001,performance.now()-start);
      node.solved++;node.rate=cmd[6]*cmd[7]*(cmd[8]?2*cmd[8]:1)/elapsed/1000;
      node.unit=cmd[8]?"MFLOP/s":"M elem/s";
      node.active=true;node.load=100;
      clearTimeout(timer);timer=setTimeout(()=>{node.active=false;node.load=0},350);
    }
    if(!remote){clearTimeout(timeout);remote=true;state.mode="joined"}
    conn.send(bytes.slice(0,size));
  };
  conn.onclose=async()=>{
    clearTimeout(timeout);clearTimeout(timer);
    if(!conn.leaving)state.error="Connection lost. Check the address and code, then reconnect.";
    remote=false;stop();state.nodes=[node];
    kernel=null;socket=null;state.mode="app";
  };
}
onmessage=async({data:{id,url,body}})=>{
  try{
    const module=await boot;
    let value={};
    switch(url){
      case "/state":value=state;break;
      case "/run":
        check(!socket&&!current,"Worker is busy.");
        if(!kernel)fresh(module);
        current={...prepare(body),row:0};state.running=true;state.error="";
        timer=setTimeout(tile,0);break;
      case "/stop":if(!socket)stop();break;
      case "/result":value=preview();break;
      case "/matrix.csv":value=csv();break;
      case "/join":
        check(!socket&&!current,"Stop the current calculation first.");
        // Never share the previous local job's memory with a remote host.
        fresh(module);join(body.address,body.code);break;
      case "/leave":if(socket){socket.leaving=true;socket.close()}break;
      default:throw new Error("Unknown request.");
    }
    postMessage({id,value});
  }catch(e){postMessage({id,error:e.message})}
};
