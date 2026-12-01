#!/bin/sh
# SPDX-License-Identifier: BSD-2-Clause
# Fetch the pinned upstream sources and apply our XNU patches.
#   xnu-src/   apple-oss-distributions/xnu @ XNU_TAG, branch "wasm" = patches/xnu
#   unkernel/  pithings/unkernel @ UNKERNEL_REV (kwemu + JS host)
set -eu
root=$(cd "$(dirname "$0")/.." && pwd)
XNU_TAG=${XNU_TAG:-xnu-12377.121.6}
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
echo "sources ready"
