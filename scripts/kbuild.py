#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause
"""Build XNU for wasm64 without XNU's make system or any Apple tool.

Steps (run all by default, or name them):
  config   evaluate config/MASTER* for the wasm tags, select each
           component's sources from <comp>/conf/files{,.wasm}, write the
           option headers and meta_features.h
  gen      MIG stubs, BSD syscall tables, other generated sources
  compile  compile every selected source (parallel); failures -> log
  link     wasm-ld + wasm-opt lowering

Environment: XNU_SRC (default xnu-src), KOUT (default build/kernel),
LLVM (directory with clang, wasm-ld; default: from PATH), JOBS.
"""
import os, re, sys, shlex, subprocess, shutil, json, concurrent.futures as cf

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.abspath(os.environ.get("XNU_SRC", os.path.join(ROOT, "xnu-src")))
OUT = os.path.abspath(os.environ.get("KOUT", os.path.join(ROOT, "build", "kernel")))
LLVM = os.environ.get("LLVM", "")
JOBS = int(os.environ.get("JOBS", os.cpu_count() or 4))
MIGCOM = os.environ.get("MIGCOM", os.path.join(ROOT, "tools", "mig", "migcom"))
CONF = os.path.join(ROOT, "scripts", "conf")

COMPONENTS = ["osfmk", "bsd", "libkern", "iokit", "pexpert", "security", "san", "libsa"]
MACHINE = "wasm"


def tool(name):
    return os.path.join(LLVM, name) if LLVM else (shutil.which(name) or name)


CLANG = tool("clang")
CLANGXX = tool("clang++")
WASMLD = os.environ.get("WASMLD") or (tool("wasm-ld") if LLVM and os.path.exists(tool("wasm-ld"))
                                       else shutil.which("wasm-ld") or "wasm-ld")
# Built in like a kext: the kernel half of libpthread (pthread.kext).
PTHREAD_SRC = os.path.abspath(os.environ.get("PTHREAD_SRC", os.path.join(ROOT, "tools", "libpthread")))
PTHREAD_SRCS = ["kern/kern_init.c", "kern/kern_support.c", "kern/kern_synch.c"]
KWEMU = os.environ.get("KWEMU", os.path.join(ROOT, "unkernel", "zig-out", "lib", "libkwemu.a"))


# ---------------------------------------------------------------- config

def read_tags():
    tags = set()
    with open(os.path.join(CONF, "tags")) as f:
        for line in f:
            line = line.split("#", 1)[0]
            tags.update(line.split())
    return tags


def selected(line, tags):
    """MASTER selection: '# <a,b>' picks the line if a or b is set,
    '# <!a,b>' if neither is; untagged lines are always picked."""
    m = re.search(r"<([^<>]*)>\s*$", line)
    if not m:
        return True
    spec = m.group(1).strip()
    neg = spec.startswith("!")
    names = [s for s in spec.lstrip("!").split(",") if s]
    hit = any(n in tags for n in names)
    return not hit if neg else hit


def parse_master(tags):
    options = {}       # NAME -> value or None
    pseudo = {}        # name -> count
    makeoptions = {}
    for fn in ["MASTER", "MASTER." + MACHINE]:
        path = os.path.join(SRC, "config", fn)
        with open(path) as f:
            for raw in f:
                if raw.lstrip().startswith("#") or not raw.strip():
                    continue
                if not selected(raw.rstrip("\n"), tags):
                    continue
                body = shlex.split(raw.split("#", 1)[0])
                if not body:
                    continue
                kw = body[0]
                if kw == "options":
                    for opt in body[1:]:
                        if "=" in opt:
                            k, v = opt.split("=", 1)
                            options[k] = v
                        else:
                            options[opt] = None
                elif kw == "pseudo-device":
                    cnt = int(body[2]) if len(body) > 2 and body[2].isdigit() else 1
                    init = body[body.index("init") + 1] if "init" in body else None
                    pseudo[body[1]] = [cnt, init]
                elif kw == "makeoptions":
                    makeoptions[body[1]] = " ".join(body[3:]).strip('"')
    return options, pseudo, makeoptions


