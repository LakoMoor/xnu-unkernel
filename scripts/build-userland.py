#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause
"""Cross-build the guest programs and create build/rootfs.cpio."""
import hashlib
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "build/guest-ports"
CACHE = ROOT / "build/ports/src"
SYSROOT = ROOT / "build/userland/sysroot"
PATCHES = ROOT / "patches"
HOST = "aarch64-apple-darwin"
ARCHIVES = {
    "ncurses": ("https://invisible-mirror.net/archives/ncurses/ncurses-6.5.tar.gz",
                "136d91bc269a9a5785e5f9e980bc76ab57428f604ce3e5a5a90cebc767971cc6"),
    "zsh": ("https://www.zsh.org/pub/old/zsh-5.9.tar.xz",
            "9b8d1ecedd5b5e81fbf1918e876752a7dd948e05c1a0dba10ab863842d45acd5"),
    "bash": ("https://ftp.gnu.org/gnu/bash/bash-5.2.37.tar.gz",
             "9599b22ecd1d5787ad7d3b7bf0c59f312b3396d1e281175dd1f8a4014da621ff"),
    "busybox": ("https://busybox.net/downloads/busybox-1.36.1.tar.bz2",
                "b8cc24c9574d809e7279c3be349795c5d5ceb6fdf19ca709f80cde50e47de314"),
    "neofetch": ("https://github.com/dylanaraps/neofetch/archive/refs/tags/7.1.0.tar.gz",
                 "58a95e6b714e41efc804eca389a223309169b2def35e57fa934482a6b47c27e7"),
}
NCURSES_OPTIONS = (
    "--without-shared", "--without-cxx", "--without-cxx-binding", "--without-ada",
    "--without-tests", "--without-manpages", "--enable-widec", "--disable-db-install",
)
COMPAT_FLAGS = "-Wno-implicit-function-declaration -Wno-incompatible-pointer-types -Wno-int-conversion"


def run(directory, label, *command, env=None, stdin=None):
    logfile = directory / (label + ".log")
    print(f"{directory.name}: {label}", flush=True)
    with logfile.open("wb") as log:
        proc = subprocess.run(command, cwd=directory, env=env, stdin=stdin, stdout=log, stderr=log)
    if proc.returncode:
        print("\n".join(logfile.read_text(errors="replace").splitlines()[-25:]), file=sys.stderr)
        raise SystemExit(f"{label} failed, see {logfile}")


def unpack(name, destination):
    url, digest = ARCHIVES[name]
    archive = CACHE / url.rsplit("/", 1)[1]
    if name == "neofetch":
        archive = CACHE / "neofetch-7.1.0.tar.gz"

    def matches(path):
        return path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest() == digest

    if not matches(archive):
        with tempfile.TemporaryDirectory(dir=CACHE) as tmp:
            download = Path(tmp) / archive.name
            subprocess.run(["curl", "-fL", "--connect-timeout", "15", "--max-time", "90",
                            "--retry", "2", "-o", download, url], check=True)
            if not matches(download):
                raise SystemExit(f"Unexpected SHA-256 for {url}")
            download.replace(archive)
    patch_path = PATCHES / name / "xnu.patch"
    patch_bytes = patch_path.read_bytes() if patch_path.is_file() else b""
    source_id = digest + "\n" + hashlib.sha256(patch_bytes).hexdigest() + "\n"
    stamp = destination / ".xnu-source"
    if stamp.is_file() and stamp.read_text() == source_id:
        return destination
    with tempfile.TemporaryDirectory(dir=OUT) as tmp:
        subprocess.run(["tar", "-xf", archive, "-C", tmp], check=True)
        (source,) = Path(tmp).iterdir()
        if patch_bytes:
            with patch_path.open("rb") as patch:
                run(source, "patch", "patch", "-p1", stdin=patch)
        (source / stamp.name).write_text(source_id)
        if destination.exists():
            shutil.rmtree(destination)
        source.rename(destination)
    return destination


