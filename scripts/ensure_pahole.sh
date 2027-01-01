#!/usr/bin/env bash
# Make sure pahole can write BTF for the kernel being built.
# pahole 1.26 and older stop at 4096 per-CPU variables, which a Linux 6.12 GKI
# kernel exceeds. The system's own pahole is used whenever it is new enough.
set -euo pipefail

PREFIX="${1:?usage: ensure_pahole.sh <install-prefix>}"
MINIMUM=1.27
# Release v1.30, pinned by commit because it runs during the build.
COMMIT=52e071dbb1b6886471bf2c90eab95de89c5b3e0d

INSTALLED="$(pahole --version 2>/dev/null | sed -n 's/^v\([0-9][0-9.]*\).*/\1/p' || true)"
if [ -n "$INSTALLED" ] && [ "$(printf '%s\n%s\n' "$MINIMUM" "$INSTALLED" | sort -V | head -1)" = "$MINIMUM" ]; then
  echo "pahole $INSTALLED can write BTF for this kernel."
  exit 0
fi

echo "pahole ${INSTALLED:-not found} is older than $MINIMUM: building a newer one."
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
git init -q "$WORK/src"
git -C "$WORK/src" fetch -q --depth=1 https://github.com/acmel/dwarves.git "$COMMIT"
git -C "$WORK/src" checkout -q --detach FETCH_HEAD
test "$(git -C "$WORK/src" rev-parse HEAD)" = "$COMMIT"
git -C "$WORK/src" submodule update -q --init --recursive --depth=1
cmake -S "$WORK/src" -B "$WORK/build" -DCMAKE_BUILD_TYPE=Release -DBUILD_SHARED_LIBS=OFF -DCMAKE_INSTALL_PREFIX="$PREFIX"
cmake --build "$WORK/build" -j"$(nproc)"
cmake --install "$WORK/build"
"$PREFIX/bin/pahole" --version
if [ -n "${GITHUB_PATH:-}" ]; then
  echo "$PREFIX/bin" >> "$GITHUB_PATH"
fi
