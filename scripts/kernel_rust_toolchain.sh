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
NAMED=""
if [ -f "$ROOT/build.config.constants" ]; then
  NAMED="$(sed -n 's/^RUSTC_VERSION=\([0-9][0-9.a-z]*\).*/\1/p' "$ROOT/build.config.constants" | head -1)"
fi
RUSTC="$(printf '%s' "$NAMED" | sed -n 's/^\([0-9]*\.[0-9]*\.[0-9]*\).*/\1/p')"
# A ".uN" suffix is Android's patched compiler, which already has features the
# upstream release of the same number lacks. Upstream gets them one release on.
if [[ "$NAMED" == *.u[0-9]* ]]; then
  IFS=. read -r major minor _ <<<"$RUSTC"
  RUSTC="$major.$((minor + 1)).0"
fi
[ -n "$RUSTC" ] || RUSTC="$(cd "$ROOT" && bash scripts/min-tool-version.sh rustc)"
BINDGEN="$(cd "$ROOT" && bash scripts/min-tool-version.sh bindgen)"

# When the ROM's own clang is in use, its libclang should read the headers too.
LIBCLANG=""
if [ -n "${JARVIS_CLANG_DIR:-}" ]; then
  LIBCLANG="$JARVIS_CLANG_DIR/lib"
  MAJOR="$(sed -n '1s/^\([0-9]*\)\..*/\1/p' "$JARVIS_CLANG_DIR/AndroidVersion.txt" 2>/dev/null || true)"
  # bindgen older than 0.72.1 turns some structs into empty ones with libclang 22.
  if [ "${MAJOR:-0}" -ge 22 ] && [ "$(printf '%s\n' "$BINDGEN" 0.72.1 | sort -V | head -1)" != 0.72.1 ]; then
    BINDGEN=0.72.1
  fi
fi

echo "Kernel enables Rust: installing rustc $RUSTC and bindgen $BINDGEN."
rustup toolchain install "$RUSTC" --profile minimal --component rust-src,rustfmt
cargo "+$RUSTC" install bindgen-cli --version "$BINDGEN" --locked
if [ -n "${GITHUB_ENV:-}" ]; then
  echo "RUSTUP_TOOLCHAIN=$RUSTC" >> "$GITHUB_ENV"
fi

if [ -n "$LIBCLANG" ]; then
  # The same check the ROM's build runs: this struct must keep its field.
  PROBE="$(mktemp -d)"
  printf 'struct probe_a { struct probe_b *p; };\nstruct probe_b { int x; };\n' > "$PROBE/probe.h"
  OUTPUT="$(LIBCLANG_PATH="$LIBCLANG" bindgen "$PROBE/probe.h" --use-core --allowlist-type probe_b -- -x c || true)"
  rm -rf "$PROBE"
  case "$OUTPUT" in
    *_address*) echo "WARNING: the ROM compiler's libclang drops struct fields with bindgen $BINDGEN; using the system libclang." ;;
    *probe_b*)
      echo "Rust bindings are generated with the ROM compiler's libclang."
      if [ -n "${GITHUB_ENV:-}" ]; then echo "LIBCLANG_PATH=$LIBCLANG" >> "$GITHUB_ENV"; fi ;;
    *) echo "WARNING: the ROM compiler's libclang did not load; using the system libclang." ;;
  esac
fi
