"use strict";
// One private WebAssembly instance per CPU. Only the bounded operands for
// this row slice enter the pool. No local jobs, storage or mailbox commands.
const block = 512 * 512;
let kernel;
onmessage = ({data}) => {
  if (!kernel) {
    const pages = data.mib * 16;
    const memory = new WebAssembly.Memory({initial: pages, maximum: pages});
    const bytes = Uint8Array.from(atob("__KERNEL__"), c => c.charCodeAt(0));
    kernel = new WebAssembly.Instance(new WebAssembly.Module(bytes), {env:{memory}}).exports;
    kernel.init();
    postMessage({bytes:kernel.memory.buffer.byteLength});
    return;
  }
  const {op, m, n, k, left, right} = data;
  const pool = new Float32Array(kernel.memory.buffer, kernel.pool(), block*3);
  pool.set(left);
  pool.set(right, block);
  if (kernel.calculate(op, m, n, k) !== 0) throw new Error("Invalid tile");
  const result = pool.slice(2*block, 2*block + m*n);
  if (!result.every(Number.isFinite)) throw new Error("Non-finite result");
  postMessage(result, [result.buffer]);
};
