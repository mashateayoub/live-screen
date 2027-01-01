#!/usr/bin/env bash
# Build TinyASR's library, which shows your words while you speak, and put it with the
# speech models. Nothing else is installed. Needs git and Rust 1.85 or newer (https://rustup.rs).
#
# github.com/dkaraush/tinyasr, Apache-2.0, pinned to one commit. It has no dependencies.
set -euo pipefail

COMMIT=c2e03f26442ab2e4b9e14c3919a85eede2f86d84
FOLDER="${XDG_CACHE_HOME:-$HOME/.cache}/live-screen/voice"

for tool in git cargo; do
    command -v "$tool" >/dev/null || { echo "$tool is needed first." >&2; exit 1; }
done
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

# The repository also holds 1.3 GB of models: fetch only the source.
git init --quiet "$work"
git -C "$work" sparse-checkout set --no-cone /Cargo.toml /LICENSE /README.md /src/
git -C "$work" fetch --quiet --depth 1 --filter=blob:none https://github.com/dkaraush/tinyasr.git "$COMMIT"
git -C "$work" checkout --quiet FETCH_HEAD

echo "Building, about a minute..."
CARGO_TARGET_DIR="$work/target" cargo rustc --quiet --release --offline \
    --manifest-path "$work/Cargo.toml" --features c-api --lib --crate-type cdylib

mkdir -p "$FOLDER"
cp "$work/LICENSE" "$FOLDER/LICENSE-tinyasr"
cp "$work/target/release/libtinyasr.so" "$FOLDER/libtinyasr.so.part"
mv "$FOLDER/libtinyasr.so.part" "$FOLDER/libtinyasr.so"
echo "Done: $FOLDER/libtinyasr.so"
