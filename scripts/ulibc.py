#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause
"""Build the user-space C library: musl ported to XNU's Darwin/arm64 ABI
(tools/musl, branch "darwin"), as Mach-O objects, into a sysroot:

    build/userland/sysroot/include      headers
    build/userland/sysroot/lib/libc.a   (libm, libpthread... are in it)
    build/userland/sysroot/lib/crt1.o

A source src/DIR/NAME.c is replaced by src/DIR/darwin/NAME.{c,s,S} when
there is one, else by the C file in src/DIR/aarch64/ (musl's AArch64
assembly is ELF; the port's own lives in the darwin dirs).

    ulibc.py [-j N] [--keep-going]
"""
import argparse
import concurrent.futures
import os
import re
import shutil
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MUSL = os.path.join(ROOT, "tools", "musl")
OUT = os.path.join(ROOT, "build", "userland", "musl")
SYSROOT = os.path.join(ROOT, "build", "userland", "sysroot")
LLVM = os.environ.get("LLVM", "/opt/homebrew/opt/llvm/bin")
CC = os.path.join(LLVM, "clang")
AR = os.path.join(LLVM, "llvm-ar")
OBJCOPY = os.path.join(LLVM, "llvm-objcopy")
TARGET = "arm64-apple-macos11"

# not for XNU (or not yet): Linux interfaces, the dynamic linker, SysV IPC
EXCLUDE_DIRS = {"ldso", "linux", "ipc", "mq", "aio"}
# what of src/linux works on XNU too (same syscall, or a darwin override)
LINUX_KEEP = {"wait3", "wait4", "flock", "chroot", "setgroups", "utimes", "settimeofday"}
EXCLUDE = {
    # Linux-only or replaced as a whole
    "src/env/__libc_start_main.c" if False else "",
}

CFLAGS = [
    "--target=" + TARGET, "-std=c99", "-nostdinc", "-ffreestanding",
    "-frounding-math", "-fno-stack-protector", "-fno-unwind-tables",
    "-fno-asynchronous-unwind-tables", "-ffunction-sections", "-fdata-sections",
    "-O2", "-g0", "-D_XOPEN_SOURCE=700", "-Wno-unused-command-line-argument",
    "-Werror=implicit-function-declaration", "-Werror=implicit-int",
    "-Werror=pointer-sign", "-Werror=pointer-arith", "-Wno-shift-op-parentheses",
    "-Wno-bitwise-op-parentheses", "-Wno-logical-op-parentheses",
    "-Wno-string-plus-int", "-Wno-dangling-else", "-Wno-unknown-pragmas",
    "-Wno-ignored-attributes", "-Wno-incompatible-library-redeclaration",
    "-Wno-builtin-requires-header", "-mno-outline-atomics",
]


def gen_headers():
    inc = os.path.join(OUT, "include", "bits")
    os.makedirs(inc, exist_ok=True)
    os.makedirs(os.path.join(OUT, "src", "internal"), exist_ok=True)
    # alltypes.h: musl's tools/mkalltypes.sed, in Python
    text = open(os.path.join(MUSL, "arch", "darwin", "bits", "alltypes.h.in")).read() + \
        open(os.path.join(MUSL, "include", "alltypes.h.in")).read()
    out = []
    for line in text.splitlines():
        m = re.match(r'^TYPEDEF (.*) ([^ ]*);$', line)
        if m:
            t, n = m.groups()
            out += ["#if defined(__NEED_%s) && !defined(__DEFINED_%s)" % (n, n),
                    "typedef %s %s;" % (t, n), "#define __DEFINED_%s" % n, "#endif", ""]
            continue
        m = re.match(r'^STRUCT * ([^ ]*) (.*);$', line)
        if m:
            n, body = m.groups()
            out += ["#if defined(__NEED_struct_%s) && !defined(__DEFINED_struct_%s)" % (n, n),
                    "struct %s %s;" % (n, body), "#define __DEFINED_struct_%s" % n, "#endif", ""]
            continue
        m = re.match(r'^UNION * ([^ ]*) (.*);$', line)
        if m:
            n, body = m.groups()
            out += ["#if defined(__NEED_union_%s) && !defined(__DEFINED_union_%s)" % (n, n),
                    "union %s %s;" % (n, body), "#define __DEFINED_union_%s" % n, "#endif", ""]
            continue
        out.append(line)
    write_if_changed(os.path.join(inc, "alltypes.h"), "\n".join(out) + "\n")
    sc = open(os.path.join(MUSL, "arch", "darwin", "bits", "syscall.h.in")).read()
    sc += "".join(l.replace("__NR_", "SYS_") + "\n" for l in sc.splitlines() if l.startswith("#define __NR_"))
    write_if_changed(os.path.join(inc, "syscall.h"), sc)
    write_if_changed(os.path.join(OUT, "src", "internal", "version.h"), '#define VERSION "1.2.5-xnu"\n')


def write_if_changed(path, text):
    if os.path.exists(path) and open(path).read() == text:
        return
    with open(path, "w") as f:
        f.write(text)


