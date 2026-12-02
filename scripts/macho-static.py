#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause
"""Turn a self-contained arm64 Mach-O executable linked by ld64.lld into a
static one the kernel runs without dyld: LC_MAIN becomes LC_UNIXTHREAD (pc =
entry, sp = 0 so the kernel picks the stack), and LC_LOAD_DYLINKER,
LC_DYLD_INFO*, LC_DYLD_CHAINED_FIXUPS/EXPORTS_TRIE and LC_CODE_SIGNATURE go.
ld64.lld does not implement -static.  Link with -no_pie (the kernel does
not slide a static image) and -headerpad 0x400 so the thread command fits.

    macho-static.py IN OUT
"""
import struct
import sys

MH_MAGIC_64 = 0xfeedfacf
MH_DYLDLINK, MH_PIE = 0x4, 0x200000
LC_UNIXTHREAD, LC_MAIN = 0x5, 0x80000028
LC_SEGMENT_64 = 0x19
DROP = {0xe,                    # LC_LOAD_DYLINKER
        0x22, 0x80000022,       # LC_DYLD_INFO(_ONLY)
        0x80000033, 0x80000034, # LC_DYLD_EXPORTS_TRIE, LC_DYLD_CHAINED_FIXUPS
        0x1d}                   # LC_CODE_SIGNATURE
ARM_THREAD_STATE64, ARM_THREAD_STATE64_COUNT = 6, 68


def main(src, dst):
    b = bytearray(open(src, "rb").read())
    magic, cpu, sub, ftype, ncmds, sizeofcmds, flags, _ = struct.unpack_from("<IiiIIIII", b, 0)
    if magic != MH_MAGIC_64 or ftype != 2:
        sys.exit("%s: not a 64-bit Mach-O executable" % src)
    off, cmds, entry, text = 32, [], None, None
    first_sect = len(b)
    for _ in range(ncmds):
        cmd, size = struct.unpack_from("<II", b, off)
        body = bytes(b[off:off + size])
        if cmd == LC_SEGMENT_64:
            name = body[8:24].rstrip(b"\0")
            vmaddr, vmsize, fileoff, filesize = struct.unpack_from("<QQQQ", body, 24)
            if name == b"__TEXT":
                text = vmaddr
            nsects = struct.unpack_from("<I", body, 64)[0]
            for i in range(nsects):
                so = struct.unpack_from("<I", body, 72 + 80 * i + 48)[0]
                if so:
                    first_sect = min(first_sect, so)
        if cmd == LC_MAIN:
            entry = struct.unpack_from("<Q", body, 8)[0]
        elif cmd not in DROP:
            cmds.append(body)
        off += size
    if entry is None or text is None:
        sys.exit("%s: no LC_MAIN or __TEXT" % src)
    regs = [0] * 33
    regs[32] = text + entry     # pc; x0-x28, fp, lr, sp stay 0
    state = struct.pack("<33QII", *regs, 0, 0)
    cmds.append(struct.pack("<IIII", LC_UNIXTHREAD, 16 + len(state),
                            ARM_THREAD_STATE64, ARM_THREAD_STATE64_COUNT) + state)
    blob = b"".join(cmds)
    if 32 + len(blob) > first_sect:
        sys.exit("%s: no room for LC_UNIXTHREAD; link with -headerpad 0x400" % src)
    flags &= ~(MH_DYLDLINK | MH_PIE)
    struct.pack_into("<IiiIIIII", b, 0, magic, cpu, sub, ftype, len(cmds), len(blob), flags, 0)
    b[32:32 + sizeofcmds] = b"\0" * sizeofcmds
    b[32:32 + len(blob)] = blob
    open(dst, "wb").write(b)


if __name__ == "__main__":
    main(*sys.argv[1:3])
