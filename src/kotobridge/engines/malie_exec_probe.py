"""Cheap, dependency-free diagnosis of a decrypted Malie EXEC blob.

The VM parser accepts only one layout. When it rejects a file, this module explains
*why* in terms a user (or a bug report) can act on: still-encrypted data, a compression
layer, a wrapper header, or simply a different script format.
"""
from __future__ import annotations

import math
import struct
import zlib
from collections import Counter

_MAX_SCAN = 256


def looks_like_vm_table(data: bytes, offset: int = 0) -> bool:
    """True when ``data[offset:]`` starts with a plausible Malie variable table."""
    if offset < 0 or offset + 12 > len(data):
        return False
    count = struct.unpack_from("<I", data, offset)[0]
    if count == 0:
        return offset + 12 <= len(data)
    if count > 1_000_000:
        return False
    word = struct.unpack_from("<I", data, offset + 4)[0]
    if word >> 24 != 0x80:
        return False
    length = word & 0x7FFFFFFF
    if length == 0 or length > 4096 or length % 2 or offset + 8 + length > len(data):
        return False
    sample = data[offset + 8:offset + 8 + min(length, 32)]
    try:
        text = sample.decode("utf-16le")
    except UnicodeDecodeError:
        return False
    return all(ch.isprintable() or ch == "\0" for ch in text)


def shannon_entropy(data: bytes) -> float:
    if not data:
        return 0.0
    counts = Counter(data)
    total = len(data)
    return -sum(c / total * math.log2(c / total) for c in counts.values())


def describe_exec(data: bytes) -> str:
    """One compact paragraph describing what the decrypted bytes look like."""
    head = data[:32]
    parts = [f"{len(data):,} bytes; begins {head.hex(' ')}"]
    sample = data[: 1024 * 1024]
    entropy = shannon_entropy(sample)
    parts.append(f"entropy {entropy:.2f}/8")

    if looks_like_vm_table(data, 0):
        parts.append("a Malie variable table is present at offset 0, so the failure is deeper in the file")
        return "; ".join(parts) + "."

    for skip in range(4, min(_MAX_SCAN, len(data)) , 4):
        if looks_like_vm_table(data, skip):
            parts.append(
                f"a Malie variable table starts at +0x{skip:X}, i.e. this EXEC has a {skip}-byte wrapper header "
                "the parser does not expect"
            )
            return "; ".join(parts) + "."

    if len(data) > 2 and data[0] == 0x78 and data[1] in (0x01, 0x5E, 0x9C, 0xDA):
        try:
            inflated = zlib.decompress(data)
        except zlib.error:
            parts.append("starts like a zlib stream but does not inflate")
        else:
            verdict = "and the result is a Malie VM table" if looks_like_vm_table(inflated) else "but the result is not a Malie VM table"
            parts.append(f"zlib-compressed ({len(inflated):,} bytes inflated) {verdict}")
        return "; ".join(parts) + "."

    for skip in (4, 8, 12, 16):
        if len(data) > skip + 2 and data[skip] == 0x78 and data[skip + 1] in (0x01, 0x5E, 0x9C, 0xDA):
            try:
                inflated = zlib.decompress(data[skip:])
            except zlib.error:
                continue
            verdict = "a Malie VM table" if looks_like_vm_table(inflated) else "not a Malie VM table"
            parts.append(f"a zlib stream starts at +{skip} ({len(inflated):,} bytes inflated, {verdict})")
            return "; ".join(parts) + "."

    if entropy > 7.5:
        parts.append(
            "the data looks random (encrypted or compressed): either the decryption key/scheme is wrong for the "
            "file contents or the script has another protection layer"
        )
    elif data[:4] in (b"PSB\0", b"mdf\0") or data[:3] == b"PSB":
        parts.append("this is a PSB script container (newer Malie/other engine format), not a classic VM EXEC")
    else:
        parts.append("the structure is not the classic Malie VM layout (different script version or format)")
    return "; ".join(parts) + "."