def build_builtins(env, llvm):
    zig = env.get("ZIG", str(ROOT / "tools/zig/zig") if (ROOT / "tools/zig/zig").is_file() else "zig")
    archive = SYSROOT / "lib/libclang_rt.builtins.a"
    with tempfile.TemporaryDirectory(dir=OUT) as tmp:
        work = Path(tmp)
        run(OUT, "builtins", zig, "build-lib", ROOT / "userland/builtins.zig", "-target", "aarch64-macos.11.0",
            "-O", "ReleaseFast", "-fcompiler-rt", "-static", "--cache-dir", OUT / "zig-cache",
            "--global-cache-dir", OUT / "zig-global-cache", f"-femit-bin={work / 'zig-builtins.a'}", env=env)
        subprocess.run([llvm / "llvm-ar", "x", "zig-builtins.a", "compiler_rt.o"], cwd=work, check=True)
        builtins = work / "compiler_rt.o"
        builtins.chmod(0o644)

        def symbols(file):
            output = subprocess.check_output([llvm / "llvm-nm", "-j", "-g", "--defined-only", file], text=True)
            return {name for name in output.splitlines() if name.startswith("_") and not name.endswith(":")}

        # One Zig object implements the compiler helpers as well as libc routines.
        # Keep its implementations private where musl already exports the symbol.
        overlap = work / "libc-symbols"
        overlap.write_text("\n".join(sorted(symbols(builtins) & symbols(SYSROOT / "lib/libc.a"))) + "\n")
        localized = work / "builtins.o"
        subprocess.run([llvm / "llvm-objcopy", f"--localize-symbols={overlap}", builtins, localized], check=True)
        new_archive = work / archive.name
        subprocess.run([llvm / "llvm-ar", "rcs", new_archive, localized], check=True)
        new_archive.replace(archive)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    CACHE.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    for flag in ("CC", "CPPFLAGS", "CFLAGS", "LDFLAGS", "AR", "RANLIB", "STRIP"):
        env.pop(flag, None)
    cc = ROOT / "scripts/xnu-cc"
    clang = shutil.which("clang") or "/opt/homebrew/opt/llvm/bin/clang"
    llvm = Path(env.get("LLVM", Path(clang).parent))
    env["LLVM"] = str(llvm)
    native = env.get("HOSTCC", "cc")
    cross = dict(env, CC=str(cc), AR=str(llvm / "llvm-ar"), RANLIB=str(llvm / "llvm-ranlib"),
                 STRIP=str(llvm / "llvm-strip"), CFLAGS="-O2")
    make = env.get("MAKE", "make")
    jobs = env.get("JOBS", str(os.cpu_count() or 4))
    parallel = (make, "-j", jobs)

    run(OUT, "libc", sys.executable, ROOT / "scripts/ulibc.py", "-j", jobs, env=env)
    build_builtins(env, llvm)
    ncurses = unpack("ncurses", OUT / "ncurses-src")
    native_ncurses = OUT / "ncurses-host"
    native_ncurses.mkdir(exist_ok=True)
    native_bin = native_ncurses / "inst/bin"
    if not (native_bin / "tic").is_file() or not (native_bin / "infocmp").is_file():
        run(native_ncurses, "configure", ncurses / "configure", *NCURSES_OPTIONS,
            f"--prefix={native_ncurses / 'inst'}", env=dict(env, CC=native))
        run(native_ncurses, "make", *parallel, env=env)
        run(native_ncurses, "install", make, "install.progs", env=env)

    ncurses_env = dict(cross, BUILD_CC=native, PATH=f"{native_bin}{os.pathsep}{env['PATH']}")
    build = subprocess.check_output(["sh", ncurses / "config.guess"], text=True).strip()
    triplets = (f"--build={build}", f"--host={HOST}")
    target_ncurses = OUT / "ncurses"
    target_ncurses.mkdir(exist_ok=True)
    run(target_ncurses, "configure", ncurses / "configure", *triplets, *NCURSES_OPTIONS,
        "--prefix=/usr", "--without-progs", "--without-debug", "--disable-stripping",
        "--with-fallbacks=xterm-256color,xterm,vt100,dumb,linux",
        "--with-default-terminfo-dir=/usr/share/terminfo", env=ncurses_env)
    run(target_ncurses, "fallback", make, "-C", "ncurses", "./fallback.c", env=ncurses_env)
    fallback = target_ncurses / "ncurses/fallback.c"
    # infocmp -E emits short arrays even for wide ncurses, whose TERMTYPE2 uses int.
    generated = fallback.read_text()
    fixed = re.sub(r"^static (const )?short (\w+_number_data)", r"static \1int \2", generated, flags=re.M)
    if fixed != generated:
        fallback.write_text(fixed)
    run(target_ncurses, "make", *parallel, "libs", env=ncurses_env)
    stage = target_ncurses / "stage"
    run(target_ncurses, "install", make, "install.libs", "install.includes", f"DESTDIR={stage}", env=ncurses_env)
    shutil.copytree(stage / "usr/include", SYSROOT / "include", dirs_exist_ok=True)
    for library in (stage / "usr/lib").glob("*.a"):
        shutil.copyfile(library, SYSROOT / "lib" / library.name)
    for alias in ("ncurses", "curses", "tinfo", "tinfow", "termcap"):
        path = SYSROOT / "lib" / f"lib{alias}.a"
        path.unlink(missing_ok=True)
        path.symlink_to("libncursesw.a")

    for name in ("zsh", "bash"):
        source = unpack(name, OUT / f"{name}-src")
        directory = OUT / name
        directory.mkdir(exist_ok=True)
        options = {
            "zsh": ("--enable-etcdir=/etc", "--disable-dynamic", "--disable-gdbm", "--disable-pcre",
                    "--disable-cap", "--enable-multibyte", "--with-tcsetpgrp", "--with-term-lib=ncursesw",
                    "--disable-locale"),
            "bash": ("--without-bash-malloc", "--disable-nls", "--with-curses", "--enable-readline",
                     "--without-installed-readline"),
        }
        flags = f"-O2 -D_GNU_SOURCE {COMPAT_FLAGS}" if name == "bash" else "-O2"
        shell_env = dict(cross, CC_FOR_BUILD=native, CFLAGS=flags)
        run(directory, "configure", source / "configure", *triplets, "--prefix=/usr", "--bindir=/bin",
            *options[name], env=shell_env)
        make_flags = ("CFLAGS=-O2 -D_GNU_SOURCE",) if name == "zsh" else ()
        run(directory, "make", *parallel, *make_flags, env=shell_env)

    busybox = unpack("busybox", OUT / "busybox")
    shutil.copyfile(PATCHES / "busybox/config", busybox / ".config")
    busybox_args = (
        f"HOSTCC={native}", f"CC={cc}", f"LD={ROOT / 'scripts/xnu-ld'}",
        f"AR={llvm / 'llvm-ar'}", f"STRIP={llvm / 'llvm-strip'}",
        f"EXTRA_CFLAGS=-D_GNU_SOURCE {COMPAT_FLAGS} -Wno-ignored-optimization-argument",
    )
    run(busybox, "make", *parallel, *busybox_args, "all", env=env)
    run(busybox, "applets", make, *busybox_args, "busybox.links", env=env)
    unpack("neofetch", OUT / "neofetch")
    run(OUT, "rootfs", sys.executable, ROOT / "scripts/rootfs.py", env=env)
    print(ROOT / "build/rootfs.cpio")


if __name__ == "__main__":
    main()
