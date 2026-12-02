#!/bin/sh
# SPDX-License-Identifier: BSD-2-Clause
# Fetch the pinned upstream sources and apply our XNU patches.
#   xnu-src/   apple-oss-distributions/xnu @ XNU_TAG, branch "wasm" = patches/xnu
#   tools/libpthread/  apple-oss-distributions/libpthread @ PTHREAD_TAG + patches/libpthread
#   unkernel/  pithings/unkernel @ UNKERNEL_REV (kwemu + JS host)
set -eu
root=$(cd "$(dirname "$0")/.." && pwd)
XNU_TAG=${XNU_TAG:-xnu-12377.121.6}
PTHREAD_TAG=${PTHREAD_TAG:-libpthread-539}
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
echo "sources ready"
