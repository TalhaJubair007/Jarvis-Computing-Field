#!/usr/bin/env bash
# Use the Android clang a GKI kernel tree names.
# Exported symbol CRCs depend on the compiler. Built with the distro's clang, even
# Google's untouched source stops matching its frozen module ABI, so the vendor
# modules already on the phone would not load. The version is read from the tree.
set -euo pipefail

SOURCE="${1:?usage: android_clang.sh <kernel-source> <install-dir>}"
DEST="${2:?usage: android_clang.sh <kernel-source> <install-dir>}"
URL=https://android.googlesource.com/platform/prebuilts/clang/host/linux-x86

ROOT=""
for candidate in "$SOURCE" "$SOURCE/common" "$SOURCE/aosp" "$SOURCE/kernel"; do
  if [ -f "$candidate/gki/aarch64/abi.stg" ] || [ -f "$candidate/android/abi_gki_aarch64.stg" ]; then
    ROOT="$candidate"
    break
  fi
done
VERSION=""
if [ -n "$ROOT" ] && [ -f "$ROOT/build.config.constants" ]; then
  VERSION="$(sed -n 's/^CLANG_VERSION=\(r[0-9a-z]*\).*/\1/p' "$ROOT/build.config.constants" | head -1)"
fi
if [ -z "$VERSION" ]; then
  echo "This kernel has no frozen module ABI naming an Android clang; keeping the system compiler."
  exit 0
fi

# Google publishes these compilers on its kernel prebuilt branches. Which branch
# holds a version changes over time, so look through them.
NAME="clang-$VERSION"
echo "Kernel names Android $NAME: fetching it."
BRANCHES="$(git ls-remote --heads "$URL" 'refs/heads/main-kernel*' | sed 's#.*refs/heads/##' | sort -r)"
git init -q "$DEST"
git -C "$DEST" remote add origin "$URL"
for branch in $BRANCHES main; do
  git -C "$DEST" fetch -q --depth=1 --filter=blob:none origin "$branch" || continue
  [ -n "$(git -C "$DEST" ls-tree --name-only FETCH_HEAD "$NAME")" ] || continue
  git -C "$DEST" sparse-checkout set "$NAME"
  git -C "$DEST" checkout -q FETCH_HEAD
  "$DEST/$NAME/bin/clang" --version | head -1
  if [ -n "${GITHUB_PATH:-}" ]; then
    echo "$DEST/$NAME/bin" >> "$GITHUB_PATH"
  fi
  # bindgen must read C the same way the compiler does.
  if [ -e "$DEST/$NAME/lib/libclang.so" ] && [ -n "${GITHUB_ENV:-}" ]; then
    echo "LIBCLANG_PATH=$DEST/$NAME/lib" >> "$GITHUB_ENV"
  fi
  exit 0
done
echo "ERROR: Android $NAME is not on any kernel prebuilt branch." >&2
exit 1