def parse_files(comp, options, pseudo):
    """Return (sources, headers) for a component, following
    SETUP/config/mkmakefile.c: 'optional a b' needs every word; 'not'
    toggles; OPTIONS/x makes x.h; a file on a pseudo-device makes its
    count header."""
    present = {k.lower() for k, v in options.items() if v is None}
    sources, headers = [], {}
    for fn in ["files", "files." + MACHINE]:
        path = os.path.join(SRC, comp, "conf", fn)
        if not os.path.exists(path):
            continue
        with open(path) as f:
            for raw in f:
                line = raw.split("#", 1)[0].split()
                if not line:
                    continue
                name, kind, words = line[0], line[1], line[2:]
                ok = True
                needs = None
                if kind == "optional":
                    neg = False
                    nreq = 0
                    for w in words:
                        if w == "not":
                            neg = not neg
                            continue
                        if w in ("xnu-library",) or w.startswith("bound-checks"):
                            continue
                        if w in ("device-driver", "profiling-routine"):
                            continue
                        nreq += 1
                        if nreq == 1:
                            needs = w
                        have = w in present or (w in pseudo)
                        if neg == have:
                            ok = False
                    if name.startswith("OPTIONS/") or name.startswith(comp + "/OPTIONS/"):
                        hname = name.rsplit("/", 1)[1]
                        n = 1 if (hname in present or hname in pseudo) else 0
                        if hname in pseudo:
                            n = pseudo[hname][0]
                        headers.setdefault(hname, {})[hname.upper()] = n
                        continue
                    # SETUP/config/mkheaders.c: <needs>.h gets N<NEEDS>, the
                    # pseudo-device count (1 if it has none), else 0
                    if needs:
                        n = (pseudo[needs][0] or 1) if needs in pseudo else 0
                        headers.setdefault(needs, {})["N" + needs.upper()] = n
                if ok and not name.startswith("OPTIONS/"):
                    sources.append(name)
    return sources, headers


def step_config():
    tags = read_tags()
    options, pseudo, makeopts = parse_master(tags)
    state = {"options": options, "pseudo": pseudo, "comps": {}}
    for comp in COMPONENTS:
        srcs, hdrs = parse_files(comp, options, pseudo)
        d = os.path.join(OUT, comp)
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "meta_features.h"), "w") as mf:
            for h, n in sorted(hdrs.items()):
                with open(os.path.join(d, h + ".h"), "w") as hf:
                    for macro, v in sorted(n.items()):
                        hf.write("#define %s %d\n" % (macro, v))
                mf.write("#include <%s.h>\n" % h)
        # files are relative to SRC (osfmk/...) or to the component (./x)
        fixed = []
        for s in srcs:
            if s.startswith("./"):
                s = comp + "/" + s[2:]
            fixed.append(s)
        if comp == "libkern":
            # config/version.c.template, filled in by kgen (newvers.pl)
            fixed.append("libkern/version.c")
        state["comps"][comp] = fixed
    if os.path.isdir(os.path.join(PTHREAD_SRC, "kern")):
        state["comps"]["pthread"] = ["libpthread/" + x for x in PTHREAD_SRCS]
    else:
        print("config: %s missing (scripts/fetch.sh): no pthread.kext" % PTHREAD_SRC)
    with open(os.path.join(OUT, "config.json"), "w") as f:
        json.dump(state, f, indent=1)
    n = sum(len(v) for v in state["comps"].values())
    print("config: %d options, %d pseudo-devices, %d sources" % (len(options), len(pseudo), n))


def load_state():
    with open(os.path.join(OUT, "config.json")) as f:
        return json.load(f)


# ---------------------------------------------------------------- flags

COMP_FLAGS = {
    "osfmk": ["-DMACH_KERNEL_PRIVATE", "-DMACH_KERNEL", "-I" + SRC + "/libsa"],
    "bsd": ["-DDRIVER_PRIVATE", "-D_KERNEL_BUILD", "-DKERNEL_BUILD", "-DMACH_KERNEL",
            "-DBSD_BUILD", "-DBSD_KERNEL_PRIVATE", "-DLP64_DEBUG=0", "-DNFSCLIENT"],
    "libkern": ["-DLIBKERN_KERNEL_PRIVATE", "-DOSALLOCDEBUG=1"],
    "iokit": ["-DDRIVER_PRIVATE", "-DIOKIT_KERNEL_PRIVATE", "-DDRIVERKIT_PRIVATE=1",
              "-DIOMATCHDEBUG=1", "-DIOALLOCDEBUG=1", "-DPRIVATE_WIFI_ONLY=1", "-DIOASSERT=0"],
    "pexpert": ["-DPEXPERT_KERNEL_PRIVATE"],
    "security": ["-DBSD_KERNEL_PRIVATE", "-I" + SRC],
    "san": [],
    "libsa": ["-DLIBSA_KERNEL_PRIVATE"],
}


def option_defines(state):
    out = []
    for k, v in sorted(state["options"].items()):
        out.append("-D%s=%s" % (k, v) if v is not None else "-D%s=1" % k)
    return out


