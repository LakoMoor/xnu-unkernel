#!/bin/sh
# SPDX-License-Identifier: BSD-2-Clause
# Regenerate patches/xnu from the commits on xnu-src's "wasm" branch.
set -eu
root=$(cd "$(dirname "$0")/.." && pwd)
XNU_TAG=${XNU_TAG:-xnu-12377.121.6}
base=$(git -C "$root/xnu-src" rev-list -n1 "$XNU_TAG" 2>/dev/null || git -C "$root/xnu-src" rev-list --max-parents=0 HEAD)
rm -rf "$root/patches/xnu"
git -C "$root/xnu-src" format-patch -q --no-signature -o "$root/patches/xnu" "$base"..wasm
ls "$root/patches/xnu"
# tools/musl: branch "darwin" on top of MUSL_TAG
if [ -d "$root/tools/musl" ]; then
	rm -rf "$root/patches/musl"
	git -C "$root/tools/musl" format-patch -q --no-signature -o "$root/patches/musl" "${MUSL_TAG:-v1.2.5}"..darwin
	ls "$root/patches/musl"
fi
