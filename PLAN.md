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
   from XNU itself and Apple's open-source Libc (APSL), never from an SDK.
4. Node first, then the browser page, which must work like
   [stass.github.io/freebsd-unkernel](https://stass.github.io/freebsd-unkernel/):
   the kernel boots in a tab (Web Worker, JSPI + memory64, Chrome/Edge 137+),
   console in xterm.js, served from GitHub Pages without special headers.

## Layers

| Layer | Source | Notes |
| --- | --- | --- |
| kwemu | `unkernel/` as is (`zig build`, `libkwemu.a`, ABI 4) | AArch64 EL0; Sv48 page tables; events SYSCALL/FAULT/... |
| JS host | `unkernel/js/core` | WASI subset + `unkernel.*` imports; banner export generalised |
| XNU MI code | `xnu-src/` branch `wasm` | osfmk, bsd, libkern, iokit (C++), pexpert, security |
| XNU MD code | `xnu-src/osfmk/wasm`, `bsd/wasm`, `pexpert/wasm` | new; user ABI copied from arm64 |
| Build | `scripts/kbuild.py` | our own driver: parses `*/conf/files` + options, runs MIG and `makesyscalls.sh`, compiles with clang `--target=wasm64`, links with wasm-ld, lowers with Binaryen |
| User space | `userland/` | mini libc (Apple Libc sources + our syscall stubs), mini dyld, zsh, bash, neofetch, a few BSD tools |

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
The kernel speaks unkernel's host contract unchanged, the way
freebsd-unkernel's does, so `unkernel/js/core` (Node) and `unkernel/js/web`
(browser) host it without changes:
- exports `_start`, `ret_from_fork`, `kw_resume`, `wasm_host_irqs`,
  a banner, `_end`, `__heap_base`; memory imported;
- imports: WASI preview1 (console on fd 0/1, clock, `poll_oneoff` for idle),
  `wasm_switch_to` (JSPI), and the `unkernel.*` / `wasm_driver_*` device
  imports with the same IRQ bit numbers (block, console size, later net);
- `wasm_dump_stacktrace` for panics.

The page (`web/`, Vite + xterm.js) mirrors freebsd-unkernel's `web/`: it
imports unkernel's SDK from source, fetches `kernel.wasm` and the root image
relative to the page, and `scripts/deploy-pages.sh` publishes the built
site to the `gh-pages` branch (kernel only from committed, public sources).
The project page in `docs/` is replaced by the boot page at that point.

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
- `ld64.lld` cannot make static executables (`-static` is ignored), so
  every binary is a normal PIE with `LC_LOAD_DYLINKER`, and we ship a small
  `/usr/lib/dyld` (rebases + binds against our `libSystem.B.dylib`).

## Phases

0. Toolchain spike: MIG + generated sources, MI files compile for wasm64,
   list of undefined MD symbols at link.
1. Kernel boots to `bsd_init` / mountroot under Node (no user space).
2. User space on kwemu: mini dyld + libc, `/sbin/launchd` stand-in runs a
   static test; fork/exec/signals/mmap.
3. zsh interactive on the console; bash + neofetch.
4. Browser page on GitHub Pages (the same kernel and root image; the page
   is brought up as soon as phase 1 prints a boot log under Node, since
   the browser host is the same SDK).
