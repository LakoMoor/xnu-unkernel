# SPDX-License-Identifier: BSD-2-Clause
"""Generated sources for the wasm XNU build (called by kbuild.py gen).

Everything lands in $KOUT/gen/<component>/..., which kbuild puts on the
include path ahead of the source tree.
"""
import os, re, subprocess, shutil, sys, tempfile, time


def make_var(makefile, name):
    """Value of a simple 'NAME = a b \\' variable in an XNU Makefile."""
    if not os.path.exists(makefile):
        return []
    text = open(makefile).read().replace("\\\n", " ")
    m = re.search(r"^%s\s*=(.*)$" % re.escape(name), text, re.M)
    return m.group(1).split() if m else []


def mig(src, out_dir, defs, cflags, clang, migcom, extra_cpp, migargs):
    os.makedirs(out_dir, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", suffix=".c", delete=False) as t:
        t.write('#line 1 "%s"\n' % defs)
        t.write(open(defs).read())
        tmp = t.name
    try:
        cpp = subprocess.run([clang, "-E"] + cflags + extra_cpp +
                             ["-I", os.path.dirname(defs), tmp],
                             capture_output=True, text=True)
        if cpp.returncode:
            raise SystemExit("mig cpp failed for %s:\n%s" % (defs, cpp.stderr[-4000:]))
        p = subprocess.run([migcom] + migargs, input=cpp.stdout, cwd=out_dir,
                           capture_output=True, text=True)
        if p.returncode:
            raise SystemExit("migcom failed for %s:\n%s" % (defs, p.stderr[-4000:]))
    finally:
        os.unlink(tmp)


KS = ["-DMACH_KERNEL_PRIVATE", "-DKERNEL_SERVER=1"]
KU = ["-DMACH_KERNEL_PRIVATE", "-DKERNEL_USER=1", "-DEXC_SERVER_AUDITTOKEN=1",
      "-DMACH_EXC_SERVER_AUDITTOKEN=1"]
NULL = os.devnull


def gen_mig(src, out, state, clang, migcom, cflags_fn):
    cf = cflags_fn(state, "osfmk", False)
    i = cf.index("-include")
    cf = cf[:i] + cf[i + 2:]
    cf += ["-include", os.path.join(out, "osfmk", "meta_features.h")]
    # 1. Exported (user-visible) MIG headers every component sees.
    for sub in sorted(os.listdir(os.path.join(src, "osfmk"))):
        mk = os.path.join(src, "osfmk", sub, "Makefile")
        d = os.path.join(src, "osfmk", sub)
        o = os.path.join(out, "gen", "osfmk", sub)
        for h in make_var(mk, "MIG_UUHDRS"):
            defs = os.path.join(d, h[:-2] + ".defs")
            if os.path.exists(defs):
                mig(src, o, defs, cf, clang, migcom, [],
                    ["-novouchers", "-server", NULL, "-user", NULL, "-header", h])
        for h in make_var(mk, "MIG_USHDRS"):
            defs = os.path.join(d, h[:-len("_server.h")] + ".defs")
            if os.path.exists(defs):
                mig(src, o, defs, cf, clang, migcom, [],
                    ["-novouchers", "-server", NULL, "-user", NULL, "-header", NULL,
                     "-sheader", h])
    # 2. Kernel-side stubs and headers each Makefile lists (MIG_KSSRC:
    #    receive side, MIG_KUSRC: send side), whether or not configured.
    for comp in ("osfmk",):
        for sub in sorted(os.listdir(os.path.join(src, comp))):
            mk = os.path.join(src, comp, sub, "Makefile")
            sd = os.path.join(src, comp, sub)
            # kernel-side stubs and headers: seen by this component only
            o = os.path.join(out, "gen", "kmig", comp, sub)
            for base in make_var(mk, "MIG_KSSRC") + make_var(mk, "DEVICE_FILES"):
                if not base.endswith(".c"):
                    continue
                stem = base[:-2]
                for suf in ("_server", "Server"):
                    if stem.endswith(suf):
                        defs = os.path.join(sd, stem[:-len(suf)] + ".defs")
                        break
                else:
                    continue
                if os.path.exists(defs):
                    mig(src, o, defs, cf, clang, migcom, KS,
                        ["-novouchers", "-mach_msg2", "-user", NULL, "-header", NULL,
                         "-server", base, "-sheader", stem + ".h"])
            for base in make_var(mk, "MIG_KUSRC"):
                if not base.endswith(".c"):
                    continue
                stem = base[:-2]
                name = stem[:-5] if stem.endswith("_user") else stem
                defs = os.path.join(sd, name + ".defs")
                if os.path.exists(defs):
                    mig(src, o, defs, cf, clang, migcom, KU,
                        ["-novouchers", "-maxonstack", "1024", "-user", base,
                         "-header", name + ".h", "-server", NULL, "-sheader", NULL])
                    # send-side headers are exported to the other components
                    e = os.path.join(out, "gen", "export", sub)
                    os.makedirs(e, exist_ok=True)
                    shutil.copy(os.path.join(o, name + ".h"), os.path.join(e, name + ".h"))


def gen_syscalls(src, out):
    work = os.path.join(out, "gen", "bsd")
    os.makedirs(os.path.join(work, "sys"), exist_ok=True)
    master = os.path.join(work, "bsd.syscalls.master")
    shutil.copy(os.path.join(src, "bsd", "kern", "syscalls.master"), master)
    ms = os.path.join(src, "bsd", "kern", "makesyscalls.sh")
    for kind, dest in [("table", "."), ("names", "."), ("audit", "."),
                       ("header", "sys"), ("proto", "sys")]:
        subprocess.run(["sh", ms, master, kind], cwd=os.path.join(work, dest),
                       check=True, stdout=subprocess.DEVNULL)
    # makesyscalls writes relative to cwd; header/proto went into sys/
    sysdir = os.path.join(work, "sys")
    for f in ("init_sysent.c", "syscalls.c", "audit_kevents.c"):
        p = os.path.join(sysdir, f)
        if os.path.exists(p):
            os.remove(p)


def gen_ioconf(out, state):
    d = os.path.join(out, "gen", "bsd")
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, "ioconf.c"), "w") as f:
        f.write("#include <dev/busvar.h>\n\n")
        inits = [(n, c) for n, (c, init) in state["pseudo"].items() if init]
        for n, (c, init) in state["pseudo"].items():
            if init:
                f.write("extern int %s(int);\n" % init)
        f.write("\nstruct pseudo_init pseudo_inits[] = {\n")
        for n, (c, init) in state["pseudo"].items():
            if init:
                f.write("\t{%d,\t%s},\n" % (max(c, 1), init))
        f.write("\t{0,\t0},\n};\n")


