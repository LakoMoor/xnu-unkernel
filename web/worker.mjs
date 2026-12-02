// SPDX-License-Identifier: BSD-2-Clause
import { Machine } from './core.mjs';

let machine;
const pendingInput = [];
const status = (text) => postMessage({ type: 'status', text });

async function readImage(name) {
  const response = await fetch(new URL(name, import.meta.url));
  if (!response.ok) throw new Error(`${name}: HTTP ${response.status}`);
  return response.arrayBuffer();
}

async function boot() {
  const [kernel, initrd] = await Promise.all([readImage('xnu.wasm'), readImage('rootfs.cpio')]);
  status('Starting XNU…');
  machine = new Machine({
    kernel,
    initrd: new Uint8Array(initrd),
    write: (_, data) => postMessage({ type: 'output', data }, [data.buffer]),
    exit: (code) => postMessage({ type: 'exit', code }),
    log: (text) => postMessage({ type: 'log', text }),
  });
  for (const data of pendingInput.splice(0)) machine.input(data);
  await machine.boot();
  status('Console connected');
}

onmessage = ({ data: message }) => {
  if (message.type === 'boot') {
    boot().catch((error) => postMessage({ type: 'error', text: error.message }));
  } else if (message.type === 'input') {
    if (machine) machine.input(message.data);
    else pendingInput.push(message.data);
  }
};