def includes(comp):
    gen = os.path.join(OUT, "gen")
    inc = ["-I" + os.path.join(OUT, comp), "-I" + os.path.join(gen, "kmig", comp),
           "-I" + os.path.join(gen, comp),
           "-I" + os.path.join(SRC, comp)]
    for c, sub in [("osfmk", ""), ("bsd", ""), ("libkern", ""), ("iokit", ""),
                   ("pexpert", ""), ("libsa", ""), ("san", "")]:
        inc.append("-I" + os.path.join(gen, c))
        inc.append("-I" + os.path.join(SRC, c, sub))
    inc.append("-I" + os.path.join(gen, "export"))
    inc.append("-I" + os.path.join(SRC, "osfmk", "wasm", "sdk"))
    inc.append("-I" + os.path.join(SRC, "osfmk", "libsa"))
    inc.append("-I" + os.path.join(SRC, "EXTERNAL_HEADERS"))
    inc.append("-I" + SRC)
    return inc


def cflags(state, comp, cxx):
    f = ["--target=wasm64-unknown-unknown", "-ffreestanding", "-nostdlibinc",
         "-mbulk-memory", "-msign-ext", "-mnontrapping-fptoint", "-mmutable-globals",
         "-O2", "-fno-builtin", "-fno-common", "-ftrivial-auto-var-init=zero",
         "-fsigned-bitfields", "-fno-strict-aliasing", "-fno-c++-static-destructors",
         "-ferror-limit=20", "-w", "-fblocks",
         "-DAPPLE", "-DKERNEL", "-DKERNEL_PRIVATE", "-DXNU_KERNEL_PRIVATE", "-DPRIVATE",
         "-D__MACHO__=1", "-Dvolatile=__volatile", "-DXNU_KERN_EVENT_DATA_IS_VLA",
         "-DCURRENT_MACHINE_CONFIG_LC=wasm", "-DOS_FIREHOSE_SPI=1", "-DXNU_PLATFORM_MacOSX", "-DXNU_TARGET_OS_OSX", "-D__APPLE__", "-D__ENVIRONMENT_MAC_OS_X_VERSION_MIN_REQUIRED__=260000", "-DLP64",
         "-DPAGE_SIZE_FIXED", "-Dwasm", "-DWASM", "-D__WASM__",
         "-include", "wasm/wasm_platform.h", "-include", "meta_features.h"]
    if comp == "pthread":
        # pthread.kext: libpthread's xcodescripts/kext.xcconfig.  A kext
        # sees the installed headers, whose XNU_KERNEL_PRIVATE parts unifdef
        # removed: so not XNU_KERNEL_PRIVATE here.
        f = [x for x in f if x != "-DXNU_KERNEL_PRIVATE"]
        # its own namespace on a Mac: globals the kernel has too
        f += ["-Dpthread_kern=pthread_kext_kern", "-Dcurrent_uthread=pthread_kext_current_uthread"]
        # config/*.exports aliases a kext links against (wasm-ld has none)
        f += ["-D%s=%s_external" % (n, n) for n in
              ("vm_fault",
               "mach_vm_allocate", "mach_vm_deallocate", "mach_vm_map")]
        f += ["-Wno-int-conversion", "-Wno-incompatible-function-pointer-types",
              "-Wno-incompatible-pointer-types"]
        f += ["-D__PTHREAD_EXPOSE_INTERNALS__", "-DABSOLUTETIME_SCALAR_TYPE", "-DNEEDS_SCHED_CALL_T"]
        f += option_defines(state) + ["-I" + PTHREAD_SRC, "-I" + os.path.join(PTHREAD_SRC, "private"),
                                      "-I" + os.path.join(PTHREAD_SRC, "include")] + includes("bsd")
        return f
    f += option_defines(state) + COMP_FLAGS.get(comp, []) + includes(comp)
    if cxx:
        f += ["-std=gnu++2b", "-fno-exceptions", "-fno-rtti", "-fsized-deallocation",
              "-fno-threadsafe-statics"]
    return f


# ---------------------------------------------------------------- compile

def obj_path(src):
    return os.path.join(OUT, "obj", re.sub(r"\.(c|cpp|s|S)$", ".o", src))


def file_flags(src):
    """Per-file flags XNU's conf/Makefile.template files add."""
    f = []
    d, base = os.path.split(src)
    if d in ("osfmk/vm", "bsd/vm") or src == "bsd/kern/kern_mman.c":
        f.append("-DVM_UNSAFE_TYPES")
    if d.startswith("osfmk/corecrypto"):
        f.append("-I" + os.path.join(SRC, "EXTERNAL_HEADERS", "corecrypto"))
    return f


def compile_one(args):
    state, comp, src = args
    path = os.path.join(SRC, src)
    if src.startswith("libpthread/"):
        path = os.path.join(PTHREAD_SRC, src[len("libpthread/"):])
    if not os.path.exists(path):
        path = os.path.join(OUT, "gen", src)
    if not os.path.exists(path):
        path = os.path.join(OUT, "gen", "kmig", src)
    obj = obj_path(src)
    os.makedirs(os.path.dirname(obj), exist_ok=True)
    cxx = src.endswith(".cpp")
    if src.endswith(".s"):
        return src, 0, "skip (asm)"
    fl = cflags(state, comp, cxx) + file_flags(src)
    if src.endswith(".S"):
        fl = [f for f in fl if not f.startswith(("-W", "-f", "-std"))]
    cmd = [CLANGXX if cxx else CLANG] + fl + ["-c", path, "-o", obj]
    p = subprocess.run(cmd, cwd=os.path.join(OUT, "bsd" if comp == "pthread" else comp), capture_output=True, text=True)
    return src, p.returncode, p.stderr


