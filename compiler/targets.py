"""Source target, pinned reference revision and expected core diagnostics."""
from __future__ import annotations

import hashlib
from ir import require

PIN = "3237c1496bb7566637d2bacf51c67d8c984d4e56"
CORE_SKIPS = "62b68f6ff6e648971ba36f44c955e539fbc7104333701f8b801a8cd62b28b079"
PLATFORM = b'#![targets("aarch64-macos")]'


def digest(data):
    return hashlib.sha256(data).hexdigest()


def mac_source(path):
    data = path.read_bytes()
    first, sep, _ = data.partition(b"\n")
    require(sep and data.endswith(b"\n"), f"expected LF-terminated Rattle source: {path}")
    require(first == PLATFORM, f"expected {PLATFORM.decode()} on the first line in {path}")
    return data
