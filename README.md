# xnu-unkernel

Apple’s **XNU kernel compiled to WebAssembly**. Darwin/arm64 Mach-O programs run
on [kwemu](https://github.com/pithings/unkernel) and boot to an interactive
`zsh` with Bash, BusyBox and neofetch. The same kernel and root filesystem run
in Node.js and [in the browser](https://lakomoor.github.io/xnu-unkernel/).
The browser console requires WebAssembly JSPI and memory64 support.

## Run in Node.js

Extract the Node bundle from [Releases](https://github.com/LakoMoor/xnu-unkernel/releases)
and run it with Node.js 24.

```sh
node host/node.mjs
```

At the zsh prompt, try `uname -a` or `neofetch`. Press Ctrl-A then X to quit
the Node console. The guest filesystem is in memory and resets on reboot.

## Build from source

The build runs on Linux or macOS with LLVM 23 (`clang`, `clang++`, `wasm-ld`,
`ld64.lld` and the LLVM object tools), Binaryen 133, Zig 0.16.0, Node.js 24,
Python 3, a native C compiler, GNU make, bison, flex, git, curl, patch and tar.
The guest compiler targets Mach-O using an open-source musl sysroot and
compiler builtins built by Zig. The build needs no Apple SDK.

```sh
export LLVM=/path/to/llvm/bin
export SOURCE_DATE_EPOCH=$(git log -1 --format=%ct)
sh scripts/fetch.sh
sh scripts/build-mig.sh
(cd unkernel && zig build -Dkwemu-jit=true)
python3 scripts/kbuild.py
python3 scripts/build-userland.py
python3 scripts/smoke-node.py
```

Put `wasm-ld`, `ld64.lld` and `wasm-opt` on `PATH`, or point `WASMLD`, `LD64`
and `WASM_OPT` at their executables.

The output images are `build/kernel/xnu.wasm` and `build/rootfs.cpio`.
Compiler logs are under `build/kernel/logs` and `build/guest-ports`.

For the browser console, install its dependencies and serve the staged
files over HTTP.

```sh
npm ci --prefix web --ignore-scripts
sh scripts/build-pages.sh
python3 -m http.server 8765 --directory build/pages
```

Open [localhost:8765](http://localhost:8765/) and click **Boot**.

## Source layout

| Path | Contents |
| --- | --- |
| `patches/xnu/` | The wasm port of XNU 12377.121.6 |
| `patches/libpthread/`, `patches/musl/` | The in-kernel pthread kext and the Darwin ABI libc |
| `patches/busybox/`, `patches/neofetch/` | Guest program configuration and changes |
| `scripts/kbuild.py`, `scripts/kgen.py` | Kernel configuration, code generation, compiler and linker |
| `scripts/build-userland.py`, `scripts/rootfs.py` | Guest packages and initrd |
| `host/`, `web/`, `docs/` | Shared host, Node CLI and browser console |

[PLAN.md](PLAN.md) describes the design. This project follows the WebAssembly
kernel work in [pithings/unkernel](https://github.com/pithings/unkernel) and
[stass/freebsd-unkernel](https://github.com/stass/freebsd-unkernel).

## Licensing

The project’s build scripts, host code and original user-space programs
use BSD-2-Clause. The XNU port uses APSL-2.0. Third-party sources retain
their upstream licenses. The distribution includes a corresponding source
archive with upstream sources, patches and build scripts.
