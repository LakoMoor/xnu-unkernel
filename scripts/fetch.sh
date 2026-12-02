#!/bin/sh
# SPDX-License-Identifier: BSD-2-Clause
# Fetch the pinned upstream sources and apply our XNU patches.
#   xnu-src/   apple-oss-distributions/xnu @ XNU_TAG, branch "wasm" = patches/xnu
#   tools/libpthread/  apple-oss-distributions/libpthread @ PTHREAD_TAG + patches/libpthread
#   tools/musl/  musl @ MUSL_TAG + patches/musl (the user-space libc, Darwin ABI)
#   unkernel/  pithings/unkernel @ UNKERNEL_REV (kwemu + JS host)
set -eu
root=$(cd "$(dirname "$0")/.." && pwd)
XNU_TAG=${XNU_TAG:-xnu-12377.121.6}
PTHREAD_TAG=${PTHREAD_TAG:-libpthread-539}
MUSL_TAG=${MUSL_TAG:-v1.2.5}
UNKERNEL_REV=${UNKERNEL_REV:-07f198bd1febbd7f93908009e64d20a8801117c0}
cd "$root"
if [ ! -d xnu-src ]; then
	git clone -q --depth 1 --branch "$XNU_TAG" https://github.com/apple-oss-distributions/xnu xnu-src
	git -C xnu-src checkout -q -b wasm
	git -C xnu-src -c user.name=xnu-unkernel -c user.email=xnu-unkernel@localhost \
	    am -q "$root"/patches/xnu/*.patch
fi
if [ ! -d unkernel ]; then
	git clone -q https://github.com/pithings/unkernel unkernel
	git -C unkernel checkout -q "$UNKERNEL_REV"
fi
if [ ! -d tools/libpthread ]; then
	# kern/ is pthread.kext, built into the kernel
	git clone -q --depth 1 --branch "$PTHREAD_TAG" https://github.com/apple-oss-distributions/libpthread tools/libpthread
	git -C tools/libpthread checkout -q -b wasm
	git -C tools/libpthread -c user.name=xnu-unkernel -c user.email=xnu-unkernel@localhost \
	    am -q "$root"/patches/libpthread/*.patch
fi
if [ ! -d tools/musl ]; then
	git clone -q --depth 1 --branch "$MUSL_TAG" https://git.musl-libc.org/git/musl tools/musl
	git -C tools/musl checkout -q -b darwin
	git -C tools/musl -c user.name=xnu-unkernel -c user.email=xnu-unkernel@localhost \
	    am -q "$root"/patches/musl/*.patch
fi
echo "sources ready"
