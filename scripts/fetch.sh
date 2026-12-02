#!/bin/sh
# SPDX-License-Identifier: BSD-2-Clause
# Fetch the pinned upstream sources and apply the guest and kernel patches.
set -eu
root=$(cd "$(dirname "$0")/.." && pwd)
XNU_TAG=${XNU_TAG:-xnu-12377.121.6}
PTHREAD_TAG=${PTHREAD_TAG:-libpthread-539}
MUSL_TAG=${MUSL_TAG:-v1.2.5}
MUSL_URL=${MUSL_URL:-https://github.com/ifduyue/musl.git}
UNKERNEL_REV=${UNKERNEL_REV:-07f198bd1febbd7f93908009e64d20a8801117c0}
cd "$root"
mkdir -p build tools
stage=$(mktemp -d "$root/build/sources.XXXXXX")
trap 'rm -rf "$stage"' EXIT

fetch_git() {
    GIT_TERMINAL_PROMPT=0 git -c http.lowSpeedLimit=1000 -c http.lowSpeedTime=45 "$@"
}

if [ ! -d xnu-src ]; then
    echo "Fetching XNU $XNU_TAG"
    fetch_git clone -q --depth 1 --branch "$XNU_TAG" https://github.com/apple-oss-distributions/xnu "$stage/xnu"
    git -C "$stage/xnu" checkout -q -b wasm
    git -C "$stage/xnu" -c user.name=xnu-unkernel -c user.email=xnu-unkernel@localhost \
        am -q "$root"/patches/xnu/*.patch
    mv "$stage/xnu" xnu-src
fi
if [ ! -d unkernel ]; then
    echo "Fetching kwemu at $UNKERNEL_REV"
    git init -q "$stage/unkernel"
    git -C "$stage/unkernel" remote add origin https://github.com/pithings/unkernel
    fetch_git -C "$stage/unkernel" fetch -q --depth 1 origin "$UNKERNEL_REV"
    git -C "$stage/unkernel" checkout -q --detach FETCH_HEAD
    mv "$stage/unkernel" unkernel
fi
if [ ! -d tools/libpthread ]; then
    echo "Fetching libpthread $PTHREAD_TAG"
    fetch_git clone -q --depth 1 --branch "$PTHREAD_TAG" https://github.com/apple-oss-distributions/libpthread "$stage/libpthread"
    git -C "$stage/libpthread" checkout -q -b wasm
    git -C "$stage/libpthread" -c user.name=xnu-unkernel -c user.email=xnu-unkernel@localhost \
        am -q "$root"/patches/libpthread/*.patch
    mv "$stage/libpthread" tools/libpthread
fi
if [ ! -d tools/musl ]; then
    echo "Fetching musl $MUSL_TAG"
    fetch_git clone -q --depth 1 --branch "$MUSL_TAG" "$MUSL_URL" "$stage/musl"
    if [ "$MUSL_TAG" = v1.2.5 ] && [ "$(git -C "$stage/musl" rev-parse HEAD)" != 0784374d561435f7c787a555aeab8ede699ed298 ]; then
        echo "musl v1.2.5 did not resolve to the pinned upstream commit" >&2
        exit 1
    fi
    git -C "$stage/musl" checkout -q -b darwin
    git -C "$stage/musl" -c user.name=xnu-unkernel -c user.email=xnu-unkernel@localhost \
        am -q "$root"/patches/musl/*.patch
    mv "$stage/musl" tools/musl
fi
echo "sources ready"
