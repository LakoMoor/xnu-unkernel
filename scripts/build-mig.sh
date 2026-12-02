#!/bin/sh
# SPDX-License-Identifier: BSD-2-Clause
# Build migcom from Apple's open-source bootstrap_cmds (any POSIX host:
# needs git, bison, flex and a C compiler).  Output: tools/mig/migcom.
set -eu
root=$(cd "$(dirname "$0")/.." && pwd)
src=$root/tools/bootstrap_cmds
out=$root/tools/mig
BOOTSTRAP_CMDS_TAG=${BOOTSTRAP_CMDS_TAG:-bootstrap_cmds-138}
[ -d "$src" ] || git clone -q --depth 1 --branch "$BOOTSTRAP_CMDS_TAG" \
    https://github.com/apple-oss-distributions/bootstrap_cmds "$src"
mkdir -p "$out"
cd "$src/migcom.tproj"
bison -y -d parser.y -o "$out/y.tab.c"
flex -o "$out/lexxer.c" lexxer.l
set -- -O1 -w -I. -I"$out" -idirafter "$root/xnu-src/osfmk" -idirafter "$root/xnu-src/EXTERNAL_HEADERS"
if [ "$(uname -s)" = Linux ]; then
    CC=${CC:-${LLVM:+$LLVM/}clang}
    compat=$root/scripts/mig-linux
    set -- "$@" -D_DEFAULT_SOURCE -I"$compat" -include "$compat/compat.h" \
        -idirafter "$root/xnu-src/bsd" -idirafter "$root/xnu-src/libkern"
    if [ "$(uname -m)" = aarch64 ]; then
        set -- "$@" -D__arm64__
    fi
fi
${CC:-cc} "$@" -DMIG_VERSION='"migcom (bootstrap_cmds)"' \
    -o "$out/migcom" $(ls *.c | grep -v '^handler\.c$') "$out/y.tab.c" "$out/lexxer.c"
echo "$out/migcom"
