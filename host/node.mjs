#!/usr/bin/env node
// SPDX-License-Identifier: BSD-2-Clause
// Boot XNU/wasm in Node:
//   node host/node.mjs [-m MB] [-i initrd.cpio] [-k xnu.wasm] [--seed N] [-- boot-args...]
// The terminal is the console (raw mode); Ctrl-A x quits, Ctrl-A Ctrl-A sends Ctrl-A.
import fs from 'node:fs';
import path from 'node:path';
import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { Machine } from './core.mjs';

// JSPI is behind a flag in some Node versions: re-exec with it
if (typeof WebAssembly.Suspending !== 'function') {
  const r = spawnSync(process.execPath, ['--experimental-wasm-jspi', ...process.execArgv,
    fileURLToPath(import.meta.url), ...process.argv.slice(2)], { stdio: 'inherit' });
  process.exit(r.status ?? 1);
}

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const args = process.argv.slice(2);
let memMB = 256, kernel = path.join(root, 'build/kernel/xnu.wasm');
let initrd = path.join(root, 'build/rootfs.cpio'), seed, boot = [];
for (let i = 0; i < args.length; i++) {
  const a = args[i];
  if (a === '-m') memMB = +args[++i];
  else if (a === '-i') initrd = args[++i];
  else if (a === '-k') kernel = args[++i];
  else if (a === '--seed') seed = +args[++i];
  else if (a === '--') { boot = args.slice(i + 1); break; }
  else if (a === '-h' || a === '--help') {
    console.log('usage: node host/node.mjs [-m MB] [-i initrd.cpio] [-k xnu.wasm] [--seed N] [-- boot-args...]');
    process.exit(0);
  } else boot.push(a);
}
for (const f of [kernel, initrd]) {
  if (!fs.existsSync(f)) { console.error(`xnu: ${f}: not found (see README: build or download a release)`); process.exit(1); }
}

const tty = process.stdin.isTTY;
const restore = () => { if (tty) process.stdin.setRawMode(false); };
const m = new Machine({
  kernel: fs.readFileSync(kernel),
  initrd: new Uint8Array(fs.readFileSync(initrd)),
  memMB, seed,
  bootargs: boot.join(' '),
  write: (fd, b) => { try { fs.writeSync(fd === 2 ? 2 : 1, b); } catch {} },
  exit: (c) => { restore(); process.exit(c); },
  log: (s) => process.stderr.write(s + '\n'),
});

if (tty) process.stdin.setRawMode(true);
let ctrlA = false;
process.stdin.on('data', (d) => {
  if (tty) {
    const out = [];
    for (const c of d) {
      if (ctrlA) {
        ctrlA = false;
        if (c === 0x78 || c === 0x18) { restore(); process.stdout.write('\r\n[xnu: quit]\r\n'); process.exit(0); }
        out.push(c);
      } else if (c === 0x01) ctrlA = true;
      else out.push(c);
    }
    if (out.length) m.input(new Uint8Array(out));
  } else {
    m.input(new Uint8Array(d));
  }
});
process.stdin.on('end', () => m.endInput());
process.stdin.on('error', () => {});
process.on('exit', restore);

m.boot().catch((e) => { restore(); console.error(e); process.exit(1); });
