# xnu-unkernel

Apple's **XNU kernel compiled to WebAssembly**, running Darwin/arm64
(Mach-O) user space on [kwemu](https://github.com/pithings/unkernel), an
AArch64 user-mode emulator, in Node.js and later in the browser.
The goal is to boot into an interactive `zsh` and run `neofetch`.

This follows [pithings/unkernel](https://github.com/pithings/unkernel)
(Linux) and [stass/freebsd-unkernel](https://github.com/stass/freebsd-unkernel)
(FreeBSD): the kernel is the real thing, ported as a new architecture
(`wasm`), and only the machine-dependent layer is new.

Project page: https://lakomoor.github.io/xnu-unkernel/

## Status

**Phase 0 (in progress):** making XNU's machine-independent code
compile for `wasm64`.

- [x] Build driver without XNU's make system (`scripts/kbuild.py`).
- [x] MIG built from Apple's open-source `bootstrap_cmds`.
- [x] Generated sources: MIG stubs, syscall tables, `ioconf.c`, version headers.
- [x] Section iteration (`__startup`, `kalloc_type` and others) works with `wasm-ld`.
- [ ] `osfmk/wasm` machine layer: 81 of 109 `osfmk/kern` files compile.
- [ ] bsd, libkern, iokit, then link.

See [PLAN.md](PLAN.md) for the design and the phases.

## Building (Linux or macOS, no Xcode)

Requirements: LLVM with wasm64 support (clang, wasm-ld, ld64.lld),
Zig 0.16, Node 24, Python 3, git, bison and flex.

```sh
sh scripts/fetch.sh          # XNU at xnu-12377.121.6 + patches/xnu, unkernel
sh scripts/build-mig.sh      # tools/mig/migcom
(cd unkernel && zig build -Dkwemu-jit=true)
LLVM=/path/to/llvm/bin python3 scripts/kbuild.py config gen compile
```

Compiler output goes to `build/kernel/logs/compile.log`.

## Layout

| Path | What |
| --- | --- |
| `patches/xnu/` | Our commits on top of XNU (branch `wasm` in `xnu-src/`) |
| `scripts/kbuild.py`, `scripts/kgen.py` | Config evaluation, code generation, compile |
| `scripts/conf/tags` | The `MASTER` config tags this kernel is built with |
| `scripts/export-patches.sh` | Regenerates `patches/xnu` from `xnu-src` |
| `docs/` | Project page (GitHub Pages) |

## License

The build scripts are BSD-2-Clause. XNU and the changes to it are under
the Apple Public Source License 2.0, as is XNU itself.