def step_compile(only=None):
    state = load_state()
    work = []
    for comp, srcs in state["comps"].items():
        for s in srcs:
            if only and not any(o in s for o in only):
                continue
            work.append((state, comp, s))
    logd = os.path.join(OUT, "logs")
    os.makedirs(logd, exist_ok=True)
    ok = bad = 0
    failed = []
    with cf.ThreadPoolExecutor(JOBS) as ex, open(os.path.join(logd, "compile.log"), "w") as log:
        for src, rc, err in ex.map(compile_one, work):
            if rc == 0:
                ok += 1
            else:
                bad += 1
                failed.append(src)
                log.write("==== %s\n%s\n" % (src, err))
    with open(os.path.join(logd, "failed.txt"), "w") as f:
        f.write("\n".join(failed) + "\n")
    print("compile: %d ok, %d failed (logs/compile.log)" % (ok, bad))
    if not work:
        sys.exit("compile: no sources matched")
    if bad:
        sys.exit(1)


# The host contract (unkernel js/core/kernel.ts): env.memory (memory64)
# imported, _start / ret_from_fork / wasm_host_irqs / __heap_base exported.
# Functions the kernel never defines become imports the host stubs.
EXPORTS = ["_start", "ret_from_fork", "wasm_host_irqs", "__heap_base", "_end", "version"]


def step_link():
    state = load_state()
    objs = []
    for comp, srcs in state["comps"].items():
        for s in srcs:
            if s.endswith(".s"):
                continue
            o = obj_path(s)
            if os.path.exists(o) and o not in objs:
                objs.append(o)
    out = os.path.join(OUT, "xnu.wasm")
    rsp = os.path.join(OUT, "link.rsp")
    with open(rsp, "w") as f:
        f.write("\n".join(objs) + "\n")
    cmd = [WASMLD, "-m", "wasm64", "--import-memory", "--allow-undefined",
           "--no-entry", "--stack-first", "-z", "stack-size=65536",
           "--error-limit=0"]
    for e in EXPORTS:
        cmd += ["--export-if-defined=" + e]
    cmd += ["@" + rsp]
    if os.path.exists(KWEMU):
        cmd.append(KWEMU)
    cmd += ["-o", out]
    p = subprocess.run(cmd, capture_output=True, text=True)
    logd = os.path.join(OUT, "logs")
    os.makedirs(logd, exist_ok=True)
    with open(os.path.join(logd, "link.log"), "w") as f:
        f.write(p.stdout + p.stderr)
    if p.returncode == 0:
        # A call through a function pointer of another type traps on wasm
        # (call_indirect checks the signature); XNU does that a lot
        # (continuations, sysent, cdevsw, vnop tables).  Binaryen's
        # fpcast-emu makes every indirect call use one uniform signature.
        wopt = os.environ.get("WASM_OPT") or shutil.which("wasm-opt")
        if not wopt:
            print("link: wasm-opt (binaryen) not found: needed for --fpcast-emu")
            return 1
        q = subprocess.run([wopt, "-g", "--enable-bulk-memory", "--enable-sign-ext",
                            "--enable-mutable-globals", "--enable-nontrapping-float-to-int",
                            "--enable-memory64", "--fpcast-emu",
                            "--pass-arg=max-func-params@20", out, "-o", out],
                           capture_output=True, text=True)
        with open(os.path.join(logd, "link.log"), "a") as f:
            f.write(q.stdout + q.stderr)
        if q.returncode:
            print("link: wasm-opt --fpcast-emu failed, logs/link.log")
            return q.returncode
    print("link: %s (%d objects) rc=%d, logs/link.log" % (out, len(objs), p.returncode))
    return p.returncode


def main():
    steps = sys.argv[1:]
    if not steps:
        steps = ["config", "gen", "compile", "link"]
    only = None
    if "compile" in steps and steps.index("compile") + 1 < len(steps):
        end = steps.index("compile") + 1
        if steps[end:] != ["link"]:
            only = steps[end:]
            steps = steps[:end]
    for s in steps:
        if s == "config":
            step_config()
        elif s == "gen":
            import kgen
            kgen.run(SRC, OUT, load_state(), CLANG, MIGCOM, cflags)
        elif s == "compile":
            step_compile(only)
        elif s == "link":
            sys.exit(step_link())
        else:
            sys.exit("unknown step " + s)


if __name__ == "__main__":
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    main()
