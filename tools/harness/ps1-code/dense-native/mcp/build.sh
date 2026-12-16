#!/usr/bin/env bash
# Input is a read-only 36f5284 source tree with the launch and profile patches applied.
set -euo pipefail
: "${HELWORKS_SWEET_TEMP:?verified private Sweet Storage lease required}"
test "$(realpath -e "$HELWORKS_SWEET_TEMP")" = "$HELWORKS_SWEET_TEMP"
test "$(dirname "$HELWORKS_SWEET_TEMP")" = /mnt/c/sweet-temp
export TMPDIR="$HELWORKS_SWEET_TEMP" CARGO_NET_OFFLINE=true
export CARGO_PROFILE_DEV_DEBUG=0 CARGO_PROFILE_TEST_DEBUG=0 CARGO_INCREMENTAL=0
export CARGO_TARGET_DIR="$TMPDIR/mcp-dense-target"
m="$PWD/tools/harness/ps1-code/dense-native/mcp"
r="$TMPDIR/mcp-dense"
mkdir "$r"
for name in src contracts adapters Cargo.toml Cargo.lock build.rs; do
  cp -R "${1:?absolute warmcd source tree required}/$name" "$r/"
done
git -C "$r" apply --ignore-space-change "$m/01-mcp.patch"
cp "$m/psx_dense.rs" "$r/src/bin/emucap-mcp/"
cargo build --manifest-path "$r/Cargo.toml" --frozen --bin emucap-mcp -j 8
cargo test --manifest-path "$r/Cargo.toml" --frozen --bin emucap-mcp -j 8 -- \
    psx_dense timeline_surface::tests:: drawer_operation_registries drawers_publish_only
sha256sum "$CARGO_TARGET_DIR/debug/emucap-mcp"