def sources():
    srcs = []
    src = os.path.join(MUSL, "src")
    for d in sorted(os.listdir(src)):
        dp = os.path.join(src, d)
        if not os.path.isdir(dp) or d in ("include", "internal"):
            continue
        if d in EXCLUDE_DIRS:
            if d == "linux":
                srcs += [os.path.join(dp, n + ".c") for n in sorted(LINUX_KEEP)]
            continue
        darwin = os.path.join(dp, "darwin")
        aarch = os.path.join(dp, "aarch64")
        names = {}
        for f in sorted(os.listdir(dp)):
            if f.endswith(".c"):
                names[f[:-2]] = os.path.join(dp, f)
        if os.path.isdir(aarch):
            for f in sorted(os.listdir(aarch)):
                base, ext = os.path.splitext(f)
                if ext == ".c":
                    names[base] = os.path.join(aarch, f)
                # (ELF assembly is not usable: the generic C file stays)
        if d == "malloc":
            for f in sorted(os.listdir(os.path.join(dp, "mallocng"))):
                if f.endswith(".c"):
                    names["mallocng/" + f[:-2]] = os.path.join(dp, "mallocng", f)
        if os.path.isdir(darwin):
            for f in sorted(os.listdir(darwin)):
                base, ext = os.path.splitext(f)
                if ext in (".c", ".s", ".S"):
                    names[base] = os.path.join(darwin, f)
        for base, p in sorted(names.items()):
            if p is None:
                print("ulibc: %s/%s: AArch64 assembly without a darwin port, skipped" % (d, base))
                continue
            srcs.append(p)
    # internal objects
    for f in sorted(os.listdir(os.path.join(src, "internal"))):
        if f.endswith(".c"):
            p = os.path.join(src, "internal", "darwin", f)
            srcs.append(p if os.path.exists(p) else os.path.join(src, "internal", f))
    return srcs


def includes():
    return ["-I" + os.path.join(MUSL, "arch", "darwin"), "-I" + os.path.join(MUSL, "arch", "generic"),
            "-I" + os.path.join(OUT, "src", "internal"), "-I" + os.path.join(MUSL, "src", "include"),
            "-I" + os.path.join(MUSL, "src", "internal"), "-I" + os.path.join(OUT, "include"),
            "-I" + os.path.join(MUSL, "include")]


def obj_for(src):
    rel = os.path.relpath(src, MUSL)
    return os.path.join(OUT, "obj", os.path.splitext(rel)[0] + ".o")


def compile_one(src):
    obj = obj_for(src)
    if os.path.exists(obj) and os.path.getmtime(obj) >= os.path.getmtime(src) and \
            os.path.getmtime(obj) >= STAMP:
        return src, 0, ""
    os.makedirs(os.path.dirname(obj), exist_ok=True)
    cmd = [CC] + CFLAGS + includes() + ["-c", src, "-o", obj]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode == 0 and src.endswith(".c"):
        # Mach-O has no weak aliases: the asm alias of weak_alias() is made weak here
        names = re.findall(r'\bweak_alias\s*\(\s*\w+\s*,\s*(\w+)\s*\)', open(src).read())
        if names:
            w = subprocess.run([OBJCOPY] + ["--weaken-symbol=_" + n for n in names] + [obj],
                               capture_output=True, text=True)
            if w.returncode:
                return src, w.returncode, w.stderr
    return src, r.returncode, r.stderr


def newest_header():
    t = 0
    for base in ("include", "arch/darwin", "arch/generic", "src/include", "src/internal"):
        for dp, _, fs in os.walk(os.path.join(MUSL, base)):
            for f in fs:
                if f.endswith(".h") or f.endswith(".in"):
                    t = max(t, os.path.getmtime(os.path.join(dp, f)))
    return max(t, os.path.getmtime(__file__))


def install_headers():
    inc = os.path.join(SYSROOT, "include")
    # copied over what is there: ports (ncurses...) install headers here too
    shutil.copytree(os.path.join(MUSL, "include"), inc, dirs_exist_ok=True,
                    ignore=shutil.ignore_patterns("*.in"))
    bits = os.path.join(inc, "bits")
    os.makedirs(bits, exist_ok=True)
    for d in (os.path.join(MUSL, "arch", "generic", "bits"), os.path.join(MUSL, "arch", "darwin", "bits"),
              os.path.join(OUT, "include", "bits")):
        for f in os.listdir(d):
            if f.endswith(".h"):
                shutil.copy(os.path.join(d, f), os.path.join(bits, f))


def main():
    global STAMP
    ap = argparse.ArgumentParser()
    ap.add_argument("-j", type=int, default=os.cpu_count())
    ap.add_argument("--keep-going", action="store_true")
    a = ap.parse_args()
    gen_headers()
    STAMP = newest_header()
    srcs = sources()
    crt = os.path.join(MUSL, "crt", "darwin", "crt1.c")
    failed = []
    with concurrent.futures.ThreadPoolExecutor(a.j) as ex:
        for src, rc, err in ex.map(compile_one, srcs + [crt]):
            if rc:
                failed.append((src, err))
    log = os.path.join(OUT, "compile.log")
    with open(log, "w") as f:
        for src, err in failed:
            f.write("=== %s\n%s\n" % (os.path.relpath(src, MUSL), err))
    print("ulibc: %d sources, %d failed (%s)" % (len(srcs) + 1, len(failed), log))
    if failed and not a.keep_going:
        return 1
    ok = [obj_for(s) for s in srcs if os.path.exists(obj_for(s)) and s not in dict(failed)]
    lib = os.path.join(SYSROOT, "lib")
    os.makedirs(lib, exist_ok=True)
    if os.path.exists(os.path.join(lib, "libc.a")):
        os.remove(os.path.join(lib, "libc.a"))
    rsp = os.path.join(OUT, "ar.rsp")
    with open(rsp, "w") as f:
        f.write("\n".join(ok) + "\n")
    subprocess.check_call([AR, "rcs", os.path.join(lib, "libc.a"), "@" + rsp])
    for empty in ("libm.a", "libpthread.a", "librt.a", "libdl.a", "libutil.a", "libxnet.a", "libcrypt.a"):
        subprocess.check_call([AR, "rcs", os.path.join(lib, empty)])
    shutil.copy(obj_for(crt), os.path.join(lib, "crt1.o"))
    install_headers()
    print("ulibc: %s" % SYSROOT)
    return 0


STAMP = 0
if __name__ == "__main__":
    sys.exit(main())