def gen_misc(src, out):
    """Headers XNU's make system generates from templates."""
    g = os.path.join(out, "gen")
    # libkern/version.h from version.h.template and config/MasterVersion
    # xnu-12377 is Darwin 25 (macOS 26)
    ver = os.environ.get("XNU_DARWIN_VERSION", "25.4.0")
    parts = (ver.split(".") + ["0", "0", "0"])[:3]
    tpl = open(os.path.join(src, "libkern", "libkern", "version.h.template")).read()
    rep = {"###KERNEL_VERSION_LONG###": ver, "###KERNEL_VERSION_SHORT###": ".".join(parts[:2]),
           "###KERNEL_VERSION_MAJOR###": parts[0], "###KERNEL_VERSION_MINOR###": parts[1],
           "###KERNEL_VERSION_VARIANT###": parts[2], "###KERNEL_VERSION_REVISION###": parts[2],
           "###KERNEL_VERSION_STAGE###": "VERSION_STAGE_RELEASE",
           "###KERNEL_VERSION_PRERELEASE_LEVEL###": "0",
           "###KERNEL_BUILD_CONFIG###": "release", "###KERNEL_BUILDER###": "unkernel",
           "###KERNEL_BUILD_OBJROOT###": "xnu-wasm", "###KERNEL_BUILD_DATE###": "",
           "###KERNEL_BUILD_STAMP###": "",
           }
    for k, v in rep.items():
        tpl = tpl.replace(k, v)
    os.makedirs(os.path.join(g, "libkern", "libkern"), exist_ok=True)
    open(os.path.join(g, "libkern", "libkern", "version.h"), "w").write(tpl)
    # version.c (uname -v), as newvers.pl fills config/version.c.template
    vc = open(os.path.join(src, "config", "version.c.template")).read()
    rep["###KERNEL_BUILD_DATE###"] = os.environ.get(
        "XNU_BUILD_DATE", time.strftime("%a %b %d %H:%M:%S UTC %Y", time.gmtime(
            int(os.environ.get("SOURCE_DATE_EPOCH", time.time())))))
    rep["###KERNEL_BUILD_OBJROOT###"] = "xnu-12377.121.6~1/RELEASE_WASM"
    for k, v in rep.items():
        vc = vc.replace(k, v)
    open(os.path.join(g, "libkern", "version.c"), "w").write(vc)
    # bsd/sys/_posix_availability.h, _symbol_aliasing.h
    sysd = os.path.join(g, "bsd", "sys")
    os.makedirs(sysd, exist_ok=True)
    subprocess.run(["sh", os.path.join(src, "bsd", "sys", "make_posix_availability.sh"),
                    os.path.join(sysd, "_posix_availability.h")], check=True)
    # make_symbol_aliasing.sh needs availability.pl from an SDK; the kernel
    # only needs the header to exist.
    with open(os.path.join(sysd, "_symbol_aliasing.h"), "w") as f:
        f.write("#ifndef _CDEFS_H_\n# error \"Never use <sys/_symbol_aliasing.h> directly.\"\n#endif\n")


