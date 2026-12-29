#!/usr/bin/env bash
# Install the Rust toolchain a kernel tree asks for, if it asks for one.
# Versions are read from the tree itself, so they follow every kernel upgrade.
set -euo pipefail

SOURCE="${1:?usage: kernel_rust_toolchain.sh <kernel-source>}"

ROOT=""
for candidate in "$SOURCE" "$SOURCE/common" "$SOURCE/aosp" "$SOURCE/kernel"; do
  if grep -qsx 'CONFIG_RUST=y' "$candidate/arch/arm64/configs/gki_defconfig"; then
    ROOT="$candidate"
    break
  fi
done
if [ -z "$ROOT" ]; then
  echo "This kernel does not enable Rust; no Rust toolchain needed."
  exit 0
fi

# Android trees name their compiler in build.config.constants (for example
# 1.81.0.u1). Other trees only state the kernel's minimum version.
RUSTC=""
if [ -f "$ROOT/build.config.constants" ]; then
  RUSTC="$(sed -n 's/^RUSTC_VERSION=\([0-9]*\.[0-9]*\.[0-9]*\).*/\1/p' "$ROOT/build.config.constants" | head -1)"
fi
[ -n "$RUSTC" ] || RUSTC="$(cd "$ROOT" && bash scripts/min-tool-version.sh rustc)"
BINDGEN="$(cd "$ROOT" && bash scripts/min-tool-version.sh bindgen)"

echo "Kernel enables Rust: installing rustc $RUSTC and bindgen $BINDGEN."
rustup toolchain install "$RUSTC" --profile minimal --component rust-src
cargo "+$RUSTC" install bindgen-cli --version "$BINDGEN" --locked
if [ -n "${GITHUB_ENV:-}" ]; then
  echo "RUSTUP_TOOLCHAIN=$RUSTC" >> "$GITHUB_ENV"
fi
