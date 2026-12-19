from __future__ import annotations

import json
import struct
import sys
from pathlib import Path


def build_plain_malie_lib(payload: bytes) -> bytes:
    name = b"exec.dat"
    header = bytearray(16)
    header[:4] = b"LIB\0"
    struct.pack_into("<h", header, 8, 1)

    data_offset = 16 + 0x30
    record = bytearray(0x30)
    record[:len(name)] = name
    struct.pack_into("<I", record, 0x24, len(payload))
    struct.pack_into("<I", record, 0x28, data_offset)
    return bytes(header + record + payload)


def main() -> int:
    if len(sys.argv) != 4:
        print("Usage: create_garbro_lib_fixture.py <archive> <manifest.json> <expected.bin>")
        return 2

    archive_path = Path(sys.argv[1])
    manifest_path = Path(sys.argv[2])
    expected_path = Path(sys.argv[3])
    payload = b"KotoBridge synthetic GARbro archive fixture; no game data.\n"

    archive_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    expected_path.parent.mkdir(parents=True, exist_ok=True)
    archive_path.write_bytes(build_plain_malie_lib(payload))
    manifest_path.write_text(json.dumps(["exec.dat"]), encoding="utf-8")
    expected_path.write_bytes(payload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
