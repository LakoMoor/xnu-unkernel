#!/bin/sh
# SPDX-License-Identifier: BSD-2-Clause
# Archive the project revision and the sources used to build the distributed images.
set -eu
root=$(cd "$(dirname "$0")/.." && pwd)
out=$1
case "$out" in
  /*) ;;
  *) out=$PWD/$out ;;
esac
stage=$(mktemp -d "$root/build/source.XXXXXX")
trap 'rm -rf "$stage"' EXIT
cd "$root"
tree=$stage/xnu-unkernel
mkdir -p "$tree/build/ports/src" "$tree/tools"
git archive HEAD | tar -xf - -C "$tree"
for source in xnu-src unkernel tools/bootstrap_cmds tools/libpthread tools/musl; do
  mkdir -p "$tree/$source"
  git -C "$source" archive HEAD > "$stage/upstream.tar"
  tar -xf "$stage/upstream.tar" -C "$tree/$source"
done
cp build/ports/src/ncurses-6.5.tar.gz build/ports/src/zsh-5.9.tar.xz \
  build/ports/src/bash-5.2.37.tar.gz build/ports/src/busybox-1.36.1.tar.bz2 \
  build/ports/src/neofetch-7.1.0.tar.gz "$tree/build/ports/src/"
mkdir -p "$(dirname "$out")"
tar -czf "$stage/source.tar.gz" -C "$stage" xnu-unkernel
mv "$stage/source.tar.gz" "$out"
