# XNU unkernel: plan

Goal: Apple's XNU kernel compiled to one wasm module with a real MMU,
running Darwin/arm64 (Mach-O) user space on kwemu, unkernel's AArch64
user-mode emulator, in Node and later in browsers. Exit goal: boot to an
interactive `zsh` on the console and run `neofetch`.

The approach mirrors [stass/freebsd-unkernel](https://github.com/stass/freebsd-unkernel)
(FreeBSD) and [pithings/unkernel](https://github.com/pithings/unkernel)
(Linux): only the kernel side is new; kwemu, the `kw_emu.h` contract and
the JS host are reused.

## Constraints (owner's decisions, 2026-12-02)

1. **Real XNU** (`apple-oss-distributions/xnu`, tag `xnu-12377.121.6`),
   a new architecture `wasm`, not a Darwin personality on another kernel.
2. **User space built from source**, Mach-O arm64 (not arm64e, so no PAC),
   redistributable: no binaries, dyld cache or SDK from a Mac.
3. **No macOS needed to build.** Every step runs on a Linux host:
   LLVM (clang, wasm-ld, ld64.lld), Zig 0.16, Node 24, Python 3, and MIG
   from Apple's open-source `bootstrap_cmds`. Headers for user space come
   from the Darwin port of musl. The build uses no Apple SDK.
4. Node first, then the browser page, which must work like
   [stass.github.io/freebsd-unkernel](https://stass.github.io/freebsd-unkernel/):
   the kernel boots in a tab (Web Worker, JSPI + memory64, Chrome/Edge 137+),
   console in xterm.js, served from GitHub Pages without special headers.

## Layers

| Layer | Source | Notes |
| --- | --- | --- |
| kwemu | `unkernel/` as is (`zig build`, `libkwemu.a`, ABI 4) | AArch64 EL0; Sv48 page tables; events SYSCALL/FAULT/... |
| JS host | `host/core.mjs` | WASI console, clock, initrd and JSPI thread switching |
| XNU MI code | `xnu-src/` branch `wasm` | osfmk, bsd, libkern, iokit (C++), pexpert, security |
| XNU MD code | `xnu-src/osfmk/wasm`, `bsd/wasm`, `pexpert/wasm` | new; user ABI copied from arm64 |
| Build | `scripts/kbuild.py` | our own driver: parses `*/conf/files` + options, runs MIG and `makesyscalls.sh`, compiles with clang `--target=wasm64`, links with wasm-ld, lowers with Binaryen |
| User space | `userland/` | musl for Darwin, static Mach-O binaries, zsh, Bash, BusyBox and neofetch |

## Design notes

### Darwin/arm64 user ABI
- BSD syscalls: `svc #0x80`, number in x16 (> 0), args x0..x7, error =
  carry set + errno in x0; Mach traps: negative x16; machine-dependent
  calls (`thread_set_tsd_base`) x16 = 0x80000000. kwemu reports any SVC,
  the kernel reads x16.
- TLS: `tpidrro_el0` on real hardware. kwemu exposes `tpidr_el0` only, so
  our libc uses `tpidr_el0` (documented ABI difference; we build libc).
- Signals: arm64 `ucontext`/`mcontext` from XNU's `bsd/dev/arm64`, with
  a trampoline in the commpage-less sigreturn path (`sigreturn` syscall
  with the token as XNU does).
- Commpage: a read-only page mapped at `_COMM_PAGE64_BASE_ADDRESS` with
  version, ncpus, page size, time base fields; no PFZ.

### Host contract (fixed: this is what makes the browser page work)
`host/core.mjs` supplies memory64, JSPI thread switching and the WASI calls
used by the kernel for the console, clock, idle wait and initrd.
`host/node.mjs` connects it to a terminal. The browser runs the same host in
a Web Worker and connects it to xterm.js. GitHub Actions stages the console
and the two boot images for GitHub Pages.

### Kernel
- Kernel runs in the direct map (VA = PA = linear memory), like unkernel.
  The Mach VM's kernel map is backed by contiguous direct-mapped pages
  (flat KVA, as `VMALLOC_FLAT` / freebsd's `VM_KVA_FLAT`).
- A new pmap (`osfmk/wasm/pmap.c`) writes Sv48 user tables for kwemu;
  the kernel pmap is the identity map.
- Threads: each Mach thread has its own wasm stack; `machine_switch_context`
  calls the JSPI import `wasm_switch_to`, new threads start through the
  `ret_from_fork` export (`Call_continuation`).
- Interrupts polled at slice ends / idle (`wasm_host_irqs`), timer = a
  one-shot deadline against the host monotonic clock.
- Root fs: XNU has no in-kernel ramfs/tmpfs, so a small `kwramfs`
  (read-write, in memory, populated from the initrd cpio at boot) is added.
- IOKit and libkern C++ are compiled in (bsd init depends on them); the
  platform expert is a minimal wasm one.

### User space

The guest tools link statically against musl's Darwin ABI port.
`ld64.lld` emits a Mach-O executable which `scripts/macho-static.py` converts
to a static executable with an `LC_UNIXTHREAD` entry. A small PID 1 attaches
the console and restarts the zsh login shell when it exits.
