#!/bin/sh
# SPDX-License-Identifier: BSD-2-Clause
# Stage the same kernel and rootfs used by Node for static hosting.
set -eu
root=$(cd "$(dirname "$0")/.." && pwd)
out=$root/build/pages
npm_dir=$root/web/node_modules/@xterm
mkdir -p "$out/vendor"
cp "$root/docs/index.html" "$root/web/console.js" "$root/web/worker.mjs" "$root/host/core.mjs" "$out/"
cp "$npm_dir/xterm/lib/xterm.js" "$npm_dir/xterm/css/xterm.css" "$npm_dir/addon-fit/lib/addon-fit.js" "$out/vendor/"
cp "$npm_dir/xterm/LICENSE" "$out/vendor/xterm-LICENSE"
cp "$npm_dir/addon-fit/LICENSE" "$out/vendor/addon-fit-LICENSE"
cp "$root/build/kernel/xnu.wasm" "$root/build/rootfs.cpio" "$out/"
echo "$out"