def gen_exports(src, out):
    """Headers XNU installs under another path than their source one."""
    d = os.path.join(out, "gen", "export", "san")
    os.makedirs(d, exist_ok=True)
    for sub in ("memory", "coverage", "tools"):
        sd = os.path.join(src, "san", sub)
        if not os.path.isdir(sd):
            continue
        for h in os.listdir(sd):
            if h.endswith(".h"):
                with open(os.path.join(d, h), "w") as f:
                    f.write('#include "%s"\n' % os.path.join(sd, h))


def gen_exports_skywalk(src, out):
    """bsd/skywalk/<sub>/*.h install flat as <skywalk/x.h>."""
    d = os.path.join(out, "gen", "export", "skywalk")
    os.makedirs(d, exist_ok=True)
    sk = os.path.join(src, "bsd", "skywalk")
    for sub in os.listdir(sk):
        sd = os.path.join(sk, sub)
        if not os.path.isdir(sd):
            continue
        for h in os.listdir(sd):
            if h.endswith(".h") and not os.path.exists(os.path.join(sk, h)):
                with open(os.path.join(d, h), "w") as f:
                    f.write('#include "%s"\n' % os.path.join(sd, h))


def gen_iig(src, out, clang):
    """DriverKit headers and kernel glue from iokit/DriverKit/*.iig."""
    here = os.path.dirname(os.path.abspath(__file__))
    dk = os.path.join(src, "iokit", "DriverKit")
    inc = os.path.join(out, "gen", "iig-inc")
    os.makedirs(inc, exist_ok=True)
    link = os.path.join(inc, "DriverKit")
    if not os.path.islink(link):
        os.symlink(dk, link)
    hdr = os.path.join(out, "gen", "export", "DriverKit")
    imp = os.path.join(out, "gen", "iokit", "DriverKit")
    os.makedirs(hdr, exist_ok=True)
    os.makedirs(imp, exist_ok=True)
    for h in os.listdir(dk):
        if h.endswith(".h"):
            with open(os.path.join(hdr, h), "w") as f:
                f.write('#include "%s"\n' % os.path.join(dk, h))
    clangxx = clang + "++" if not clang.endswith("++") else clang
    jobs = [(os.path.join(dk, d), os.path.join(hdr, d[:-4] + ".h"),
             os.path.join(imp, d[:-4] + ".iig.cpp"), [])
            for d in sorted(os.listdir(dk)) if d.endswith(".iig")]
    # the in-kernel test services have their own .iig
    ts = os.path.join(src, "iokit", "Tests", "TestServices")
    tso = os.path.join(out, "gen", "iokit", "Tests", "TestServices")
    os.makedirs(tso, exist_ok=True)
    # (their kernel classes exist only in DEVELOPMENT/DEBUG kernels)
    jobs += [(os.path.join(ts, d), os.path.join(tso, d[:-4] + ".h"),
              os.path.join(tso, d[:-4] + ".iig.cpp"), ["--impl-guard", "DEVELOPMENT || DEBUG"])
             for d in sorted(os.listdir(ts)) if d.endswith(".iig")]
    for defn, header, impl, extra in jobs:
        subprocess.run([sys.executable, os.path.join(here, "iig.py")] + extra + [
                        "--def", defn,
                        "--header", header,
                        "--impl", impl,
                        "--clang", clangxx,
                        "--kernel-src", os.path.join(src, "iokit"),
                        "--kernel-src", os.path.join(src, "libkern"),
                        "--", "--target=wasm64-unknown-unknown", "-ffreestanding", "-fblocks", "-DDRIVERKIT_PRIVATE=1", "-DPRIVATE_WIFI_ONLY=1", "-DXNU_PLATFORM_MacOSX",
                        "-I", inc, "-I", os.path.join(out, "gen", "bsd"), "-I", os.path.join(src, "osfmk"), "-I", os.path.join(src, "bsd"),
                        "-I", os.path.join(src, "libkern"), "-I", os.path.join(src, "iokit"),
                        "-I", os.path.join(src, "EXTERNAL_HEADERS")], check=True)


def run(src, out, state, clang, migcom, cflags_fn):
    gen_exports(src, out)
    gen_exports_skywalk(src, out)
    gen_misc(src, out)
    gen_syscalls(src, out)
    gen_ioconf(out, state)
    gen_mig(src, out, state, clang, migcom, cflags_fn)
    gen_iig(src, out, clang)
    print("gen: done")
