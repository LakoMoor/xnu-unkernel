#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause
"""Rewrite musl's AArch64 ELF assembly for Mach-O: C symbols get a leading
underscore, .hidden becomes .private_extern, .type/.size go.

    elf2macho-asm.py IN.s OUT.s
"""
import re
import sys

src = open(sys.argv[1]).read()
syms = set()
for m in re.finditer(r'^\s*\.(?:global|globl|hidden|weak)\s+([A-Za-z_][\w$.]*)', src, re.M):
    syms.add(m.group(1))
for m in re.finditer(r'^([A-Za-z_][\w$.]*):', src, re.M):
    syms.add(m.group(1))
# branch/call targets that are C symbols defined elsewhere
for m in re.finditer(r'^\s*(?:b|bl|b\.\w+|cbz\s+\w+,|cbnz\s+\w+,)\s*([A-Za-z_][\w$]*)\s*$', src, re.M):
    syms.add(m.group(1))
out = []
for line in src.splitlines():
    s = line.strip()
    if s.startswith('.type') or s.startswith('.size'):
        continue
    line = re.sub(r'^(\s*)\.hidden\b', r'\1.private_extern', line)
    line = re.sub(r'^(\s*)\.global\b', r'\1.globl', line)
    code = line.split('//')[0]
    rest = line[len(code):]
    for sym in sorted(syms, key=len, reverse=True):
        code = re.sub(r'(?<![\w$.])' + re.escape(sym) + r'(?![\w$])', '_' + sym, code)
    out.append(code + rest)
open(sys.argv[2], 'w').write("\n".join(out) + "\n")
