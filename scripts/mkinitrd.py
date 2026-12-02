#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause
"""Pack a directory tree into a newc cpio archive: the initrd kwramfs mounts
as the root file system.  No cpio(1) needed, so it runs anywhere.

    mkinitrd.py ROOTDIR OUT.cpio [--owner 0:0] [--dev NAME:c:MAJ:MIN:MODE ...]

Files are stored as root:wheel unless --keep-owner is given; --dev adds
device nodes without needing to create them on the host.
"""
import argparse
import os
import stat
import sys


def header(ino, mode, uid, gid, nlink, mtime, size, rmaj, rmin, name):
    namez = name.encode() + b"\0"
    fields = [ino, mode, uid, gid, nlink, mtime, size, 0, 0, rmaj, rmin, len(namez), 0]
    h = b"070701" + b"".join(b"%08x" % (f & 0xffffffff) for f in fields)
    out = h + namez
    out += b"\0" * (-len(out) % 4)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("root")
    ap.add_argument("out")
    ap.add_argument("--keep-owner", action="store_true")
    ap.add_argument("--dev", action="append", default=[],
                    help="NAME:c|b:MAJOR:MINOR:MODE, e.g. dev/console:c:0:0:600")
    a = ap.parse_args()
    epoch = os.environ.get("SOURCE_DATE_EPOCH")

    entries = []
    for dirpath, dirnames, filenames in os.walk(a.root, followlinks=False):
        dirnames.sort()
        rel = os.path.relpath(dirpath, a.root)
        if rel != ".":
            entries.append(rel)
        for n in sorted(filenames):
            entries.append(os.path.normpath(os.path.join(rel, n)))
        # symlinks to directories are listed in dirnames but not walked
        for n in list(dirnames):
            p = os.path.join(dirpath, n)
            if os.path.islink(p):
                entries.append(os.path.normpath(os.path.join(rel, n)))
                dirnames.remove(n)

    ino = 1
    with open(a.out, "wb") as f:
        def put(name, mode, data=b"", uid=0, gid=0, mtime=0, rmaj=0, rmin=0, nlink=1):
            nonlocal ino
            f.write(header(ino, mode, uid, gid, nlink, mtime, len(data), rmaj, rmin, name))
            f.write(data)
            f.write(b"\0" * (-len(data) % 4))
            ino += 1

        for rel in entries:
            p = os.path.join(a.root, rel)
            st = os.lstat(p)
            uid, gid = (st.st_uid, st.st_gid) if a.keep_owner else (0, 0)
            mt = int(epoch) if epoch is not None else int(st.st_mtime)
            if stat.S_ISLNK(st.st_mode):
                put(rel, st.st_mode, os.readlink(p).encode(), uid, gid, mt)
            elif stat.S_ISDIR(st.st_mode):
                put(rel, st.st_mode, b"", uid, gid, mt, nlink=2)
            elif stat.S_ISREG(st.st_mode):
                with open(p, "rb") as g:
                    put(rel, st.st_mode, g.read(), uid, gid, mt)
        for d in a.dev:
            name, kind, maj, mnr, mode = d.split(":")
            t = stat.S_IFCHR if kind == "c" else stat.S_IFBLK
            put(name, t | int(mode, 8), b"", rmaj=int(maj), rmin=int(mnr))
        put("TRAILER!!!", 0)
    print("%s: %d entries, %d KiB" % (a.out, ino - 1, os.path.getsize(a.out) >> 10))


if __name__ == "__main__":
    sys.exit(main())
