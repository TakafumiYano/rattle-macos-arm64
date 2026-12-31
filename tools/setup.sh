#!/bin/bash
# Prepare the pinned compiler sources and build AnTT for this Mac.
set -euo pipefail
cd "$(dirname "$0")/.."
root=$PWD
pin=3237c1496bb7566637d2bacf51c67d8c984d4e56
[[ $(/usr/bin/uname -m) == arm64 ]] || { echo 'Use a native Apple Silicon shell.' >&2; exit 1; }
command -v cargo >/dev/null || { echo 'Install Rust nightly-2026-08-15 with Cargo first.' >&2; exit 1; }
mkdir -p .toolchain
repo=${RATTLE_DIST:-"$root/.toolchain/rattle"}
if [[ -z "${RATTLE_DIST:-}" && ! -e "$repo" ]]; then
    /usr/bin/git init -q "$repo"
    /usr/bin/git -C "$repo" remote add origin https://github.com/anthropics/rattle.git
fi
if ! /usr/bin/git -C "$repo" cat-file -e "$pin^{commit}" 2>/dev/null; then
    if [[ -n "${RATTLE_DIST:-}" ]]; then
        echo "RATTLE_DIST does not contain the pinned revision." >&2; exit 1
    fi
    /usr/bin/git -C "$repo" fetch --depth=1 origin "$pin"
fi
temp=$(/usr/bin/mktemp -d "$root/.toolchain/install.XXXXXXXX")
trap '/bin/rm -rf "$temp"' EXIT
/usr/bin/git -C "$repo" archive --format=tar --prefix=antt/ "$pin:antt" | /usr/bin/tar -xf - -C "$temp"
(
    cd "$temp"
    /usr/bin/patch -s -p1 < "$root/patches/antt-mac-build-id.patch"
    cd antt
    # Some macOS nightlies cannot locate libLLVM when rust-objcopy strips
    # build scripts. Stripping is optional and independent of optimization.
    export CARGO_PROFILE_RELEASE_STRIP="${CARGO_PROFILE_RELEASE_STRIP:-none}"
    CARGO_TARGET_DIR="$temp/target" cargo build --locked --release -p antt -j "${RTMAC_JOBS:-2}"
)
/usr/bin/lipo -verify_arch arm64 "$temp/target/release/antt"
mv "$temp/target/release/antt" .toolchain/antt
printf 'Native AnTT ready. Run ./rtmac doctor.\n'
